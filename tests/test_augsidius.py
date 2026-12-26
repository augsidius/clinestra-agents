"""Augsidius clinical models over the OpenAI chat-completions spec: adapter, tools and fallbacks (no network)."""
import json

import pytest
from conftest import TEST_PACKS

from clinestra import Actor, Harness
from clinestra_agents.providers.augsidius import (AugsidiusClient, AugsidiusError, AugsidiusServices, AugsidiusUnavailable,
                                           from_env, parse_jsonl)
from clinestra.tools import registry

S = "site_a"
DR = Actor(id="dr_a", site=S, role="clinician")
AGENT = Actor(id="bot", site=S, role="clinician", actor_type="agent")


def jsonl(*objs):
    return "\n".join(json.dumps(o) for o in objs)


class FakeClient(AugsidiusClient):
    """Answers like the documented API; records every call."""

    def __init__(self, unavailable=()):
        super().__init__("aug_test_x")
        self.calls, self.unavailable, self.sessions = [], set(unavailable), 0

    def request(self, method, path, body=None):
        self.calls.append(body)
        model = body["model"]
        if model in self.unavailable:
            raise AugsidiusUnavailable(501, "not_available", "Model is documented but not yet launched")
        p = body.get("augs_params") or {}
        if model == "example-workup":
            if p.get("session_id") == "expired":
                raise AugsidiusError(404, "session_not_found", "expired")
            if not p.get("session_id"):
                self.sessions += 1
            sid = p.get("session_id") or f"cms_{self.sessions}"
            content = jsonl({"object": "case.session", "session_id": sid},
                            {"object": "case.observation", "text": "chest pain", "status": "present"},
                            {"object": "case.condition", "concept": {"name": "Acute coronary syndrome"},
                             "must_not_miss": True, "time_critical": True},
                            {"object": "case.missing_observation", "concept": {"id": "c_1", "name": "ECG"},
                             "rules_out_emergency": True},
                            {"object": "case.action", "action": "test", "label": "12-lead ECG",
                             "rules_out_emergency": True})
            augs = {"object": "case.summary", "session_id": sid, "emergencies_open": 1}
        elif model == "aug-cds":
            content = jsonl({"object": "cds.card", "card": {"uuid": "card_1", "summary": "QT interaction",
                                                               "indicator": "warning", "source": {"label": "Augsidius"}}})
            augs = {"cards": 1, "indicators": {"warning": 1}}
        elif model == "aug-extract":   # the live shape: category, status, concept.kind, codes
            content = jsonl({"object": "extraction.entity", "text": "BP 150/95", "category": "measurement", "status": "present",
                             "value": "150/95", "unit": "mmHg", "concept": {"id": "c_bp", "name": "Elevated blood pressure",
                             "kind": "clinical_measurement_finding"}, "codes": [{"system": "SNOMED CT", "code": "271649006"}]},
                            {"object": "extraction.entity", "text": "headache", "category": "symptom", "status": "present",
                             "concept": {"id": "c_h", "name": "Headache", "kind": "complaint"}, "codes": []},
                            {"object": "extraction.entity", "text": "no fever", "category": "symptom", "status": "absent",
                             "concept": {"id": "c_f", "name": "Fever", "kind": "complaint"}, "codes": []},
                            {"object": "extraction.entity", "text": "diabetic", "category": "history", "status": "present",
                             "concept": {"id": "c_dm", "name": "Type 2 diabetes mellitus", "kind": "condition"}, "codes": []},
                            {"object": "extraction.entity", "text": "metformin 500 mg", "category": "drug", "status": "present",
                             "value": "500 mg", "concept": {"id": "c_m", "name": "Metformin", "kind": "drug"}, "codes": []},
                            {"object": "extraction.summary", "entities": 5})
            augs = {}
        elif model == "aug-evidence-qa":
            content = "SGLT2 inhibitors reduce HF hospitalisation [1]."
            augs = {"citations": [{"index": 1, "certainty": "moderate", "detail": "RCTs", "sources": [
                {"type": "trial", "pmid": "31535829", "title": "DAPA-HF", "year": 2019, "url": "https://pubmed.ncbi.nlm.nih.gov/31535829/",
                 "quote": "reduced worsening heart failure"}]}],
                    "verification": {"verified_share": 1.0}}
        else:
            content, augs = "plain text answer", {}
        return {"id": "req_1", "choices": [{"message": {"role": "assistant", "content": content, "augs_data": augs}}]}


