"""
The agents as an OpenAI-compatible API: ``GET /v1/models`` and ``POST /v1/chat/completions``.

Any OpenAI client can talk to an agent. ``model`` is an agent id, the API key is a Clinestra key, and the patient goes
in the standard ``metadata`` field. The call goes through the same checks and the same chat as ``/v1/ai/agents``:
level, role, policy, budget, the patient's AI consent, and proposals for anything clinical.

What the format has no place for (tool steps, proposals, approvals) comes back in a ``clinestra`` object beside the
standard fields.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import queue
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Union

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from clinestra import ClinestraError
from clinestra.state import SiteState

from . import agents as ag

__all__ = ["mount_completions"]

KEEPALIVE_SECONDS = 10
METADATA = ("patient_id", "encounter_id", "conversation_id", "skill", "ui_blocks")
_TYPES = {401: "authentication_error", 403: "permission_error", 404: "not_found_error", 429: "rate_limit_error"}


class Refused(Exception):
    """A request this API does not take, naming the field."""

    def __init__(self, message: str, param: Optional[str] = None, status: int = 400):
        super().__init__(message)
        self.param, self.status = param, status


def _error(status: int, message: str, param: Optional[str] = None) -> dict:
    kind = _TYPES.get(status) or ("api_error" if status >= 500 else "invalid_request_error")
    return {"error": {"message": message, "type": kind, "param": param, "code": None}}


def _failure(exc: Exception) -> tuple:
    if isinstance(exc, Refused):
        return exc.status, _error(exc.status, str(exc), exc.param)
    if isinstance(exc, HTTPException):
        return exc.status_code, _error(exc.status_code, str(exc.detail))
    if isinstance(exc, ClinestraError):
        return exc.status_code, _error(exc.status_code, str(exc))
    if isinstance(exc, RequestValidationError):
        first = exc.errors()[0]
        return 400, _error(400, first["msg"], ".".join(str(p) for p in first["loc"][1:]) or None)
    raise exc


class _OpenAIRoute(APIRoute):
    """Errors in OpenAI's shape, sign-in and validation errors included."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def wrapped(request: Request):
            try:
                return await handler(request)
            except (Refused, HTTPException, ClinestraError, RequestValidationError) as exc:
                status, body = _failure(exc)
                # OpenAI clients retry 429 and 5xx by themselves. A repeated agent turn could propose the same thing twice.
                return JSONResponse(body, status_code=status, headers={"x-should-retry": "false"})
        return wrapped


class MessageIn(BaseModel):
    role: str
    content: Union[str, List[Dict[str, Any]], None] = None


class StreamOptions(BaseModel):
    include_usage: Optional[bool] = False


class CompletionIn(BaseModel):
    """The fields that matter here. Sampling fields (temperature, max_tokens ...) are accepted and not used: the site's
    administrator sets the model and its limits."""
    model: str
    messages: List[MessageIn] = Field(min_length=1)
    stream: Optional[bool] = False
    stream_options: Optional[StreamOptions] = None
    metadata: Optional[Dict[str, str]] = None
    n: Optional[int] = 1
    tools: Optional[List[Any]] = None
    functions: Optional[List[Any]] = None
    response_format: Optional[Dict[str, Any]] = None


def _text(m: MessageIn) -> str:
    if not isinstance(m.content, list):
        return m.content or ""
    if any(p.get("type") != "text" for p in m.content):
        raise Refused("Only text content is supported", "messages")
    return "\n".join(str(p.get("text") or "") for p in m.content)


def _split(messages: List[MessageIn]) -> tuple:
    """(what the app instructs, earlier turns, the new message)"""
    instructions, turns = [], []
    for m in messages:
        if m.role in ("system", "developer"):
            instructions.append(_text(m))
        elif m.role in ("user", "assistant"):
            turns.append({"role": m.role, "content": _text(m).strip()})
        else:
            raise Refused(f"Messages with role '{m.role}' are not supported: the agent runs its own tools", "messages")
    if not turns or turns[-1]["role"] != "user":
        raise Refused("The last message must come from the user", "messages")
    earlier = [t for t in turns[:-1] if t["content"]]
    while earlier and earlier[0]["role"] == "assistant":  # an app's own greeting: some models need the person first
        earlier.pop(0)
    return "\n\n".join(i for i in instructions if i.strip()), earlier, turns[-1]["content"]


def _thread_key(agent_id: str, me: dict, patient_id: Optional[str], turns: List[dict]) -> str:
    raw = json.dumps([agent_id, me["id"], patient_id, [[t["role"], t["content"].strip()] for t in turns]])
    return hashlib.sha256(raw.encode()).hexdigest()


