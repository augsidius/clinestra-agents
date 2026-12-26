"""Live decision support on a case sheet: alerts and work-up from the entered fields, cached until the page changes."""
import pytest

pytest.importorskip("cryptography")
pytest.importorskip("fastapi")

from conftest import TEST_PACKS  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from test_augsidius import FakeClient, FakeLLM  # noqa: E402

from clinestra import Actor, Harness  # noqa: E402
from clinestra_agents import secrets as sec  # noqa: E402
from clinestra_agents.providers.augsidius import AugsidiusServices  # noqa: E402
from clinestra_agents import create_app  # noqa: E402
from clinestra_agents.auth import APIKeyAuth  # noqa: E402
from clinestra_agents.case_support import case_text  # noqa: E402

S = "site_a"
KEYS = {"k_dr": {"id": "dr_a", "site": S, "role": "clinician"}}
DR = Actor(id="dr_a", site=S, role="clinician")
AUTH = {"Authorization": "Bearer k_dr"}


@pytest.fixture(autouse=True)
def master_key(monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("CLINESTRA_MASTER_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("CLINESTRA_SITE", S)
    sec.reset()
    yield
    sec.reset()


def setup(fake=None, llm=None):
    svc = AugsidiusServices(fake, {"workup": "example-workup"}) if fake else None
    h = Harness(packs=TEST_PACKS, **({"evidence_provider": svc.evidence, "clinical_services": svc} if svc else {}))
    if llm:
        h.llm = llm
    c = TestClient(create_app(harness=h, auth=APIKeyAuth(KEYS)))
    p = h.create(DR, "patient", {"name": "Ravi", "country": "IN", "gender": "male", "age_years": 47})
    consent = h.create(DR, "consent", {"patient_id": p.id, "consent_scope": "ai"})
    h.transition(DR, "consent", consent.id, "granted")
    rec = h.create(DR, "clinical_record", {"patient_id": p.id, "title": "Visit"})
    page = h.create(DR, "note_page", {"patient_id": p.id, "record_id": rec.id, "title": "Notes", "blocks": {}})
    return h, c, page


def test_case_text_lists_filled_fields_only():
    defn = {"config": {"blocks": [{"key": "chief_complaint", "label": "Chief complaint"},
                                  {"key": "bp_systolic", "label": "BP systolic", "unit": "mmHg"}]}}
    page = {"blocks": {"chief_complaint": "Chest tightness", "bp_systolic": 162, "history": "", "_ai_dictated": ["x"],
                       "medications": [{"medication_name": "Amlodipine", "dose": "5 mg"}]}}
    assert case_text(page, defn) == ["Chief complaint: Chest tightness", "BP systolic: 162 mmHg",
                                     "Medications: medication name: Amlodipine; dose: 5 mg"]


def test_alerts_follow_the_case_sheet_and_are_cached():
    fake = FakeClient()
    h, c, page = setup(fake)
    url = f"/v1/note-pages/{page.id}/decision-support"
    assert c.post(url, headers=AUTH).json()["status"] == "empty"            # nothing entered, nothing called
    assert not fake.calls
    h.update(DR, "note_page", page.id, {"blocks": {"chief_complaint": "Chest tightness", "plan": "Start clarithromycin"}})
    out = c.post(url, headers=AUTH).json()
    assert out["via"] == "clinical_models" and out["cards"][0]["indicator"] == "warning"
    assert out["workup"]["must_not_miss"] == ["Acute coronary syndrome"]
    assert out["workup"]["next_actions"][0]["label"] == "12-lead ECG"
    assert "Chest tightness" in fake.calls[0]["messages"][0]["content"]
    workup_call = [b for b in fake.calls if b["model"] == "example-workup"][-1]
    assert workup_call["messages"][0]["content"].startswith("47-year-old male.")   # this visit only, not the whole record
    n = len(fake.calls)
    again = c.post(url, headers=AUTH).json()
    assert again["cached"] is True and len(fake.calls) == n                 # unchanged page: no model call
    h.update(DR, "note_page", page.id, {"blocks": {"chief_complaint": "Chest tightness at rest"}})
    assert not c.post(url, headers=AUTH).json().get("cached") and len(fake.calls) > n


def test_site_model_gives_cards_without_clinical_models():
    llm = FakeLLM({"cards": [{"indicator": "critical", "summary": "Rule out ACS", "detail": "Exertional chest tightness"}]})
    h, c, page = setup(llm=llm)
    h.update(DR, "note_page", page.id, {"blocks": {"chief_complaint": "Chest tightness"}})
    out = c.post(f"/v1/note-pages/{page.id}/decision-support", headers=AUTH).json()
    assert out["via"] == "site_model" and out["cards"][0]["summary"] == "Rule out ACS" and out["workup"] is None


def test_says_so_when_nothing_is_connected():
    h, c, page = setup()
    h.update(DR, "note_page", page.id, {"blocks": {"chief_complaint": "Chest tightness"}})
    out = c.post(f"/v1/note-pages/{page.id}/decision-support", headers=AUTH).json()
    assert out["status"] == "unavailable" and out["cards"] == []