@pytest.fixture
def fake():
    return FakeClient()


def make(client):
    svc = AugsidiusServices(client, {"workup": "example-workup"})
    h = Harness(packs=TEST_PACKS, evidence_provider=svc.evidence, clinical_services=svc)
    p = h.create(DR, "patient", {"name": "Asha", "country": "IN", "gender": "female", "age_years": 54})
    c = h.create(DR, "consent", {"patient_id": p.id, "consent_scope": "ai"})
    h.transition(DR, "consent", c.id, "granted")
    return h, p


def test_parse_jsonl_skips_noise():
    assert parse_jsonl('{"object": "a"}\nnot json\n{bad\n{"object": "b"}') == [{"object": "a"}, {"object": "b"}]
    assert parse_jsonl("Markdown answer [1].") == []


def test_requests_follow_the_openai_spec(fake):
    AugsidiusServices(fake).decision_cards("62F, plan clarithromycin", provider_scope=["ask", "test"])
    body = fake.calls[-1]
    assert body["model"] == "aug-cds" and body["messages"] == [{"role": "user", "content": "62F, plan clarithromycin"}]
    assert body["augs_params"] == {"provider_scope": ["ask", "test"]}


def test_case_workup_keeps_a_session_per_patient_and_replans(fake):
    h, p = make(fake)
    ctx = {"scope": "patient", "patient_id": p.id}
    first = registry(h).call(AGENT, "case_workup", {"text": "Chest pain for 2 hours"}, ctx)
    assert first["available"] and first["session_id"] == "cms_1"
    assert first["conditions"][0]["must_not_miss"] and first["next_best_actions"][0]["label"] == "12-lead ECG"
    assert "Asha" in fake.calls[-1]["messages"][0]["content"]        # the first call sends the record
    again = registry(h).call(AGENT, "case_workup", {"observations": [{"concept_id": "c_1", "present": False}]}, ctx)
    assert again["session_id"] == "cms_1" and fake.sessions == 1
    assert fake.calls[-1]["augs_params"] == {"session_id": "cms_1", "observations": [{"concept_id": "c_1", "present": False}]}
    new = registry(h).call(AGENT, "case_workup", {"text": "New episode", "new_case": True}, ctx)
    assert new["session_id"] == "cms_2"


def test_expired_session_starts_again(fake):
    svc = AugsidiusServices(fake, {"workup": "example-workup"})
    out = svc.case_workup("Cough", session_id="expired", case_key="s:p")
    assert out["session_id"] == "cms_1"


def test_decision_cards_and_extraction_proposals(fake):
    h, p = make(fake)
    ctx = {"scope": "patient", "patient_id": p.id}
    cards = registry(h).call(AGENT, "decision_cards", {"text": "Plan: start clarithromycin"}, ctx)
    assert cards["cards"][0]["indicator"] == "warning"
    ex = registry(h).call(AGENT, "extract_entities", {"text": "BP 150/95, headache, no fever, diabetic on metformin"}, ctx)
    kinds = sorted(p["target_kind"] for p in (x if isinstance(x, dict) else x.model_dump() for x in ex["proposals"]))
    assert kinds == ["condition", "observation", "observation", "observation"]     # BP, headache yes, fever no; diabetes
    dumped = json.dumps(ex["proposals"], default=str)
    assert "271649006" in dumped and '"verification": "provisional"' in dumped
    assert ex["medicines_mentioned"] == [{"name": "Metformin", "as_said": "metformin 500 mg"}]   # listed, never proposed


def test_evidence_comes_with_its_cited_answer(fake):
    h, _ = make(fake)
    out = registry(h).call(DR, "fetch_evidence", {"query": "SGLT2 in heart failure"}, {"scope": "general"})
    assert out["source"] == "evidence_provider" and out["results"][0]["source"] == "PMID 31535829"
    assert out["results"][0]["grade"] == "moderate" and "[1]" in out["answer"]


