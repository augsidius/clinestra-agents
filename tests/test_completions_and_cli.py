"""Preset agents, the OpenAI-compatible API (with the real openai client against a live server) and the command line."""
import json
import socket
import threading
import time

import httpx
import pytest

pytest.importorskip("cryptography")
openai = pytest.importorskip("openai")
import uvicorn  # noqa: E402

from clinestra import Actor, Harness  # noqa: E402
from clinestra.state import SiteState  # noqa: E402
from clinestra_agents import agents as ag  # noqa: E402
from clinestra_agents import cli, completions, create_app, openai_compat, runtime  # noqa: E402
from clinestra_agents import secrets as sec  # noqa: E402
from clinestra_agents.auth import APIKeyAuth  # noqa: E402
from clinestra_agents.defaults import DEFAULT_AGENTS  # noqa: E402

S = "site_a"
DR = Actor(id="dr_a", site=S, role="clinician")
KEYS = {"k_admin": {"id": "admin_a", "site": S, "role": "admin"}, "k_dr": {"id": "dr_a", "site": S, "role": "clinician"},
        "k_nurse": {"id": "nurse_a", "site": S, "role": "nurse"}, "k_chw": {"id": "chw_a", "site": S, "role": "chw"},
        "k_bot": {"id": "bot", "site": S, "role": "clinician", "actor_type": "agent"}}
PRESETS = {"visit_prep", "case_workup_agent", "medication_safety", "care_planner", "cohort_watch", "evidence_assistant"}


@pytest.fixture
def srv(monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("CLINESTRA_MASTER_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("CLINESTRA_SITE", S)
    for k in ("CLINESTRA_URL", "CLINESTRA_API_KEY", "CLINESTRA_ACTOR", "CLINESTRA_MODE"):
        monkeypatch.delenv(k, raising=False)
    sec.reset()
    h = Harness(packs=("core",))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(harness=h, auth=APIKeyAuth(KEYS)), port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    end = time.time() + 15
    while not server.started and time.time() < end:
        time.sleep(0.02)
    h.url = f"http://127.0.0.1:{port}"
    yield h
    server.should_exit = True
    t.join(5)
    sec.reset()


def patient(h, name="Asha Devi", consent=True):
    p = h.create(DR, "patient", {"name": name, "country": "IN", "gender": "female", "age_years": 34})
    if consent:
        c = h.create(DR, "consent", {"patient_id": p.id, "consent_scope": "ai"})
        h.transition(DR, "consent", c.id, "granted")
    return p.id


def client(h, key="k_dr"):
    return openai.OpenAI(base_url=h.url + "/v1", api_key=key)


def ask(c, model, text="Summarise", **meta):
    return c.chat.completions.create(model=model, messages=[{"role": "user", "content": text}], metadata=meta)


class Model:
    """A scripted model behind the provider client: records what it was sent."""

    def __init__(self, h, monkeypatch, replies):
        self.seen, self.replies = [], list(replies)
        st = SiteState(h.store, S)
        st.kv_set("policy", {**completions_policy(), "inference_geo": "in"})
        monkeypatch.setattr(runtime, "resolve", lambda *a, **k: ({"model_id": "test-model"}, {"name": "test"}))

        def step(st, m, p, system, thread, tools):
            self.seen.append({"system": system, "thread": json.loads(json.dumps(thread)), "tools": {t["name"] for t in tools}})
            r = self.replies.pop(0)
            if isinstance(r, Exception):
                raise r
            msg = {"content": r, "tool_calls": None} if isinstance(r, str) else {
                "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": r[0], "arguments": json.dumps(r[1])}}]}
            handler = lambda req: httpx.Response(200, json={"model": "m", "usage": {"prompt_tokens": 7, "completion_tokens": 3},  # noqa: E731
                                                            "choices": [{"finish_reason": "stop" if isinstance(r, str) else "tool_calls", "message": msg}]})
            c = openai_compat.Client("https://example.test/v1", "k")
            c._http = httpx.Client(transport=httpx.MockTransport(handler))
            return c.create("m", "s", [{"role": "user", "content": "x"}], tools, 100)
        monkeypatch.setattr(runtime, "agent_step", step)


def completions_policy():
    from clinestra_agents.defaults import DEFAULT_POLICY
    return dict(DEFAULT_POLICY)


