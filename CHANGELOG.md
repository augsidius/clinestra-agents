# Changelog

## Unreleased

- Preset agents: visit preparation, case work-up, medication safety, care planner, cohort watch and evidence assistant. Existing sites get them once; edited or deleted agents are left alone.
- OpenAI-compatible API: `GET /v1/models` and `POST /v1/chat/completions`, with an agent as the model.
- `clinestra-agents` command: list, show, chat, approve, reject and serve.
- A conversation can only be continued for the patient it is about. The chat route now refuses a mismatch with `403`.
- Shared agents can exist at the personal and care team levels, and their audience is checked there too.

## 0.1.0

First release as its own repository. The code comes from `clinestra` 0.3 (`clinestra.server.agentic`).

- Runs on its own, inside your app, or with clinestra-platform.
- Works with any OpenAI-compatible provider, the Augsidius Graphite API, and Claude on Anthropic, Bedrock, Vertex and Foundry.
- Optional Augsidius clinical models as tools, turned on by `AUGSIDIUS_API_KEY`.
- New built-in skills: work up the case, alerts and decision cards, draft a care plan, and alerts across the cohort.