def test_unavailable_models_fall_back(fake):
    h, p = make(FakeClient(unavailable={"example-workup", "aug-evidence-qa", "aug-extract", "example-triage"}))
    ctx = {"scope": "patient", "patient_id": p.id}
    assert registry(h).call(AGENT, "case_workup", {"text": "x"}, ctx) == {
        "available": False, "code": "not_available",
        "note": "This clinical model is not available here; continue with the record and the other tools."}
    ev = registry(h).call(DR, "fetch_evidence", {"query": "anything"}, {"scope": "general"})
    assert ev["source"] == "pack_definitions" and "unavailable" in ev["note"]
    ex = registry(h).call(AGENT, "extract_entities", {"text": "BP 150/95"}, ctx)
    assert ex["available"] is False and ex["fallback"]["extracted"][0]["code"] == "bp_systolic"
    assert registry(h).call(AGENT, "clinical_model", {"model": "example-triage", "text": "x"}, ctx)["available"] is False


def test_other_models_run_through_the_same_call(fake):
    h, p = make(fake)
    out = registry(h).call(AGENT, "clinical_model", {"model": "example-explain", "text": "Explain HbA1c"},
                           {"scope": "patient", "patient_id": p.id})
    assert out["content"] == "plain text answer"


def test_models_come_from_the_environment(monkeypatch):
    from clinestra_agents.providers.augsidius import parse_models
    monkeypatch.setenv("AUGSIDIUS_API_KEY", "k")
    monkeypatch.setenv("AUGSIDIUS_MODELS", "triage=my-triage, cards = my-cards")
    svc = from_env()["clinical_services"]
    assert svc._model("cards") == "my-cards" and svc._model("triage") == "my-triage" and svc._model("some-id") == "some-id"
    with pytest.raises(AugsidiusUnavailable):
        svc._model("workup")
    names = {t.name for t in registry(Harness(packs=TEST_PACKS, clinical_services=svc)).list({"scope": "patient", "patient_id": "x"})}
    assert "decision_cards" in names and "case_workup" not in names          # no model set, so not offered
    with pytest.raises(ValueError, match="wrkup"):
        parse_models("wrkup=x")


def test_care_plan_by_purpose_uses_the_site_model_without_a_network_call(fake):
    h, p = make(fake)
    h.llm = FakeLLM({"title": "Plan", "goals": ["Lower BP"]})
    out = registry(h).call(AGENT, "clinical_model", {"model": "care-plan"}, {"scope": "patient", "patient_id": p.id})
    assert out["via"] == "site_model" and out["result"]["goals"] == ["Lower BP"] and not fake.calls


def test_without_a_key_nothing_changes(monkeypatch):
    monkeypatch.delenv("AUGSIDIUS_API_KEY", raising=False)
    assert from_env() == {}
    h = Harness(packs=TEST_PACKS)
    names = {t.name for t in registry(h).list({"scope": "patient", "patient_id": "x"})}
    assert "case_workup" not in names and "fetch_evidence" in names


def test_interview_tags_the_profile_with_proposals(fake):
    from clinestra_agents.interview import _tag_profile
    h, p = make(fake)
    enc = h.create(DR, "encounter", {"patient_id": p.id, "encounter_type": "ai_interview"})
    out = _tag_profile(h, AGENT, p.id, enc.id, "conv_1", [{"role": "user", "text": "headache and BP 150/95, diabetic"},
                                                             {"role": "assistant", "text": "Thank you"}], {})
    assert out["via"] == "extract_entities" and out["proposals"] == 4
    assert len(h.list(DR, "proposal", p.id, status="pending")) == 4


def test_interview_tagging_without_augsidius_uses_rules():
    from clinestra_agents.interview import _tag_profile
    h = Harness(packs=TEST_PACKS)
    p = h.create(DR, "patient", {"name": "Ravi", "country": "IN", "gender": "male", "age_years": 50})
    c = h.create(DR, "consent", {"patient_id": p.id, "consent_scope": "ai"})
    h.transition(DR, "consent", c.id, "granted")
    enc = h.create(DR, "encounter", {"patient_id": p.id})
    out = _tag_profile(h, AGENT, p.id, enc.id, "conv_1", [{"role": "user", "text": "my BP was 150/95 at home"}], {})
    assert out["via"] == "extract_observations" and out["proposals"] == 2


