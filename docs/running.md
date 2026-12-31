# Running the agents

## Install

The agents aren't on PyPI. Fork [clinestra-agents](https://github.com/augsidius/clinestra-agents), then:

```bash
git clone https://github.com/augsidius/clinestra-agents
cd clinestra-agents
pip install -e .
```

Run them in one of three ways:

| Way | How |
|---|---|
| With [clinestra-platform](https://github.com/augsidius/clinestra-platform/blob/main/docs/quickstart.md) | Install both in one environment. The platform finds the agents by itself |
| On their own | `clinestra-agents serve`, with `CLINESTRA_DATABASE_URL` and `CLINESTRA_API_KEYS` set |
| In your own FastAPI app | `attach(app, harness, auth)`, below |

```python
from clinestra_agents import attach

attach(app, harness, auth)           # auth turns a request into a clinestra Actor
```

`examples/keys.example.json` has sample keys for a local try. Then [connect a model](#choose-a-provider).

## Routes

| Prefix | What |
|---|---|
| `/v1/ai` | `POST /v1/ai` (streamed feature text, or one tool step), `GET /v1/ai/status`, agents, runs and approvals |
| `/v1/admin` | Model providers with your own keys, models and routing, policy, prompts, usage and audit, agents, skills and tools |

## Keys and secrets

- Provider keys (any provider listed below) and the OpenAI realtime key are
  entered by an administrator, sent once, and stored **Fernet-encrypted** in the harness store. Responses only ever
  carry masked hints; secrets are write-only (rotate by sending a new value).
- Master key: `CLINESTRA_MASTER_KEY` (a Fernet key from your secrets manager) or, failing that, a key file
  (`CLINESTRA_MASTER_KEY_FILE`, default `clinestra_master.key` next to `CLINESTRA_DB`) created on first use. Back it
  up: losing it means re-entering keys.

## Choose a provider

An administrator adds a provider, adds a model from it, then routes features to that model.

| `platform` | Use it for | Needs |
|---|---|---|
| `openai` | OpenAI, and anything that speaks its Chat Completions API: Azure OpenAI, OpenRouter, Groq, Together, DeepSeek, Mistral, Gemini's compatible endpoint, LiteLLM, or your own vLLM, Ollama or LM Studio | `base_url` (default OpenAI), `api_key` if the server wants one |
| `graphite` | Augsidius Graphite API, hosted or your own server | `api_key`, and `base_url` for your own server (default `https://api.augsidius.care/v1`) |
| `anthropic` | Claude on the Anthropic API | `api_key` |
| `bedrock`, `vertex`, `foundry` | Claude on Amazon, Google or Microsoft | Cloud credentials |

```bash
API=http://127.0.0.1:8000/v1/admin
curl -X POST $API/providers -H "Authorization: Bearer $ADMIN_KEY" -H "Content-Type: application/json" \
  -d '{"name": "Graphite", "platform": "graphite", "secrets": {"api_key": "YOUR_KEY"}}'
curl -X POST $API/providers/PROVIDER_ID/test -H "Authorization: Bearer $ADMIN_KEY" -H "Content-Type: application/json" -d '{}'
curl -X PUT $API/models/main -H "Authorization: Bearer $ADMIN_KEY" -H "Content-Type: application/json" \
  -d '{"provider_id": "PROVIDER_ID", "model_id": "MODEL_ID"}'
curl -X PUT $API/routes -H "Authorization: Bearer $ADMIN_KEY" -H "Content-Type: application/json" -d '{"agent": "main"}'
curl -X PUT $API/policy -H "Authorization: Bearer $ADMIN_KEY" -H "Content-Type: application/json" -d '{"inference_geo": "in"}'
```

The last call records the region where the provider runs the model. Agents don't call any model until it is set.

With no model named, `test` checks the key and lists the models it can use (`openai` and `graphite`). Agents work through
tools, so choose a model that supports tool calls. One that doesn't can still answer in text, but can't read the record.

The voice interview is the exception: it needs an OpenAI realtime key.

## Per site

All AI state lives in the harness store as private document kinds (`_ai.*`, `_portal.*`), scoped to the caller's site:
settings, providers, models, routes, policy, prompts, agents, model threads, the AI audit log, the admin log and
portal sign-in state. None of it is a clinical concept or reaches the patient timeline.

Admin access: role `admin`, or an actor listed in the site's admins (seeded from `CLINESTRA_ADMINS` on first use,
then edited in the platform).

## Models in the harness

When a site routes a model to `agent`, `h.llm` is a `TenantLLM` (an `LLMProvider`) on that model, so the harness
tools (`summarize_patient(prose=True)`, `extract_observations`, `clinical_reasoning`, `generate_definition`) use it and
`/v1/health` reports `llm: true`. Outside a request it uses the install's main site (`CLINESTRA_SITE`, else the
`portal_service` key's site, else the first staff key's site).

## Agent identity

Agents are [per-site configuration](customize.md): name, audience, level, model, prompt and tools. They
run as the `clinestra_agent` identity (`actor_type=agent`), through the same harness calls as the HTTP API, so the harness
enforces AI consent and turns clinical changes into proposals. Without a model they answer from the deterministic
harness tools. Service identities (`clinestra_agent`, `portal_service`) are taken from the keys file when present there,
otherwise built in-process with fixed roles; they cannot be used over HTTP unless an administrator issues a key.