def mount_completions(app: FastAPI, h, A, st_for: Callable[[str], SiteState], agent_actor, open_agent, ask) -> None:
    router = APIRouter(route_class=_OpenAIRoute, tags=["OpenAI-compatible"])

    def model_row(a: dict) -> dict:
        return {"id": "personal" if a.get("kind") == "personal" else a["id"], "object": "model",
                "created": int(a.get("updated_at") or 0), "owned_by": "clinestra",
                "clinestra": {"name": a["name"], "description": a.get("description", ""), "level": a["level"],
                              "needs_patient": a["level"] == "patient", "skills": a.get("skills") or []}}

    def rows(me: dict) -> List[dict]:
        return [model_row(a) for a in ag.visible_to(h, st_for(me["site"]), me, agent_actor(me["site"]))]

    @router.get("/v1/models", summary="The agents you can use, as models")
    def models(me: dict = A):
        return {"object": "list", "data": rows(me)}

    @router.get("/v1/models/{model}", summary="One agent, as a model")
    def model(model: str, me: dict = A):
        for r in rows(me):
            if r["id"] == model:
                return r
        raise HTTPException(404, f"No agent '{model}'")

    @router.post("/v1/chat/completions", summary="Chat with an agent in the OpenAI format")
    def completions(body: CompletionIn, me: dict = A):
        if (body.n or 1) != 1:
            raise Refused("Only n=1 is supported", "n")
        if body.tools or body.functions:
            raise Refused("An agent uses its own tools. To give Clinestra's tools to your own model, use /v1/tools", "tools")
        if body.response_format and body.response_format.get("type") != "text":
            raise Refused("Only text responses are supported", "response_format")
        meta = {k: v for k, v in (body.metadata or {}).items() if v}
        instructions, history, message = _split(body.messages)
        if not message and not meta.get("skill"):
            raise Refused("Send a message, or name a skill in metadata", "messages")

        st = st_for(me["site"])
        agent, policy = open_agent(st, me, body.model)
        context = {k: meta[k] for k in ("patient_id", "encounter_id") if k in meta}
        try:
            ag.check_level(agent, me, context)  # before a stream starts, so the caller gets a status code
        except ag.LevelError as e:
            raise Refused(str(e) + (". Send metadata.patient_id" if agent["level"] == "patient" else ""), "metadata", 403)
        if meta.get("ui_blocks") != "true":  # a plain client shows text only
            policy = {**policy, "disabled_tools": [*(policy.get("disabled_tools") or []), "render_blocks", "ui_open"]}

        # Clients resend the whole chat. When it ends with a reply we gave, carry on in that conversation; otherwise the
        # earlier turns are given to the agent as they are. A key works once, so an edited chat gets its own conversation.
        pid = context.get("patient_id") or (me.get("patient_id") if me["role"] == "patient" else None)
        conversation_id = meta.get("conversation_id")
        if not conversation_id and history:
            key = _thread_key(agent["id"], me, pid, history)
            known = st.get("_ai.completion", key)
            if known and not known.get("_deleted"):
                conversation_id = known["conversation_id"]
                st.delete("_ai.completion", key)

        def answer() -> dict:
            out = ask(st, agent, me, message, conversation_id, context, policy, meta.get("skill"),
                      history=None if conversation_id else history, instructions=instructions)
            turns = history + [{"role": "user", "content": message}, {"role": "assistant", "content": out["message"]}]
            st.put("_ai.completion", _thread_key(agent["id"], me, pid, turns),
                   {"conversation_id": out["conversation_id"], "at": time.time()})
            return out

        base = {"id": f"chatcmpl-{uuid.uuid4().hex}", "created": int(time.time()), "model": body.model}

        def extras(out: dict) -> dict:
            return {k: out.get(k) for k in ("conversation_id", "steps", "proposals", "approvals", "ui_blocks", "ui_actions", "level", "skill")} \
                | {"answered_by": out.get("model")}

        def usage(out: dict) -> dict:
            u = out.get("usage") or {}
            i, o = u.get("input_tokens", 0), u.get("output_tokens", 0)
            return {"prompt_tokens": i, "completion_tokens": o, "total_tokens": i + o}

        if not body.stream:
            out = answer()
            return {**base, "object": "chat.completion", "usage": usage(out), "clinestra": extras(out), "choices": [
                {"index": 0, "finish_reason": "stop", "logprobs": None,
                 "message": {"role": "assistant", "content": out["message"], "refusal": None}}]}

        done: "queue.Queue" = queue.Queue()

        def work():
            try:
                done.put((answer(), None))
            except Exception as exc:  # noqa: BLE001 - reported in the stream
                done.put((None, exc))

        threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True).start()

        def event(data: dict) -> str:
            return f"data: {json.dumps(data, default=str)}\n\n"

        def chunk(delta: Optional[dict], finish: Optional[str] = None, **more) -> str:
            choices = [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish, "logprobs": None}]
            return event({**base, "object": "chat.completion.chunk", "choices": choices, **more})

        def stream():
            yield chunk({"role": "assistant", "content": ""})
            while True:
                try:
                    out, exc = done.get(timeout=KEEPALIVE_SECONDS)
                    break
                except queue.Empty:
                    yield ": the agent is working\n\n"
            if exc is not None:
                try:
                    yield event(_failure(exc)[1])
                except Exception:  # noqa: BLE001 - not ours to describe to the caller
                    yield event(_error(500, "The agent could not answer"))
                return
            for line in out["message"].splitlines(keepends=True):
                yield chunk({"content": line})
            yield chunk({}, "stop", clinestra=extras(out))
            if body.stream_options and body.stream_options.include_usage:
                yield chunk(None, usage=usage(out))
            yield "data: [DONE]\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    app.include_router(router)