# ───────────────────────── presets ─────────────────────────
def test_presets_are_listed_as_models_for_the_right_roles(srv):
    ids = {k: {m.id for m in client(srv, k).models.list()} for k in ("k_dr", "k_nurse", "k_chw")}
    assert PRESETS | {"personal", "clinical_copilot"} <= ids["k_dr"]
    assert {"case_workup_agent", "care_planner"}.isdisjoint(ids["k_nurse"]) and "medication_safety" in ids["k_nurse"]
    assert "evidence_assistant" in ids["k_chw"] and "cohort_watch" not in ids["k_chw"]
    assert not {"personal_assistant", "care_coordination", "patient_coach"} & ids["k_dr"]  # templates and the patient's own coach
    one = client(srv).models.retrieve("medication_safety")
    assert one.model_extra["clinestra"]["needs_patient"] and "medication_review" in one.model_extra["clinestra"]["skills"]


def test_every_preset_has_working_skills_at_its_level(srv):
    st = SiteState(srv.store, S)
    for a in DEFAULT_AGENTS:
        got = ag.get(st, a["id"])
        assert "since" not in got and [s["id"] for s in ag.skills_of(st, got)] == a["skills"], a["id"]


def test_an_existing_site_gets_the_new_presets_and_keeps_its_choices(srv):
    st = SiteState(srv.store, "old_site")
    for a in DEFAULT_AGENTS:
        if a.get("since", 2) == 2 and a["id"] != "patient_coach":  # an administrator removed the coach
            ag.save(st, {**a, "name": "Our copilot"} if a["id"] == "clinical_copilot" else a, "admin_a")
    st.kv_set("agents_seed_version", 2)
    ids = {a["id"] for a in ag.all_agents(st)}
    assert PRESETS <= ids and "patient_coach" not in ids and ag.get(st, "clinical_copilot")["name"] == "Our copilot"
    ag.delete(st, "cohort_watch")
    assert "cohort_watch" not in {a["id"] for a in ag.all_agents(st)}


# ───────────────────────── OpenAI format ─────────────────────────
def test_completion_without_a_model_answers_from_the_record(srv):
    r = ask(client(srv), "clinical_copilot", patient_id=patient(srv))
    assert r.object == "chat.completion" and r.choices[0].finish_reason == "stop" and "Asha" in r.choices[0].message.content
    x = r.model_extra["clinestra"]
    assert x["level"] == "patient" and x["conversation_id"] and x["answered_by"] is None and any(s["ok"] for s in x["steps"])


def test_streaming_matches_the_format(srv):
    s = client(srv).chat.completions.create(model="clinical_copilot", stream=True, stream_options={"include_usage": True},
                                            messages=[{"role": "user", "content": "Summarise"}], metadata={"patient_id": patient(srv)})
    chunks = list(s)
    text = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
    assert chunks[0].choices[0].delta.role == "assistant" and "Asha" in text and len({c.id for c in chunks}) == 1
    assert chunks[-2].choices[0].finish_reason == "stop" and chunks[-2].model_extra["clinestra"]["conversation_id"]
    assert chunks[-1].choices == [] and chunks[-1].usage.total_tokens == 0


def test_the_rules_are_the_same_as_on_the_agent_route(srv):
    pid = patient(srv)
    dr = client(srv)
    for call, exc, words in [
            (lambda: ask(client(srv, "wrong"), "personal"), openai.AuthenticationError, "API key"),
            (lambda: ask(client(srv, "k_bot"), "personal"), openai.PermissionDeniedError, "not enabled"),
            (lambda: ask(client(srv, "k_nurse"), "care_planner", patient_id=pid), openai.PermissionDeniedError, "role nurse"),
            (lambda: ask(client(srv, "k_chw"), "cohort_watch"), openai.PermissionDeniedError, "role chw"),
            (lambda: ask(dr, "clinical_copilot"), openai.PermissionDeniedError, "metadata.patient_id"),
            (lambda: ask(dr, "evidence_assistant", patient_id=pid), openai.PermissionDeniedError, "never works on a patient"),
            (lambda: ask(dr, "gpt-4o"), openai.NotFoundError, "No agent"),
            (lambda: ask(dr, "personal", skill="red_flags"), openai.PermissionDeniedError, "not one of"),
            (lambda: ask(dr, "personal_assistant"), openai.BadRequestError, "template")]:
        with pytest.raises(exc) as e:
            call()
        assert words in e.value.body["message"], e.value.body


