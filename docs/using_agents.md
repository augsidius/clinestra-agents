# Using the agents

The agents answer in three places: the terminal, any OpenAI client, and the routes in [the agent API](api.md). The same rules apply in all three: who may use an agent, the site's policy and budget, the patient's AI consent, and a proposal for every clinical change.

## Preset agents

Every site starts with these. An administrator can [edit, turn off or add agents](customize.md).

| Agent | Level | For | What it does |
|---|---|---|---|
| `personal` | Personal | All staff | Plans your day, searches the library, drafts messages |
| `evidence_assistant` | Personal | All staff | Answers general clinical questions with citations |
| `team__<care team>` | Care team | All staff | Due and overdue work, handovers, workload. One per care team. |
| `cohort_watch` | Care team | Clinician, nurse, coordinator | Who has an abnormal result or overdue care, and how many |
| `clinical_copilot` | Patient | Clinician, nurse | General work on one patient |
| `visit_prep` | Patient | Clinician, nurse | Pre-visit brief, red flags, draft case sheet |
| `case_workup_agent` | Patient | Clinician | Emergencies to rule out, what to check next, next steps |
| `medication_safety` | Patient | Clinician, nurse | Medicines against conditions, results and allergies |
| `care_planner` | Patient | Clinician | Drafts goals, team tasks and self-care |
| `patient_coach` | Patient | The patient | Check-ins and education in the patient app |

Without a model, agents answer from the deterministic tools and say so. Connect one as described in [Run the agents](running.md#choose-a-provider). `evidence_assistant` needs an evidence source, and `case_workup_agent` is most useful with [Augsidius clinical models](clinical_models.md).

A site that already runs the agents gets the new presets once, on first use after the upgrade. Agents an administrator edited or deleted stay as they are.

## From the terminal

Installing the package adds the `clinestra-agents` command.

```bash
export CLINESTRA_DATABASE_URL=sqlite:///care.db
export CLINESTRA_ACTOR=dr_rao:clinician      # who you are, on your own machine

clinestra-agents list
clinestra-agents show medication_safety
clinestra-agents chat visit_prep --patient pat_123 --skill pre_visit_brief
clinestra-agents chat medication_safety --patient pat_123 "Is clarithromycin safe to add?"
clinestra-agents chat personal               # no message: an interactive chat
```

To use a running server, set its address and your key instead. In production this is the only way, because identity must come from a key.

```bash
export CLINESTRA_URL=https://care.example.org
export CLINESTRA_API_KEY=...
```

`--json` prints the full answer. A message can also be piped in. When a care team's agent asks for a task, `clinestra-agents approve <id>` or `reject <id>` decides it. `clinestra-agents serve` runs the server.

## From an OpenAI client

`GET /v1/models` lists the agents you can use, and `POST /v1/chat/completions` talks to one. The API key is a Clinestra key and `model` is the agent's id.

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="YOUR_CLINESTRA_KEY")
reply = client.chat.completions.create(
    model="medication_safety",
    messages=[{"role": "user", "content": "Is clarithromycin safe to add?"}],
    metadata={"patient_id": "pat_123"},
)
print(reply.choices[0].message.content)
print(reply.model_extra["clinestra"]["proposals"])
```

What goes in `metadata` (all optional, all strings):

| Key | Meaning |
|---|---|
| `patient_id` | The patient. Needed by patient agents, refused by personal ones. |
| `encounter_id` | The visit, for patient agents |
| `skill` | Start one of the agent's skills |
| `conversation_id` | Continue a conversation. It must be about the same patient. |
| `ui_blocks` | `"true"` lets the agent answer with [UI blocks](ui_components.md) and open screens |

What the format has no place for comes back in `clinestra`: `conversation_id`, `steps`, `proposals`, `approvals`, `ui_blocks`, `ui_actions` and `answered_by` (the model behind the agent). In a stream it is on the last chunk with a `finish_reason`. Decide an approval at `POST /v1/ai/approvals/{id}`.

How it differs from OpenAI's own API:

- A client that resends the whole chat stays in one conversation. A chat edited along the way starts a new one.
- System messages can set tone, language and format. They can't widen what the agent may do.
- With `stream: true` the text arrives when the agent has finished its tool steps, not word by word. The connection is kept open meanwhile.
- `temperature`, `max_tokens` and similar fields are accepted and not used. The administrator sets the model.
- `tools`, `n` above 1, images and JSON output are refused with a `400`. To give Clinestra's tools to your own model, use `/v1/tools`.
- A failed call tells the client not to retry by itself, because a repeated turn could propose the same change twice.
