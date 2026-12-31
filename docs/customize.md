# Customize agents

Agents, skills, tools and policy are settings for each site. An administrator changes them at `/v1/admin`, and the changes apply at once. `$API` is your server's `/v1` address and `$AUTH` an administrator's `Authorization: Bearer` header.

## Levels

An agent's level decides what it can see and do. The level's limits apply whatever its prompt says.

| Level | Works on | Can | Can't |
|---|---|---|---|
| `personal` | One staff member's own work | Plan, search the library, draft messages | Open a patient's record or change anything |
| `team` | One care team or setting | See queues and workload, write handovers, run unattended with read-only tools | Open one patient's clinical record |
| `patient` | One patient, opened by a person | Read the record with `ai` consent, draft, propose changes | Act on its own, sign or finalize |

## Add an agent

```bash
curl -s -X PUT $API/admin/agents/diabetes_review -H "$AUTH" -H 'Content-Type: application/json' -d '{
  "id": "diabetes_review",
  "name": "Diabetes review",
  "level": "patient",
  "audience": ["clinician", "nurse"],
  "system_prompt": "Prepare the annual diabetes review. List what is missing before you suggest anything.",
  "tools": ["observation_list", "medication_list", "summarize_patient", "fetch_evidence", "render_blocks"],
  "skills": ["pre_visit_brief", "medication_review"]
}'
```

It is then available everywhere: the routes, `clinestra-agents chat diabetes_review`, and as a model in any OpenAI client.

| Field | Purpose |
|---|---|
| `level` | `personal`, `team` or `patient` |
| `audience` | Roles that can use it |
| `system_prompt` | Its instructions |
| `tools` | Tools it can call. `*` matches, as in `*_list` |
| `skills` | Skills it offers |
| `model_alias` | A model from `/v1/admin/models`, instead of the site's default |
| `enabled` | `false` hides it |

`DELETE /v1/admin/agents/{id}` removes an agent. The `personal_assistant` and `care_coordination` templates can be edited or turned off, but not deleted.

## Add a skill

A skill is a named job with its own instructions and tools.

```bash
curl -s -X PUT $API/admin/skills/foot_check -H "$AUTH" -H 'Content-Type: application/json' -d '{
  "id": "foot_check",
  "name": "Foot check",
  "level": "patient",
  "description": "When the last foot check was and what it found.",
  "instructions": "Find the latest foot examination. If there is none in 12 months, say so first.",
  "tools": ["observation_list", "note_page_list"],
  "starter": "When was the last foot check?"
}'
```

Built-in skills:

| Level | Skills |
|---|---|
| `personal` | `plan_my_day`, `library_search`, `evidence_lookup`, `draft_message` |
| `team` | `due_list`, `handover_note`, `workload_balance`, `waiting_decisions`, `cohort_alerts`, `cohort_question` |
| `patient` | `pre_visit_brief`, `red_flags`, `medication_review`, `draft_case_sheet`, `next_steps`, `case_workup`, `decision_support`, `draft_care_plan` |

## Run a team skill on a schedule

A team skill can run without a person, using read-only tools. Its `schedule` field is a label for people. The server doesn't start it, so call the route from your own scheduler:

```bash
curl -s $API/ai/agents/$TEAM_AGENT_ID/runs -H "$AUTH" -H 'Content-Type: application/json' -d '{"skill_id": "due_list"}'
```

`GET` on the same route returns the reports.

## Policy

`PUT /v1/admin/policy` changes any of these for the site.

| Setting | Default | Purpose |
|---|---|---|
| `ai_enabled` | `true` | Turns AI off for the site |
| `inference_geo` | empty | Region where the model runs. No model is called until it is set |
| `send_patient_identifiers` | `false` | Allows names, phone numbers and ids to reach the model provider |
| `allowed_roles` | clinician, nurse, chw, coordinator | Who can use AI |
| `tool_access` | by role | `read`, `write` and `navigate` tools for each role |
| `disabled_tools` | none | Tools nobody can use |
| `daily_token_budget` | 2,000,000 | For the whole site |
| `per_user_daily_token_budget` | 300,000 | For one person |
| `max_agent_steps` | 8 | Tool calls in one answer |
| `store_conversation_content` | `true` | Off: messages are forgotten after each step |
| `log_prompt_text` | `false` | Off: the audit log keeps only metadata |

Even with `send_patient_identifiers` off, clinical content is still sent to the model. Choose a provider you are allowed to share it with.

## Change the prompts and tools

| Route | Does |
|---|---|
| `GET /v1/admin/prompts`, `PUT /v1/admin/prompts/{feature}` | Reads and replaces the prompts, with their history |
| `GET /v1/admin/tools`, `PUT /v1/admin/tools/{name}` | Lists every tool, and turns one off or limits its levels and roles |

Have a clinician review prompts and skills before staff use them with patients.
