"""
Live decision support for a case sheet: alerts and a work-up from what the clinician has entered, with no prompt.

``POST /v1/note-pages/{id}/decision-support`` reads the page's filled fields (typed or dictated), adds the patient's
record, and runs the decision cards and the case work-up as the AI identity. The result is kept per page with a hash of
the case text, so the console can call it after every save and only a real change costs a model call.

With the clinical models connected the cards are CDS Hooks cards with sources. Without
them, the site's own model produces the same card shape from the case. With neither, the endpoint says so.
Everything here is read-only: nothing is written to the record; acting on a card is the clinician's choice.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from clinestra.base import Actor
from clinestra.errors import ClinestraError
from clinestra.state import SiteState
from clinestra.tools import registry

__all__ = ["mount_case_support", "case_text"]

_CARDS_SCHEMA = {"type": "object", "properties": {"cards": {"type": "array", "items": {"type": "object", "properties": {
    "indicator": {"type": "string", "enum": ["critical", "warning", "info"]}, "summary": {"type": "string"},
    "detail": {"type": "string"}, "kind": {"type": "string", "enum": [
        "emergency_rule_out", "contraindication", "interaction", "diagnostic_workup", "documentation_gap"]}},
    "required": ["indicator", "summary", "detail"]}}}, "required": ["cards"]}


def _fmt(v: Any) -> str:
    if isinstance(v, dict):
        return "; ".join(f"{k.replace('_', ' ')}: {_fmt(x)}" for k, x in v.items() if x not in (None, "", [], {}))
    if isinstance(v, list):
        return "; ".join(_fmt(x) for x in v if x not in (None, "", [], {}))
    return str(v)


def case_text(page: dict, definition: Optional[dict]) -> List[str]:
    """One line per filled field: ``Label: value unit``, in template order."""
    cfg = (definition or {}).get("config") or {}
    labels: Dict[str, tuple] = {b["key"]: (b.get("label") or b["key"], b.get("unit")) for b in cfg.get("blocks", [])}
    for s in cfg.get("sections", []):
        sid = s.get("section_id") or s.get("id") or s.get("key")
        if sid:
            labels.setdefault(sid, (s.get("section_name") or s.get("name") or sid, None))
    blocks = page.get("blocks") or {}
    order = list(labels) + [k for k in blocks if k not in labels]
    lines = []
    for k in order:
        v = blocks.get(k)
        if k.startswith("_") or v in (None, "", [], {}):
            continue
        label, unit = labels.get(k, (k.replace("_", " ").capitalize(), None))
        text = _fmt(v)
        if text.strip():
            lines.append(f"{label}: {text}{' ' + unit if unit and not isinstance(v, (dict, list)) else ''}")
    return lines


def _uniq(xs):
    seen, out = set(), []
    for x in xs:
        k = json.dumps(x, sort_keys=True, default=str).lower()
        if x and k not in seen:
            seen.add(k)
            out.append(x)
    return out


def _card(c: dict) -> dict:
    ext = next((v for v in (c.get("extension") or {}).values() if isinstance(v, dict) and v.get("kind")), {})
    topic = ((c.get("source") or {}).get("topic") or {})
    return {"id": c.get("uuid"), "indicator": c.get("indicator") or "info", "summary": c.get("summary"),
            "detail": c.get("detail"), "kind": ext.get("kind") or topic.get("code") or c.get("kind"),
            "source": (c.get("source") or {}).get("label"), "links": c.get("links") or [],
            "suggestions": [s.get("label") for s in c.get("suggestions") or [] if s.get("label")]}


class SupportIn(BaseModel):
    force: bool = False


def mount_case_support(app: FastAPI, h, A, st_for: Callable[[str], SiteState], agent_actor: Callable[[str], Actor],
                       ready: Callable[[SiteState, dict, dict], None], policy_of: Callable[[SiteState], dict]) -> None:

    @app.post("/v1/note-pages/{page_id}/decision-support", tags=["AI"],
              summary="Alerts and a work-up from the case sheet as filled (no prompt); cached until the page changes")
    def decision_support(page_id: str, body: Optional[SupportIn] = None, me: dict = A):
        body = body or SupportIn()
        st = st_for(me["site"])
        ready(st, me, policy_of(st))
        try:
            page = h.get(me["_actor"], "note_page", page_id).model_dump(mode="json")
        except ClinestraError as e:
            raise HTTPException(404, str(e))
        definition = h.store.get("definition", page["definition_id"], me["site"]) if page.get("definition_id") else None
        lines = case_text(page, definition)
        if not lines:
            return {"status": "empty", "note": "Fill in the case sheet; alerts appear as you enter findings.", "cards": [],
                    "workup": None, "based_on": []}
        text = "Case sheet for this visit:\n" + "\n".join(lines)
        digest = hashlib.sha256(text.encode()).hexdigest()[:16]
        key = f"case_support:{page_id}"
        cached = st.kv_get(key)
        if cached and cached.get("hash") == digest and not body.force:
            return {**cached["result"], "cached": True}

        agent = agent_actor(me["site"])
        ctx = {"scope": "encounter" if page.get("encounter_id") else "patient", "patient_id": page["patient_id"],
               "encounter_id": page.get("encounter_id")}
        reg = registry(h)
        t0 = time.time()
        result: Dict[str, Any] = {"status": "ok", "based_on": lines, "hash": digest, "cards": [], "workup": None}
        try:
            if "decision_cards" in reg.tools:
                out = reg.call(agent, "decision_cards", {"text": text, "include_record": True}, ctx)
                if out.get("available"):
                    result.update(cards=[_card(c) for c in out.get("cards") or []], via="clinical_models",
                                  medication_check=(out.get("summary") or {}).get("medication_check"))
            if not result.get("via") and h.llm:  # the site's own model, same card shape
                rec = reg.call(agent, "summarize_patient", {}, ctx).get("summary", "")
                out = h.llm.complete("You are a clinical decision-support checker. From the case sheet and record below, list "
                                     "at most 6 alerts the clinician should see now: emergency rule-outs (critical), "
                                     "medication contraindications and interactions (warning), work-up still needed and "
                                     "documentation gaps (info). Each alert names the finding that triggered it. Use only "
                                     "the facts given; no alert without a trigger. Never diagnose.",
                                     text + "\n\nRecord:\n" + rec, _CARDS_SCHEMA) or {}
                result.update(cards=[{"id": None, "source": "Site model", "links": [], "suggestions": [], **c}
                                     for c in out.get("cards") or []], via="site_model")
            if "case_workup" in reg.tools:
                # The work-up reads this visit only (age, sex and the sheet): the whole record makes it chase old findings.
                pt = h.get(agent, "patient", page["patient_id"])
                who = " ".join(str(x) for x in (f"{pt.age_years}-year-old" if getattr(pt, "age_years", None) else "",
                                                 getattr(pt, "gender", "") or "") if x).strip()
                w = reg.call(agent, "case_workup", {"text": (who + ". " if who else "") + text, "include_record": False,
                                                    "new_case": True, "mode": "balanced"}, ctx)
                if w.get("available"):
                    name = lambda x: (x.get("concept") or {}).get("name") or x.get("label") or x.get("text")  # noqa: E731
                    result["workup"] = {
                        "must_not_miss": _uniq(name(c) for c in w.get("conditions") or [] if c.get("must_not_miss"))[:6],
                        "conditions": _uniq(name(c) for c in w.get("conditions") or [])[:10],
                        "check_next": _uniq({"label": name(m), "rules_out_emergency": bool(m.get("rules_out_emergency"))}
                                            for m in w.get("missing_observations") or [])[:8],
                        "next_actions": _uniq({"label": x.get("label") or name(x), "action": x.get("action"),
                                               "rules_out_emergency": bool(x.get("rules_out_emergency"))}
                                              for x in w.get("next_best_actions") or [])[:6],
                        "session_id": w.get("session_id")}
        except ClinestraError as e:  # consent, permission: say why instead of failing the page
            raise HTTPException(403, str(e))
        if not result.get("via") and not result["workup"]:
            result.update(status="unavailable", note="No clinical models and no site model are connected.")
        order = {"critical": 0, "warning": 1, "info": 2}
        result["cards"].sort(key=lambda c: order.get(c.get("indicator"), 3))
        result.update(at=time.time(), ms=int((time.time() - t0) * 1000))
        st.kv_set(key, {"hash": digest, "result": result})
        st.audit(actor=me["id"], role=me["role"], feature="case_support", status="ok",
                 detail=json.dumps({"page": page_id, "cards": len(result["cards"]), "via": result.get("via")}),
                 patient_id=page["patient_id"])
        return result
