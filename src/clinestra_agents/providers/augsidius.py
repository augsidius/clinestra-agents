"""
Augsidius clinical models as tools, over the OpenAI Chat Completions specification.

To use the Augsidius Graphite API as the agent's own model, add it as a provider instead (platform ``graphite``).

Every Augsidius model is called the same way: ``POST {base_url}/chat/completions`` with an OpenAI-style body and the
Augsidius options in ``augs_params``. Structured models (decision cards, extraction ...) return JSONL in
``message.content``, one ``{"object": ...}`` per line, and a summary in ``message.augs_data``. Evidence Q&A returns
Markdown with ``[n]`` markers and its citations in ``augs_data.citations``.

These models are clinical services, not the agent's reasoning model: they ignore system prompts and tools. The agent
keeps running on whatever model the site configured (OpenAI-compatible, Anthropic, Bedrock ...) and calls these as
tools. Nothing here is required: with no key, or when a model is not enabled for it, :class:`AugsidiusUnavailable` is raised and the harness falls back to its built-in behaviour.

    from clinestra_agents.providers.augsidius import from_env
    h = Harness(store=..., **from_env())   # AUGSIDIUS_API_KEY (+ AUGSIDIUS_BASE_URL, AUGSIDIUS_MODELS, AUGSIDIUS_MODE)

Only the standard library is used, so the core package keeps no HTTP dependency.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional

from clinestra.providers import ClinicalServiceError

__all__ = ["AugsidiusClient", "AugsidiusError", "AugsidiusUnavailable", "AugsidiusEvidenceProvider",
           "AugsidiusServices", "DEFAULT_MODELS", "from_env"]

DEFAULT_BASE_URL = "https://api.augsidius.care/v1"

# Purpose -> model id. Your key decides what you can use: GET {base_url}/models lists it. Change or add purposes with
# AUGSIDIUS_MODELS, for example "workup=<model id>,care-plan=<model id>".
DEFAULT_MODELS: Dict[str, str] = {"evidence": "aug-evidence-qa", "cards": "aug-cds", "extract": "aug-extract"}
PURPOSES = ("evidence", "cards", "extract", "workup", "care-plan", "triage")
TOOL_PURPOSES = {"decision_cards": "cards", "extract_entities": "extract", "case_workup": "workup"}

# Error codes that mean "this capability is not available here": fall back instead of failing the request.
UNAVAILABLE_CODES = {"not_available", "model_access_required", "model_not_found", "scope_denied", "insufficient_credits",
                     "data_terms_required", "environment_mismatch", "key_suspended", "ip_not_allowed", "invalid_api_key",
                     "upstream_unavailable", "not_configured"}
_RETRY_STATUS = {429, 500, 502, 503, 504}


class AugsidiusError(ClinicalServiceError):
    def __init__(self, status: int, code: str, message: str, request_id: Optional[str] = None):
        super().__init__(f"Augsidius {status} {code}: {message}")
        self.status, self.code, self.message, self.request_id = status, code, message, request_id


class AugsidiusUnavailable(AugsidiusError):
    """The model is not enabled for this key, or the service is unreachable."""


def _error(status: int, code: str, message: str, request_id: Optional[str] = None) -> AugsidiusError:
    cls = AugsidiusUnavailable if code in UNAVAILABLE_CODES else AugsidiusError
    return cls(status, code, message, request_id)


class AugsidiusClient:
    """A minimal OpenAI-specification client for the Augsidius API."""

    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE_URL, mode: Optional[str] = None,
                 timeout: float = 60.0, retries: int = 2):
        self.api_key, self.base_url = api_key, base_url.rstrip("/")
        self.mode, self.timeout, self.retries = mode, timeout, retries

    # ── transport ──
    def request(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        idem = str(uuid.uuid4())
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(self.base_url + path, data=data, method=method, headers={
                "Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
                "Accept": "application/json", "Idempotency-Key": idem, "User-Agent": "clinestra"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read().decode() or "{}")
            except urllib.error.HTTPError as e:
                try:
                    err = json.loads(e.read().decode()).get("error") or {}
                except Exception:
                    err = {}
                if e.code in _RETRY_STATUS and attempt < self.retries:
                    time.sleep(0.5 * 2 ** attempt)
                    continue
                code = err.get("code") or ("not_available" if e.code == 501 else f"http_{e.code}")
                raise _error(e.code, code, err.get("message") or e.reason or "", err.get("request_id")) from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt < self.retries:
                    time.sleep(0.5 * 2 ** attempt)
                    continue
                raise AugsidiusUnavailable(0, "upstream_unavailable", str(e)) from None
        raise AugsidiusUnavailable(0, "upstream_unavailable", "no response")  # pragma: no cover

    def models(self) -> List[dict]:
        return self.request("GET", "/models").get("data", [])

    # ── chat completions ──
    def complete(self, model: str, messages: List[dict], augs_params: Optional[dict] = None) -> dict:
        """One non-streamed chat completion. Returns ``{content, lines, augs_data, refusal, message, id}``."""
        params = dict(augs_params or {})
        if self.mode and "mode" not in params:
            params["mode"] = self.mode
        body: Dict[str, Any] = {"model": model, "messages": messages}
        if params:
            body["augs_params"] = params
        res = self.request("POST", "/chat/completions", body)
        msg = ((res.get("choices") or [{}])[0]).get("message") or {}
        content = msg.get("content")
        augs = msg.get("augs_data") or res.get("augs_data") or {}
        return {"id": res.get("id"), "content": content, "lines": parse_jsonl(content), "augs_data": augs,
                "refusal": msg.get("refusal"), "message": msg}

    def feedback(self, body: dict) -> dict:
        return self.request("POST", "/feedback", body)


def parse_jsonl(content: Any) -> List[dict]:
    """JSON objects from JSONL content (unparseable lines are skipped; non-JSONL text gives [])."""
    if isinstance(content, list):
        return [x for x in content if isinstance(x, dict)]
    if not isinstance(content, str):
        return []
    out = []
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
    return out


def _group(lines: List[dict]) -> Dict[str, List[dict]]:
    """Group JSONL lines by object type, without its namespace: ``cds.card`` -> ``card``."""
    groups: Dict[str, List[dict]] = {}
    for ln in lines:
        groups.setdefault(str(ln.get("object") or "other").rsplit(".", 1)[-1], []).append(ln)
    return groups


class AugsidiusEvidenceProvider:
    """:class:`~clinestra.providers.EvidenceProvider` on the evidence model: a cited answer plus its sources."""

    def __init__(self, client: AugsidiusClient, model: str = DEFAULT_MODELS["evidence"]):
        self.client, self.model = client, model
        self.last: Optional[dict] = None

    def answer(self, question: str, history: Optional[List[dict]] = None) -> dict:
        res = self.client.complete(self.model, [*(history or [])[-8:], {"role": "user", "content": question}])
        augs = res["augs_data"]
        out = {"answer": res["content"], "citations": augs.get("citations") or [],
               "verification": augs.get("verification"), "refusal": res["refusal"],
               "refusal_code": augs.get("refusal_code"), "request_id": res["id"]}
        self.last = out
        return out

    def search(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        a = self.answer(query)
        results = []
        for c in a["citations"]:
            for s in c.get("sources") or []:
                results.append({"title": s.get("title"), "source": f"PMID {s['pmid']}" if s.get("pmid") else s.get("type"),
                                "grade": c.get("certainty"), "summary": s.get("quote") or c.get("detail"),
                                "url": s.get("url"), "year": s.get("year"), "citation": c.get("index")})
        return results[:limit]


class AugsidiusServices:
    """The Augsidius clinical models as harness services (case work-up, decision cards, extraction, any model)."""

    SYSTEM = "augsidius"             # the code system of concept ids that carry no SNOMED CT or ICD code
    SESSION_TTL = 6 * 3600 - 300  # the API expires sessions after 6 h idle

    def __init__(self, client: AugsidiusClient, models: Optional[Dict[str, str]] = None):
        self.client = client
        self.models = {**DEFAULT_MODELS, **(models or {})}
        self.evidence = AugsidiusEvidenceProvider(client, self.models["evidence"])
        self._sessions: Dict[str, tuple] = {}   # case key (site:patient) -> (session_id, last used)
        self._lock = threading.Lock()

    def offers(self, tool: str) -> bool:
        """Whether a model is set for this tool. Tools without one are not shown to the agent."""
        return TOOL_PURPOSES.get(tool, "evidence") in self.models

    def _model(self, name: str) -> str:
        """The model id for a purpose. Anything that is not a purpose is already a model id."""
        if name in self.models:
            return self.models[name]
        if name in PURPOSES:
            raise AugsidiusUnavailable(0, "not_configured", f"No model is set for {name} in AUGSIDIUS_MODELS")
        return name

    # ── case work-up ──
    def _session(self, case_key: Optional[str]) -> Optional[str]:
        if not case_key:
            return None
        with self._lock:
            sid, at = self._sessions.get(case_key, (None, 0))
            return sid if sid and time.time() - at < self.SESSION_TTL else None

    def _remember(self, case_key: Optional[str], sid: Optional[str]):
        if case_key and sid:
            with self._lock:
                self._sessions[case_key] = (sid, time.time())

    def forget(self, case_key: str):
        with self._lock:
            self._sessions.pop(case_key, None)

    def case_workup(self, text: str = "", observations: Optional[List[dict]] = None, case_key: Optional[str] = None,
                   session_id: Optional[str] = None, provider_scope: Optional[List[str]] = None,
                   new_case: bool = False, mode: Optional[str] = None) -> dict:
        """Assess a case, or update it: send only what is new; the session keeps the rest and re-plans."""
        sid = None if new_case else (session_id or self._session(case_key))
        params: Dict[str, Any] = {}
        if sid:
            params["session_id"] = sid
        if observations:
            params["observations"] = observations[:50]
        if provider_scope:
            params["provider_scope"] = provider_scope
        if mode:
            params["mode"] = mode
        content = text or "Update the case with the observations given."
        try:
            res = self.client.complete(self._model("workup"), [{"role": "user", "content": content}], params)
        except AugsidiusError as e:
            if e.code == "session_not_found" and sid:   # expired: start again with this call's information
                self.forget(case_key or "")
                params.pop("session_id", None)
                res = self.client.complete(self._model("workup"), [{"role": "user", "content": content}], params)
            else:
                raise
        g = _group(res["lines"])
        summary = (g.get("summary") or [None])[-1] or res["augs_data"] or {}
        sid = (summary.get("session_id") or ((g.get("session") or [{}])[0]).get("session_id") or sid)
        self._remember(case_key, sid)
        return {"session_id": sid, "observations": g.get("observation", []), "problems": g.get("problem", []),
                "conditions": g.get("condition", []), "missing_observations": g.get("missing_observation", []),
                "next_best_actions": g.get("action", []), "summary": summary, "request_id": res["id"]}

    # ── decision cards ──
    def decision_cards(self, case_text: str, observations: Optional[List[dict]] = None,
                       provider_scope: Optional[List[str]] = None) -> dict:
        params: Dict[str, Any] = {}
        if observations:
            params["observations"] = observations[:50]
        if provider_scope:
            params["provider_scope"] = provider_scope
        res = self.client.complete(self._model("cards"), [{"role": "user", "content": case_text}], params)
        g = _group(res["lines"])
        return {"cards": [ln.get("card") if isinstance(ln.get("card"), dict) else ln for ln in g.get("card", [])], "summary": (g.get("summary") or [None])[-1] or res["augs_data"],
                "request_id": res["id"]}

    # ── extraction ──
    def extract(self, text: str) -> dict:
        res = self.client.complete(self._model("extract"), [{"role": "user", "content": text}])
        g = _group(res["lines"])
        return {"entities": g.get("entity", []), "summary": (g.get("summary") or [None])[-1] or res["augs_data"],
                "request_id": res["id"]}

    # ── any model ──
    def run(self, model: str, text: str, augs_params: Optional[dict] = None) -> dict:
        res = self.client.complete(self._model(model), [{"role": "user", "content": text}], augs_params)
        return {"model": model, "content": None if res["lines"] else res["content"], "lines": res["lines"],
                "augs_data": res["augs_data"], "refusal": res["refusal"], "request_id": res["id"]}

    def feedback(self, request_id: str, outcome: str, card_id: Optional[str] = None,
                 override_reason: Optional[str] = None) -> dict:
        body = {"request_id": request_id, "outcome": outcome}
        if card_id:
            body["card_id"] = card_id
        if override_reason:
            body["override_reason"] = override_reason
        return self.client.feedback(body)


def parse_models(value: Optional[str]) -> Dict[str, str]:
    """``"workup=model-a, triage=model-b"`` as a dict. Unknown purposes are refused, so a typo is not silent."""
    out: Dict[str, str] = {}
    for part in filter(None, (x.strip() for x in (value or "").split(","))):
        purpose, _, model = (x.strip() for x in part.partition("="))
        if purpose not in PURPOSES or not model:
            raise ValueError(f"AUGSIDIUS_MODELS: '{part}' is not purpose=model. Purposes: {', '.join(PURPOSES)}")
        out[purpose] = model
    return out


def from_env() -> Dict[str, Any]:
    """Keyword arguments for :class:`~clinestra.Harness`: empty when ``AUGSIDIUS_API_KEY`` is not set."""
    key = os.environ.get("AUGSIDIUS_API_KEY")
    if not key:
        return {}
    client = AugsidiusClient(key, os.environ.get("AUGSIDIUS_BASE_URL", DEFAULT_BASE_URL),
                             mode=os.environ.get("AUGSIDIUS_MODE") or None)
    services = AugsidiusServices(client, parse_models(os.environ.get("AUGSIDIUS_MODELS")))
    return {"evidence_provider": services.evidence, "clinical_services": services}
