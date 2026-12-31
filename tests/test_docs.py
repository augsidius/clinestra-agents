"""Run the curl calls in docs/customize.md, and keep docs/ui_components.md in step with the catalogue."""
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
from fastapi.testclient import TestClient  # noqa: E402

from clinestra import Harness  # noqa: E402
from clinestra_agents import content_blocks, create_app  # noqa: E402
from clinestra_agents.auth import APIKeyAuth  # noqa: E402
from clinestra_agents.defaults import DEFAULT_POLICY  # noqa: E402
from clinestra_agents.skills import DEFAULT_SKILLS  # noqa: E402

DOCS = Path(__file__).resolve().parents[1] / "docs"
CURL = re.compile(r"^curl -s (?:-X (\w+) )?\$API(\S+) .*?(?:-d '(.*?)')?$", re.S | re.M)


def test_customize_calls_run():
    text = (DOCS / "customize.md").read_text(encoding="utf-8")
    blocks = [b for b in re.findall(r"```bash\n(.*?)```", text, re.S)]
    calls = [CURL.search(b.strip()).groups() for b in blocks]
    assert len(calls) == 3
    c = TestClient(create_app(harness=Harness(packs=("core",)), auth=APIKeyAuth({"k": {"id": "admin_a", "site": "s", "role": "admin"},
                                                                                 "d": {"id": "dr", "site": "s", "role": "clinician"}})))
    admin, dr = {"Authorization": "Bearer k"}, {"Authorization": "Bearer d"}
    c.put("/v1/admin/policy", headers=admin, json={"inference_geo": "in"})
    for method, path, body in calls[:2]:
        r = c.request(method, "/v1" + path, headers=admin, json=json.loads(body))
        assert r.status_code == 200, r.text
    saved = next(a for a in c.get("/v1/admin/agents", headers=admin).json() if a["id"] == "diabetes_review")
    assert saved["level"] == "patient" and "summarize_patient" in saved["tools"]
    assert "diabetes_review" in {m["id"] for m in c.get("/v1/models", headers=dr).json()["data"]}
    team = c.get("/v1/ai/agents/teams", headers=dr).json()
    team = (team if isinstance(team, list) else team["agents"])[0]["id"]
    _, path, body = calls[2]
    r = c.post("/v1" + path.replace("$TEAM_AGENT_ID", team), headers=dr, json=json.loads(body))
    assert r.status_code != 422, r.text
    assert r.status_code in (200, 409, 503), r.text


@pytest.mark.parametrize("name", [*(k for k in DEFAULT_POLICY if k != "refusal_fallbacks"), *(s["id"] for s in DEFAULT_SKILLS)])
def test_customize_lists_every_setting_and_skill(name):
    assert f"`{name}`" in (DOCS / "customize.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("block", content_blocks.catalog(), ids=lambda b: b["type"])
def test_every_block_is_documented(block):
    assert f"| `{block['type']}` |" in (DOCS / "ui_components.md").read_text(encoding="utf-8")