def test_no_consent_means_no_patient_data(srv):
    pid = patient(srv, "Kavita Rao", consent=False)
    r = ask(client(srv), "clinical_copilot", patient_id=pid)
    assert "Kavita" not in r.choices[0].message.content and not any(s["ok"] for s in r.model_extra["clinestra"]["steps"])


@pytest.mark.parametrize("extra,param", [
    ({"n": 2}, "n"), ({"tools": [{"type": "function", "function": {"name": "x"}}]}, "tools"), ({"response_format": {"type": "json_object"}}, "response_format"),
    ({"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:,"}}]}]}, "messages"),
    ({"messages": [{"role": "assistant", "content": "hi"}]}, "messages"), ({"messages": []}, "messages")])
def test_what_is_not_supported_is_refused_by_name(srv, extra, param):
    with pytest.raises(openai.BadRequestError) as e:
        client(srv).chat.completions.create(**{"model": "personal", "messages": [{"role": "user", "content": "hi"}], **extra})
    assert e.value.param == param and e.value.type == "invalid_request_error"


def test_a_resent_chat_continues_one_conversation(srv, monkeypatch):
    m = Model(srv, monkeypatch, ["First.", "Second.", "Again.", "Other."])
    c, pid = client(srv), patient(srv)
    msgs = [{"role": "system", "content": "Answer in Hindi."}, {"role": "user", "content": "One?"}]
    send = lambda ms, p=pid: c.chat.completions.create(model="clinical_copilot", messages=ms, metadata={"patient_id": p})  # noqa: E731
    a = send(msgs)
    msgs2 = msgs + [{"role": "assistant", "content": "First."}, {"role": "user", "content": "Two?"}]
    b = send(msgs2)
    conv = a.model_extra["clinestra"]["conversation_id"]
    assert b.model_extra["clinestra"]["conversation_id"] == conv
    assert [t["role"] for t in m.seen[1]["thread"]] == ["user", "assistant", "user"]
    assert "Answer in Hindi." in m.seen[0]["system"] and "never widens" in m.seen[0]["system"] and a.usage.total_tokens == 10
    # asked again from the same point: a conversation of its own, with the earlier turns as given
    again = send(msgs2)
    assert again.model_extra["clinestra"]["conversation_id"] != conv
    assert [t["content"] for t in m.seen[2]["thread"]] == ["One?", "First.", "Two?"]
    # the same text about another patient never picks up this conversation
    other = send(msgs2 + [{"role": "assistant", "content": "Again."}, {"role": "user", "content": "Three?"}], patient(srv, "Ravi Kumar"))
    assert other.model_extra["clinestra"]["conversation_id"] not in (conv, again.model_extra["clinestra"]["conversation_id"])


def test_a_conversation_stays_with_its_patient(srv):
    c = client(srv)
    conv = ask(c, "clinical_copilot", patient_id=patient(srv)).model_extra["clinestra"]["conversation_id"]
    other = patient(srv, "Ravi Kumar")
    with pytest.raises(openai.PermissionDeniedError):
        ask(c, "clinical_copilot", patient_id=other, conversation_id=conv)
    r = httpx.post(f"{srv.url}/v1/ai/agents/clinical_copilot/chat", headers={"Authorization": "Bearer k_dr"},
                   json={"message": "hi", "conversation_id": conv, "context": {"patient_id": other}})
    assert r.status_code == 403


def test_a_clinical_change_comes_back_as_a_proposal(srv, monkeypatch):
    pid = patient(srv)
    m = Model(srv, monkeypatch, [("medication_propose", {"data": {"code": "metformin", "display": "Metformin", "dose": "500 mg"}, "rationale": "HbA1c 8"}),
                                 "I proposed metformin."])
    x = ask(client(srv), "medication_safety", "Start metformin", patient_id=pid).model_extra["clinestra"]
    assert [s["ok"] for s in x["steps"]] == [True], x["steps"]
    assert x["proposals"][0]["status"] == "pending" and not srv.list(DR, "medication", pid)
    assert not {"render_blocks", "ui_open"} & m.seen[0]["tools"]  # a plain client could not show them