def test_bad_proposal_fails_for_its_author_not_at_accept():
    from clinestra import Invalid
    h, p = make(FakeClient())
    with pytest.raises(Invalid, match="goals"):
        h.propose(AGENT, "create", "careplan", {"patient_id": p.id, "title": "Plan", "goals": [{"name": "not a string"}]})
    ok = h.propose(AGENT, "create", "careplan", {"patient_id": p.id, "title": "Plan", "goals": ["Lower BP"]})
    assert h.accept_proposal(DR, ok.id).status


def test_patient_completes_their_own_task_only():
    from clinestra import PermissionDenied
    h, p = make(FakeClient())
    me = Actor(id="pt", site=S, role="patient", patient_id=p.id)
    mine = h.create(DR, "task", {"patient_id": p.id, "title": "Walk 30 minutes", "assignee_role": "patient"})
    staff = h.create(DR, "task", {"patient_id": p.id, "title": "Review labs", "assignee_role": "clinician"})
    assert h.transition(me, "task", mine.id, "done").status == "done"
    with pytest.raises(PermissionDenied):
        h.transition(me, "task", staff.id, "done")
    acts = registry(h).call(AGENT, "pending_actions", {"performer": "patient"}, {"scope": "patient", "patient_id": p.id})
    assert all(a["performer"] == "patient" for a in acts) and not any(a["title"] == "Review labs" for a in acts)


def test_cohort_query_finds_patients_by_latest_result():
    h, p = make(FakeClient())
    q = h.create(DR, "patient", {"name": "Bina", "country": "IN", "gender": "female", "age_years": 40})
    h.create(DR, "observation", {"patient_id": p.id, "code": "fev1_fvc", "value": 64, "unit": "%"})
    h.create(DR, "observation", {"patient_id": q.id, "code": "fev1_fvc", "value": 81, "unit": "%"})
    reg = registry(h)
    assert reg.call(DR, "cohort_query", {}, {"scope": "setting"})["observation_codes"][0]["code"] == "fev1_fvc"
    out = reg.call(DR, "cohort_query", {"criteria": [{"code": "fev1_fvc", "op": "lt", "value": 70}]}, {"scope": "setting"})
    assert out["matched"] == 1 and out["patients"][0]["name"] == "Asha" and out["patients"][0]["matched"][0]["value"] == 64


class FakeLLM:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __bool__(self):
        return True

    def complete(self, system, prompt, json_schema=None):
        self.calls.append((system, prompt, json_schema))
        return self.answer


def test_care_plan_and_triage_fall_back_to_the_site_model():
    h, p = make(FakeClient(unavailable={"example-care-plan", "example-triage"}))
    h.llm = FakeLLM({"urgency": "urgent", "reasons": ["Exertional chest tightness"]})
    ctx = {"scope": "patient", "patient_id": p.id}
    out = registry(h).call(AGENT, "clinical_model", {"model": "example-triage", "text": "chest tightness"}, ctx)
    assert out["via"] == "site_model" and out["code"] == "not_available" and out["result"]["urgency"] == "urgent"
    assert "urgency" in h.llm.calls[-1][2]["properties"]
    h.llm.answer = {"title": "Plan", "goals": ["Assess chest pain"]}
    out = registry(h).call(AGENT, "clinical_model", {"model": "example-care-plan"}, ctx)
    assert out["result"]["goals"] == ["Assess chest pain"]
    # a model with no fallback still reports itself unavailable
    h2, p2 = make(FakeClient(unavailable={"example-coding"}))
    h2.llm = FakeLLM({})
    assert registry(h2).call(AGENT, "clinical_model", {"model": "example-coding", "text": "x"},
                             {"scope": "patient", "patient_id": p2.id})["available"] is False


def test_accepted_self_care_starts_at_once():
    h, p = make(FakeClient())
    prop = h.propose(AGENT, "create", "care_action", {"patient_id": p.id, "title": "Daily hand check",
                                                      "action_type": "self_care", "schedule": {"every_days": 1}})
    h.accept_proposal(DR, prop.id)
    assert [a.status for a in h.list(DR, "care_action", p.id)] == ["active"]


