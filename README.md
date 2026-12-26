# clinestra-agents

**AI agents for clinical care that can propose, but never decide.**

Agents built on the [clinestra](https://github.com/augsidius/clinestra) SDK. Fork this repository and make it yours. It is not published to PyPI.

> **Status: alpha.** This is decision support: a clinician keeps the judgement. Review prompts, skills and content clinically before using them with patients.

## What is in it

| Part | What it does |
|---|---|
| Agents at three levels | Personal, care team and patient |
| Skills | Named jobs an agent can run, such as a due list or red flags |
| Approvals | Team agents ask before they act |
| Your own model keys | Any OpenAI-compatible provider or local server, Augsidius Graphite, Anthropic, Amazon Bedrock, Google Vertex AI and Microsoft Foundry. Keys are encrypted and never returned. |
| Policy | Budgets, routing, an audit log, and patient identifiers removed by default |
| Clinical models | Optional Augsidius models as extra tools: evidence, extraction and decision cards |
| Voice interview | Patient intake by voice, used by the platform's portal |

The SDK enforces the safety rules, not the prompts: an agent needs the patient's `ai` consent, and every clinical change it wants becomes a proposal for a clinician.

## Run it

```bash
git clone https://github.com/augsidius/clinestra-agents
cd clinestra-agents
pip install -e ".[test]"
pytest
```

On its own, against a database:

```bash
export CLINESTRA_DATABASE_URL=sqlite:///care.db
export CLINESTRA_DEV_AUTH=1          # trusts identity headers: local only
uvicorn clinestra_agents:create_app --factory
```

Inside an app you already have:

```python
from clinestra_agents import attach

attach(app, harness, auth)           # auth turns a request into a clinestra Actor
```

With [clinestra-platform](https://github.com/augsidius/clinestra-platform): install both in one environment. The platform finds the agents by itself.

## Docs

| Doc | Covers |
|---|---|
| [running.md](docs/running.md) | Keys, sites, models and agent identity |
| [api.md](docs/api.md) | The routes |
| [clinical_models.md](docs/clinical_models.md) | Augsidius clinical models as tools |
| [clinical_ai.md](docs/clinical_ai.md) | For clinicians: what AI may and may not do |
| [ui_components.md](docs/ui_components.md) | Drawing agent output in React |

## Licence

AGPL-3.0-or-later. See [LICENSE](LICENSE) and [LICENSE-NOTICE.md](LICENSE-NOTICE.md). The clinestra SDK it builds on is Apache-2.0.
