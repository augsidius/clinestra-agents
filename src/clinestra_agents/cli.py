"""
``clinestra-agents``: use the agents from a terminal.

    clinestra-agents list
    clinestra-agents chat clinical_copilot --patient pat_123 "Any red flags?"
    clinestra-agents chat medication_safety --patient pat_123 --skill medication_review
    clinestra-agents serve

It talks to a running server when ``CLINESTRA_URL`` (or ``--url``) is set, with the key in ``CLINESTRA_API_KEY``.
Otherwise it opens the database in ``CLINESTRA_DATABASE_URL`` itself, as the person named with ``--as id:role``.
Both ways go through the same routes, so the same rules apply.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any, List, Optional

import httpx

from ._version import __version__


class CliError(Exception):
    pass


class Api:
    def __init__(self, args):
        url = args.url or os.environ.get("CLINESTRA_URL")
        self.app = None
        if url:
            self.base, self.headers = url.rstrip("/").removesuffix("/v1"), {}
            if os.environ.get("CLINESTRA_API_KEY"):
                self.headers["Authorization"] = f"Bearer {os.environ['CLINESTRA_API_KEY']}"
            return
        if os.environ.get("CLINESTRA_MODE") == "production":
            raise CliError("In production, set CLINESTRA_URL and CLINESTRA_API_KEY: identity comes from the key.")
        who = args.as_ or os.environ.get("CLINESTRA_ACTOR") or ""
        if who.count(":") != 1 or not all(who.split(":")):
            raise CliError("Say who you are, for example --as dr_rao:clinician (or set CLINESTRA_ACTOR). "
                           "To use a running server, set CLINESTRA_URL and CLINESTRA_API_KEY.")
        from clinestra import Actor

        from .app import create_app
        name, role = who.split(":")
        actor = Actor(id=name, role=role, site=os.environ.get("CLINESTRA_SITE") or "dev_site")
        self.app, self.base, self.headers = create_app(auth=lambda request: actor), "http://local", {}

    def call(self, method: str, path: str, body: Any = None) -> Any:
        try:
            if self.app is None:
                r = httpx.request(method, self.base + path, json=body, headers=self.headers, timeout=600)
            else:
                r = asyncio.run(self._local(method, path, body))
        except httpx.HTTPError as e:
            raise CliError(f"Cannot reach {self.base}: {e}") from e
        try:
            out = r.json()
        except ValueError:
            raise CliError(f"{self.base} did not answer like a Clinestra server (HTTP {r.status_code})") from None
        if r.status_code >= 400:
            err = out.get("error") if isinstance(out, dict) else None
            raise CliError(str(err.get("message") if isinstance(err, dict) else (out.get("detail") if isinstance(out, dict) else out)))
        return out

    async def _local(self, method: str, path: str, body: Any):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url=self.base, timeout=600) as c:
            return await c.request(method, path, json=body)


def _dump(x: Any) -> None:
    print(json.dumps(x, indent=2, ensure_ascii=False, default=str))


def _list(api: Api, args) -> None:
    rows = api.call("GET", "/v1/models")["data"]
    if args.json:
        return _dump(rows)
    width = max((len(r["id"]) for r in rows), default=0)
    for level, title in (("personal", "Personal"), ("team", "Care team"), ("patient", "Patient (needs --patient)")):
        mine = [r for r in rows if r["clinestra"]["level"] == level]
        if mine:
            print(title)
            for r in mine:
                print(f"  {r['id']:<{width}}  {r['clinestra']['description'] or r['clinestra']['name']}")


def _show(api: Api, args) -> None:
    want = args.agent
    for a in api.call("GET", "/v1/ai/explorer")["agents"]:
        if want == a["id"] or (want == "personal" and a.get("kind") == "personal"):
            if args.json:
                return _dump(a)
            print(f"{a['name']} ({a['id']})\n{a.get('description', '')}\nLevel: {a['level']}\n\nSkills (--skill)")
            for s in a["skills_detail"]:
                print(f"  {s['id']:<20} {s['description']}")
            print("\nTools\n  " + ", ".join(a["tool_names"]))
            return
    raise CliError(f"No agent '{want}'. Run: clinestra-agents list")


def _print_reply(out: dict) -> None:
    print(out["choices"][0]["message"]["content"])
    x = out.get("clinestra") or {}
    for p in x.get("proposals") or []:
        title = (p.get("data") or {}).get("title") or (p.get("data") or {}).get("display") or p.get("target_kind")
        print(f"\nProposed: {title}. A clinician accepts or rejects it ({p.get('id')}).")
    for a in x.get("approvals") or []:
        print(f"\nWaiting for your approval: {a['summary']}\n  clinestra-agents approve {a['id']}")


def _chat(api: Api, args) -> None:
    meta = {k: v for k, v in (("patient_id", args.patient), ("encounter_id", args.encounter), ("skill", args.skill),
                              ("conversation_id", args.conversation)) if v}

    def send(message: str) -> dict:
        out = api.call("POST", "/v1/chat/completions",
                       {"model": args.agent, "messages": [{"role": "user", "content": message}], "metadata": meta})
        meta.pop("skill", None)
        meta["conversation_id"] = out["clinestra"]["conversation_id"]
        return out

    message = " ".join(args.message)
    if not message and not args.skill and not sys.stdin.isatty():
        message = sys.stdin.read().strip()
    if message or args.skill:
        out = send(message)
        return _dump(out) if args.json else _print_reply(out)
    if args.json:
        raise CliError("--json needs a message or a skill")
    print("Type a message. An empty line ends the chat.")
    while True:
        try:
            line = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if not line:
            return
        try:
            _print_reply(send(line))
        except CliError as e:
            print(f"Error: {e}", file=sys.stderr)


def _decide(api: Api, args) -> None:
    out = api.call("POST", f"/v1/ai/approvals/{args.id}", {"approve": args.command == "approve"})
    _dump(out) if args.json else print(f"{out['status'].capitalize()}: {out['summary']}")


def _serve(args) -> None:
    import uvicorn
    uvicorn.run("clinestra_agents:create_app", factory=True, host=args.host, port=args.port)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="clinestra-agents", description="Use Clinestra's agents from a terminal.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--url", help="a running server (default: CLINESTRA_URL, else the local database)")
    common.add_argument("--as", dest="as_", metavar="ID:ROLE", help="who you are, for the local database (default: CLINESTRA_ACTOR)")
    common.add_argument("--json", action="store_true", help="print the full answer as JSON")
    sub.add_parser("list", parents=[common], help="the agents you can use")
    s = sub.add_parser("show", parents=[common], help="one agent's skills and tools")
    s.add_argument("agent")
    c = sub.add_parser("chat", parents=[common], help="send a message, or start a chat when there is none")
    c.add_argument("agent")
    c.add_argument("message", nargs="*")
    c.add_argument("--patient", metavar="ID")
    c.add_argument("--encounter", metavar="ID")
    c.add_argument("--skill", metavar="ID", help="start one of the agent's skills")
    c.add_argument("--conversation", metavar="ID", help="continue an earlier conversation")
    for name in ("approve", "reject"):
        d = sub.add_parser(name, parents=[common], help=f"{name} a task a care-team agent asked for")
        d.add_argument("id")
    v = sub.add_parser("serve", help="run the agents as a server")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to a legacy code page
    p = parser()
    args, rest = p.parse_known_args(argv)  # argparse loses a message that comes after the options
    if rest and (args.command != "chat" or any(r.startswith("-") for r in rest)):
        p.error(f"unrecognized arguments: {' '.join(rest)}")
    if rest:
        args.message += rest
    try:
        if args.command == "serve":
            _serve(args)
        else:
            {"list": _list, "show": _show, "chat": _chat, "approve": _decide, "reject": _decide}[args.command](Api(args), args)
    except (CliError, RuntimeError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