def test_provider_failure_is_reported_once_and_not_retried(srv, monkeypatch):
    m = Model(srv, monkeypatch, [openai_compat.OpenAICompatError(500, "secret detail")] * 4)
    with pytest.raises(openai.InternalServerError) as e:
        ask(client(srv), "personal", "hi")
    assert len(m.seen) == 1 and "secret detail" not in str(e.value)
    with pytest.raises(openai.APIError) as e:
        list(client(srv).chat.completions.create(model="personal", messages=[{"role": "user", "content": "hi"}], stream=True))
    assert len(m.seen) == 2 and "AI provider error" in str(e.value) and "secret detail" not in str(e.value)


def test_a_slow_agent_keeps_the_stream_open(srv, monkeypatch):
    monkeypatch.setattr(completions, "KEEPALIVE_SECONDS", 0.05)
    real = ag.chat
    monkeypatch.setattr(ag, "chat", lambda *a, **k: (time.sleep(0.4), real(*a, **k))[1])
    body = {"model": "personal", "stream": True, "messages": [{"role": "user", "content": "hi"}]}
    raw = httpx.post(f"{srv.url}/v1/chat/completions", json=body, headers={"Authorization": "Bearer k_dr"}).text
    assert raw.count(": the agent is working") >= 2 and raw.endswith("data: [DONE]\n\n")
    assert list(client(srv).chat.completions.create(model="personal", messages=[{"role": "user", "content": "hi"}], stream=True))


# ───────────────────────── command line ─────────────────────────
@pytest.fixture
def remote(srv, monkeypatch):
    monkeypatch.setenv("CLINESTRA_URL", srv.url + "/v1")
    monkeypatch.setenv("CLINESTRA_API_KEY", "k_dr")
    return srv


def test_cli_against_a_server(remote, capsys):
    pid = patient(remote)
    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "medication_safety" in out and "Patient (needs --patient)" in out
    assert cli.main(["show", "medication_safety"]) == 0 and "medication_review" in capsys.readouterr().out
    assert cli.main(["chat", "clinical_copilot", "--patient", pid, "How", "is", "she?"]) == 0 and "Asha" in capsys.readouterr().out
    assert cli.main(["chat", "visit_prep", "--patient", pid, "--skill", "pre_visit_brief", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["clinestra"]["skill"] == "pre_visit_brief"
    assert cli.main(["chat", "clinical_copilot", "hi"]) == 1 and "patient_id" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["chat", "clinical_copilot", "hi", "--patnt", pid])
    assert "--patnt" in capsys.readouterr().err
    assert cli.main(["show", "nobody"]) == 1 and "clinestra-agents list" in capsys.readouterr().err


def test_cli_interactive_chat_keeps_the_conversation(remote, monkeypatch, capsys):
    m = Model(remote, monkeypatch, ["Hello.", "Still here."])
    lines = iter(["hi", "and now?", ""])
    monkeypatch.setattr("builtins.input", lambda *_: next(lines))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    assert cli.main(["chat", "personal"]) == 0
    assert "Still here." in capsys.readouterr().out and len(m.seen[1]["thread"]) == 3


def test_cli_approves_what_a_team_agent_asked_for(remote, capsys):
    pid = patient(remote)
    rec = ag.request_approval(SiteState(remote.store, S), {"id": "team__x"}, "care_task_request", {"title": "Dressing change", "assignee_role": "nurse"},
                              {"id": "dr_a"}, pid, None)
    assert cli.main(["approve", rec["id"]]) == 0 and "Approved: Dressing change" in capsys.readouterr().out
    assert [t.title for t in remote.list(DR, "task", pid)] == ["Dressing change"]


def test_cli_on_a_local_database(srv, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLINESTRA_DATABASE_URL", f"sqlite:///{(tmp_path / 'care.db').as_posix()}")
    assert cli.main(["list"]) == 1 and "--as" in capsys.readouterr().err
    assert cli.main(["list", "--as", "dr_a:clinician"]) == 0 and "care_planner" in capsys.readouterr().out
    assert cli.main(["chat", "personal", "--skill", "plan_my_day", "--as", "dr_a:clinician"]) == 0 and "My Work" in capsys.readouterr().out
    assert cli.main(["chat", "care_planner", "hi", "--as", "nurse_a:nurse"]) == 1 and "role nurse" in capsys.readouterr().err
    monkeypatch.setenv("CLINESTRA_MODE", "production")
    assert cli.main(["list", "--as", "dr_a:clinician"]) == 1 and "CLINESTRA_API_KEY" in capsys.readouterr().err
