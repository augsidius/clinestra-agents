# Augsidius clinical models as tools (optional)

The agent reasons on the model you configure, from [any provider](running.md#choose-a-provider). Hosted clinical models can be added beside it as extra tools. Set a key in the environment of the server:

| Variable | Default | Purpose |
|---|---|---|
| `AUGSIDIUS_API_KEY` | none | Turns the tools on |
| `AUGSIDIUS_BASE_URL` | `https://api.augsidius.care/v1` | Address of the API |
| `AUGSIDIUS_MODELS` | see below | Which model serves each purpose, as `purpose=model,purpose=model` |
| `AUGSIDIUS_MODE` | none | Passed on with each call |

| Purpose | Tool | What it returns | Default model |
|---|---|---|---|
| `evidence` | `fetch_evidence` | A cited answer and its citations | `aug-evidence-qa` |
| `cards` | `decision_cards` | CDS Hooks cards marked critical, warning or info | `aug-cds` |
| `extract` | `extract_entities` | Coded entities. Measured values become observation proposals | `aug-extract` |
| `workup` | `case_workup` | Problems, possible conditions, missing observations and next best actions, re-planned as answers come in | none: the tool is offered only when you set a model |
| `care-plan`, `triage` | `clinical_model` | A draft plan, or an urgency with reasons | none: the site's own model does it |

`GET {base_url}/models` lists the models your key can use.

In your own code:

```python
from clinestra_agents.providers.augsidius import from_env
h = Harness(store=..., **from_env())
```

Without a key these tools are not offered, and `fetch_evidence` uses the evidence in the packs. If a model is not enabled for your key, the tool returns `{"available": false, "code": ...}` and the agent carries on with the built-in tools. Consent and permission checks apply as they do to every other tool.

To add another vendor's clinical service, pass your own object with the same methods as `Harness(clinical_services=...)`.
