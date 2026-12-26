"""Engine changes from the clinical-engine instruction set. Neutral fixtures only."""
from conftest import TEST_PACKS
import json

import pytest

from clinestra import Actor, Harness
from clinestra_agents import secrets as sec
from clinestra_agents.deid import redact, secrets_from_patient
from clinestra_agents.defaults import DEFAULT_POLICY

S = "site_a"
DR = Actor(id="dr_a", site=S, role="clinician")
DR2 = Actor(id="dr_b", site=S, role="clinician")
ADMIN = Actor(id="admin", site=S, role="admin")
LEAD = Actor(id="lead_a", site=S, role="clinical_lead")
AGENT = Actor(id="bot", site=S, role="clinician", actor_type="agent")
SYS = Actor(id="system:reactions", site=S, role="system", actor_type="system")


@pytest.fixture
def h():
    return Harness(packs=TEST_PACKS)


def patient(h):
    return h.create(DR, "patient", {"name": "Asha", "country": "IN", "gender": "female", "age_years": 34})


def _evidence():
    return [{"id": "fx-1", "title": "Fixture source", "source_type": "local_sop"}]


def test_default_policy_does_not_send_identifiers():
    assert DEFAULT_POLICY["send_patient_identifiers"] is False


def test_deidentify_strips_name_phone_and_employee_number():
    patient_doc = {"name": "FORGE_TEST Worker", "demographics": {"phone": "9876543210"},
                   "custom_fields": {"employee_no": "E12345"}}
    text = redact(
        "See FORGE_TEST Worker, phone 9876543210, employee E12345.",
        secrets_from_patient(patient_doc),
    )
    assert "FORGE_TEST" not in text
    assert "9876543210" not in text
    assert "E12345" not in text


def test_reencrypt_round_trip():
    from cryptography.fernet import Fernet
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    token = Fernet(old.encode()).encrypt(json.dumps({"api_key": "TEST_ONLY_not_a_key"}).encode()).decode()
    moved = sec.reencrypt(token, old, new)
    assert json.loads(Fernet(new.encode()).decrypt(moved.encode()))["api_key"] == "TEST_ONLY_not_a_key"
    with pytest.raises(sec.SecretError):
        sec.reencrypt(moved, old, new)


def test_production_refuses_a_master_key_file(monkeypatch):
    monkeypatch.setenv("CLINESTRA_MODE", "production")
    monkeypatch.delenv("CLINESTRA_MASTER_KEY", raising=False)
    sec.reset()
    with pytest.raises(sec.SecretError, match="CLINESTRA_MASTER_KEY"):
        sec.master_source()
    sec.reset()


def test_master_key_needs_a_home_on_postgres(tmp_path, monkeypatch):
    from clinestra_agents import secrets as s
    monkeypatch.delenv("CLINESTRA_MASTER_KEY_FILE", raising=False)
    monkeypatch.setenv("CLINESTRA_DATABASE_URL", "postgresql://u:p@h/x")
    with pytest.raises(s.SecretError, match="CLINESTRA_MASTER_KEY"):
        s._key_file()
    monkeypatch.setenv("CLINESTRA_MASTER_KEY_FILE", str(tmp_path / "m.key"))
    assert s._key_file() == tmp_path / "m.key"
    monkeypatch.delenv("CLINESTRA_MASTER_KEY_FILE")
    monkeypatch.setenv("CLINESTRA_DATABASE_URL", f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    assert s._key_file().parent == tmp_path.resolve()