def test_interview_without_finish_gets_findings_from_the_transcript():
    from clinestra_agents import interview as iv
    h, p = make(FakeClient())
    h.llm = FakeLLM({"chief_complaint": "Cough for 3 weeks", "summary": "Dry cough.", "urgency": "soon"})
    lines = [{"role": "user", "text": "I have a dry cough for three weeks"}]
    called = {}

    def fake_call(h_, actor, method, path, body=None, params=None):
        called.setdefault(path, body)
        if method == "GET":
            return [] if path != f"/patients/{p.id}" else {"id": p.id}
        return {"id": "x_1", "record_id": "rec_1"}

    iv.call, orig = fake_call, iv.call
    iv._tag_profile, orig_tag = (lambda *a, **k: {"proposals": 0}), iv._tag_profile
    try:
        out = iv.finish(h, None, Actor(id="pt", site=S, role="patient", patient_id=p.id), AGENT, DR, p.id, lines, None, {})
    finally:
        iv.call, iv._tag_profile = orig, orig_tag
    assert out["summary"].startswith("Dry cough.") and "drafted from the transcript" in out["summary"]
    assert "Cough for 3 weeks" in called["/encounters"]["reason"]


def _session(monkeypatch, language=None, demographics_lang=None, send_ids=False):
    from clinestra.state import SiteState
    from clinestra_agents import interview as iv
    h, p = make(FakeClient())
    if demographics_lang:
        h.update(DR, "patient", p.id, {"demographics": {"language": demographics_lang}})
    st = SiteState(h.store, S)
    if send_ids:
        st.kv_set("policy", {"send_patient_identifiers": True})
    sent = {}
    monkeypatch.setattr(iv, "realtime_settings", lambda st: {"enabled": True, "model": "gpt-realtime", "max_minutes": 8})
    monkeypatch.setattr(iv, "_mint", lambda st, body: sent.update(body) or {"value": "ek_test"})
    monkeypatch.setattr(iv, "_session_body", lambda rt, instructions: {"instructions": instructions})
    me = Actor(id="pt", site=S, role="patient", patient_id=p.id)
    out = iv.create_session(h, st, me, p.id, "Clinic", {"greeting": "Namaste {first_name}! I'm the {org} health assistant.",
                                                     "instructions": "You are talking by voice with {name}, a {age}-year-old.",
                                                     "language": language, "open_language": "en"})
    return out, sent["instructions"]


def test_interview_never_says_the_patient_as_a_name(monkeypatch):
    out, instr = _session(monkeypatch, language="en")
    assert out["greeting"] == "Namaste! I'm the Clinic health assistant."
    assert "the patient," not in instr and "with a" in instr and "You do not know the patient's name" in instr


def test_interview_uses_the_app_language_then_the_profile(monkeypatch):
    out, instr = _session(monkeypatch, language="hi")
    assert out["language"] == "hi" and out["greeting"].startswith("नमस्ते!") and "Speak Hindi from your very first word" in instr
    out, instr = _session(monkeypatch, demographics_lang="hi")              # nothing chosen in the app: the patient's own
    assert out["language"] == "hi"
    out, instr = _session(monkeypatch)                                        # neither: the portal's first language
    assert out["language"] == "en" and "Speak English" in instr


def test_interview_greets_by_name_only_when_identifiers_are_allowed(monkeypatch):
    out, _ = _session(monkeypatch, language="hi", send_ids=True)
    assert out["greeting"].startswith("नमस्ते Asha!")


def test_readings_from_a_finalized_page_are_dated_to_the_visit():
    from datetime import datetime, timezone
    h, p = make(FakeClient())
    h.create(DR, "definition", {"def_kind": "note_page", "key": "bp_sheet", "name": "BP", "config": {
        "blocks": [{"key": "sbp", "label": "BP systolic", "observation_code": "bp_systolic", "unit": "mmHg"}]}})
    d = [x for x in h.list(DR, "definition", None) if x.key == "bp_sheet"][0]
    h.transition(DR, "definition", d.id, "published")
    when = datetime(2022, 3, 14, 9, tzinfo=timezone.utc)
    enc = h.create(DR, "encounter", {"patient_id": p.id, "start_at": when})
    rec = h.create(DR, "clinical_record", {"patient_id": p.id, "encounter_id": enc.id})
    page = h.create(DR, "note_page", {"patient_id": p.id, "record_id": rec.id, "definition_key": "bp_sheet", "blocks": {"sbp": 124}})
    h.transition(DR, "note_page", page.id, "finalized")
    o = [x for x in h.list(DR, "observation", p.id) if x.code == "bp_systolic"][0]
    assert o.effective_at == when
