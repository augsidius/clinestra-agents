"""OpenAI-compatible provider: thread translation both ways, tool calls, and the max_completion_tokens retry."""
import json

import httpx

from clinestra_agents import openai_compat as o


def test_openai_compat_round_trip():
    seen = []

    def handler(req):
        b = json.loads(req.content)
        seen.append(b)
        if len(seen) == 1:
            return httpx.Response(200, json={"model": "m", "usage": {"prompt_tokens": 5, "completion_tokens": 2}, "choices": [{"finish_reason": "tool_calls", "message": {
                "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "summarize_patient", "arguments": "{\"x\": 1}"}}]}}]})
        if "max_tokens" in b:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."}})
        return httpx.Response(200, json={"model": "m", "usage": {"prompt_tokens": 9, "completion_tokens": 1}, "choices": [{"finish_reason": "stop", "message": {"content": "done"}}]})

    c = o.Client("https://example.test/v1", "k")
    c._http = httpx.Client(transport=httpx.MockTransport(handler))
    tools = [{"name": "summarize_patient", "description": "d", "input_schema": {"type": "object", "properties": {}}}]
    thread = [{"role": "user", "content": "hi"}]

    r = c.create("m", "sys", thread, tools, 100)
    assert r.stop_reason == "tool_use"
    content = r.to_dict()["content"]
    assert content[0] == {"type": "tool_use", "id": "c1", "name": "summarize_patient", "input": {"x": 1}}

    thread += [{"role": "assistant", "content": content}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "ok"}]}]
    r = c.create("m", "sys", thread, tools, 100)
    assert r.stop_reason == "end_turn" and r.content[0].text == "done" and r.usage.input_tokens == 9

    sent = seen[1]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "tool"]
    assert sent[2]["tool_calls"][0]["id"] == "c1" and sent[3]["tool_call_id"] == "c1"
    assert seen[1]["tools"][0]["function"]["name"] == "summarize_patient"
    assert "max_completion_tokens" in seen[2] and "max_tokens" not in seen[2]


def test_every_openai_style_provider_is_reached_through_the_admin_api(monkeypatch):
    """Graphite, a local server and OpenAI itself differ only in address: add, test, route and run an agent step."""
    import pytest
    pytest.importorskip("cryptography")
    from cryptography.fernet import Fernet
    from clinestra import Harness
    from clinestra.state import SiteState
    from fastapi.testclient import TestClient

    from clinestra_agents import create_app, runtime, secrets as sec
    from clinestra_agents.auth import APIKeyAuth
    monkeypatch.setenv("CLINESTRA_MASTER_KEY", Fernet.generate_key().decode())
    sec.reset()
    calls = []

    def handler(req):
        calls.append((str(req.url), req.headers.get("authorization")))
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "m1"}, {"id": "m2"}]})
        return httpx.Response(200, json={"model": "m1", "choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]})

    real = httpx.Client
    monkeypatch.setattr(o.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    h = Harness(packs=("core",))
    c = TestClient(create_app(harness=h, auth=APIKeyAuth({"k": {"id": "boss", "site": "s", "role": "admin"}})))
    H = {"Authorization": "Bearer k"}
    cases = [("graphite", {}, "https://api.augsidius.care/v1"), ("graphite", {"base_url": "http://127.0.0.1:8700/v1"}, "http://127.0.0.1:8700/v1"),
             ("openai", {}, "https://api.openai.com/v1"), ("openai", {"base_url": "http://localhost:11434/v1/"}, "http://localhost:11434/v1")]
    for platform, config, base in cases:
        body = {"name": platform, "platform": platform, "config": config, "secrets": {"api_key": "sk-abc123456"}}
        prov = c.post("/v1/admin/providers", json=body, headers=H).json()
        assert "sk-abc123456" not in json.dumps(prov)
        out = c.post(f"/v1/admin/providers/{prov['id']}/test", json={}, headers=H).json()
        assert out["ok"] and out["models"] == ["m1", "m2"] and calls[-1] == (f"{base}/models", "Bearer sk-abc123456")
        assert c.post(f"/v1/admin/providers/{prov['id']}/test", json={"model_id": "m1"}, headers=H).json()["reply"] == "ok"
        assert c.put("/v1/admin/models/main", json={"provider_id": prov["id"], "model_id": "m1"}, headers=H).status_code == 200
        assert c.put("/v1/admin/routes", json={"agent": "main"}, headers=H).status_code == 200
        st = SiteState(h.store, "s")
        m, p = runtime.resolve(st, "agent")
        assert runtime.agent_step(st, m, p, "sys", [{"role": "user", "content": "hi"}], []).content[0].text == "ok"
        assert calls[-1][0] == f"{base}/chat/completions"
        assert [k for k, _ in runtime.stream_text(st, m, p, "sys", "hi")] == ["text", "final"]
    sec.reset()
