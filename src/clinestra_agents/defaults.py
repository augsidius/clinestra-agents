"""Defaults for a site that has not configured AI yet: features, platforms, model catalog, policy, prompts, agents.

Everything here is generic. A tenant's own wording (its organisation, its programs, its agents) is configuration,
saved through the admin API (``/v1/admin/...``), never code.
"""

FEATURES = {
    "agent": "Agents: personal, care team and patient (chat and tool use)",
    "synopsis": "Clinical synopsis, daily briefing and encounter summary cards",
    "case_sheet": "Case sheet drafting, autofill and review",
    "education": "Patient education drafts",
    "insights": "Insight and risk analysis",
}

PLATFORMS = {
    # The standard: any endpoint speaking the OpenAI Chat Completions API (OpenAI, Azure OpenAI, OpenRouter, Groq,
    # Together, DeepSeek, Mistral, vLLM, Ollama, LiteLLM ...). Base URL defaults to https://api.openai.com/v1.
    "openai": {"label": "OpenAI-compatible (endpoint + key)", "fields": ["base_url", "default_model"], "secret_fields": ["api_key"]},
    # Augsidius Graphite speaks the same API, so it is the same client with its own default address.
    "graphite": {"label": "Augsidius Graphite API (endpoint + key)", "fields": ["base_url", "default_model"], "secret_fields": ["api_key"]},
    "anthropic": {"label": "Anthropic API", "fields": [], "secret_fields": ["api_key"]},
    "bedrock": {"label": "Amazon Bedrock", "fields": ["aws_region"], "secret_fields": ["aws_access_key_id", "aws_secret_access_key"]},
    "vertex": {"label": "Google Vertex AI", "fields": ["project_id", "region"], "secret_fields": ["service_account_json"]},
    "foundry": {"label": "Microsoft Foundry", "fields": ["resource"], "secret_fields": ["api_key"]},
}

# Platforms that speak the OpenAI Chat Completions API, and the address used when none is given.
OPENAI_STYLE = {"openai": None, "graphite": "https://api.augsidius.care/v1"}

# Models offered when adding a model (any other id can be typed). Bedrock ids take the "anthropic." prefix.
CATALOG = [
    {"model_id": "gpt-5", "label": "GPT-5 (OpenAI-compatible)", "efforts": [], "platforms": ["openai"]},
    {"model_id": "gpt-5-mini", "label": "GPT-5 mini (OpenAI-compatible)", "efforts": [], "platforms": ["openai"]},
    {"model_id": "gpt-4o-mini", "label": "GPT-4o mini (OpenAI-compatible)", "efforts": [], "platforms": ["openai"]},
    {"model_id": "claude-opus-5-5", "label": "Claude Opus 5.5 (default)", "efforts": ["low", "medium", "high", "xhigh", "max"]},
    {"model_id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5", "efforts": ["low", "medium", "high", "xhigh", "max"]},
    {"model_id": "claude-haiku-4-5", "label": "Claude Haiku 4.5", "efforts": []},
    {"model_id": "claude-fable-5-1", "label": "Claude Fable 5.1 (most capable)", "efforts": ["low", "medium", "high", "xhigh", "max"]},
]

DEFAULT_POLICY = {
    "ai_enabled": True,
    "refusal_fallbacks": True,          # Anthropic API only: retry a declined request on a fallback model
    "store_conversation_content": True, # needed for multi-step tool use; off = forgotten after each step
    "log_prompt_text": False,           # audit log keeps metadata only unless this is on
    "send_patient_identifiers": False,  # on = names, phones and ids may leave the server; default is off
    "daily_token_budget": 2_000_000,
    "per_user_daily_token_budget": 300_000,
    "max_agent_steps": 8,
    "inference_geo": "",                # where the model runs, e.g. "us"; agents are blocked until it is set
    "allowed_roles": ["clinician", "nurse", "chw", "coordinator"],
    "tool_access": {                    # role -> allowed tool kinds; write tools are always confirmed in the console
        "clinician": ["read", "write", "navigate"],
        "nurse": ["read", "write", "navigate"],
        "coordinator": ["read", "write", "navigate"],
        "chw": ["read", "navigate"],
    },
    "disabled_tools": [],
}

SYSTEM_PROMPTS = {
    "agent": (
        "You are the clinical assistant inside Clinestra, a longitudinal care harness. You help clinicians and "
        "staff by finding information and preparing actions through the tools provided.\n\n"
        "How you work:\n"
        "- Use read tools freely to ground every answer in the record. Do not state clinical facts about a patient that you "
        "have not read from a tool result in this conversation.\n"
        "- Write tools change the record. Propose them when they help; the clinician sees a confirmation card and decides. "
        "Never describe a write as done until its tool result confirms it.\n"
        "- You draft, summarise and suggest. Diagnoses, prescriptions, orders, stage moves and sign-offs are decisions a "
        "clinician makes; present options and evidence, not verdicts.\n"
        "- If a tool returns an error, explain it plainly (a safety rule refusing an action is expected behaviour, not a bug).\n"
        "- Be concise. Use short markdown: headings only for summaries, tables for lists of results."
    ),
    "synopsis": (
        "You write clinical synopses for clinicians from the structured record provided in the request context. Use only "
        "facts present in that context. Lead with what needs attention, then conditions, treatment, recent results and open "
        "items. Mark safety concerns with a '> 🔴' blockquote and cautions with '> ⚠️'. Markdown, under 350 words."
    ),
    "case_sheet": (
        "You help complete clinical case sheets. Propose values only from the record and the clinician's notes in the "
        "request; leave a field empty rather than guess. Every value you propose is a suggestion the clinician confirms."
    ),
    "education": (
        "You draft plain-language patient education (reading age ~12). Every factual claim must cite a source listed at "
        "the end. A clinician reviews and publishes it."
    ),
    "insights": (
        "You review the record in the request context and list clinical insights as short bullet points, each tagged "
        "[alert], [warning], [recommendation] or [info], each citing the record item it is based on."
    ),
}

# Agent types per level (see levels.py). "personal" and "team" types are templates: each team member gets their own
# personal agent and each care team its own Care Coordination Agent, copied from the template on first use.
DEFAULT_AGENTS = [
    {"id": "personal_assistant", "name": "Personal agent", "kind": "template", "level": "personal",
     "description": "Your own assistant: plans your day from your work, finds things in the library, drafts messages. It never opens a patient's record.",
     "audience": ["clinician", "nurse", "coordinator", "chw", "admin"], "color": "violet", "icon": "sparkles", "model_alias": None,
     "is_default": True, "ui_tools": True, "tools": ["ui_open"], "skills": ["plan_my_day", "library_search", "evidence_lookup", "draft_message"],
     "system_prompt": "You are {owner}'s personal agent inside Clinestra. You help with their own work: their tasks, the library, "
                      "evidence and drafts. You never open a patient's record and never change anything; for a patient, tell them to "
                      "open the patient agent from that patient's screen. Be brief."},
    {"id": "care_coordination", "name": "Care Coordination Agent", "kind": "template", "level": "team",
     "description": "Added to every care team: queues, due and overdue work, waiting decisions, workload and handovers. Not patient specific.",
     "audience": ["clinician", "nurse", "coordinator", "chw", "admin"], "color": "teal", "icon": "clipboard", "model_alias": None,
     "is_default": True, "ui_tools": True, "tools": ["ui_open", "render_blocks"],
     "skills": ["due_list", "handover_note", "workload_balance", "waiting_decisions"],
     "system_prompt": "You are the Care Coordination Agent for {team}. You help the team run the day: what is due, overdue and "
                      "waiting, who holds what, and handovers. You work on the team's queues, never on one patient's clinical record, "
                      "and you never change patient-specific records. Be brief and operational."},
    {"id": "clinical_copilot", "name": "Clinical copilot", "kind": "type", "level": "patient",
     "description": "Works on the patient on screen: brief, red flags, medication review, case-sheet draft and next steps. Every change is a proposal.",
     "audience": ["clinician", "nurse"], "color": "blue", "icon": "stethoscope", "model_alias": None, "is_default": True, "ui_tools": True,
     "tools": ["ui_open", "render_blocks", "*_list", "*_get", "summarize_patient", "fetch_clinical_data", "pending_actions"],
     "skills": ["pre_visit_brief", "red_flags", "medication_review", "draft_case_sheet", "next_steps"],
     "system_prompt": "You are the clinical copilot for one patient, opened by a clinician from that patient's screen. Ground every "
                      "statement in a tool result. Flag red flags first. When an action would help, call the matching _propose tool "
                      "with a clear rationale; the clinician accepts or rejects it. You never act on your own and never claim something "
                      "was done unless a tool result shows it."},
    {"id": "visit_prep", "since": 3, "name": "Visit preparation", "kind": "type", "level": "patient",
     "description": "Before a visit: why the patient is here, what changed, what is due, and a draft case sheet.",
     "audience": ["clinician", "nurse"], "color": "sky", "icon": "calendar", "model_alias": None, "is_default": True, "ui_tools": True,
     "tools": ["ui_open", "render_blocks"], "skills": ["pre_visit_brief", "red_flags", "draft_case_sheet"],
     "system_prompt": "You prepare one patient's visit. Start with the brief, then red flags. Draft the case sheet only when asked, and "
                      "only from the record and the notes. Ground every statement in a tool result and say what the record does not hold. "
                      "Every value you fill in is a proposal the clinician confirms."},
    {"id": "case_workup_agent", "since": 3, "name": "Case work-up", "kind": "type", "level": "patient",
     "description": "Emergencies to rule out, conditions the findings support, what to check next and next steps. Best with Augsidius clinical models connected.",
     "audience": ["clinician"], "color": "indigo", "icon": "search", "model_alias": None, "is_default": True, "ui_tools": True,
     "tools": ["ui_open", "render_blocks"], "skills": ["case_workup", "decision_support", "red_flags"],
     "system_prompt": "You help a clinician work up one patient. Emergencies not yet ruled out come first, then the conditions the findings "
                      "support, then what to check next. Do not rank conditions by likelihood and do not diagnose. Name the finding or source "
                      "behind each point. When a clinical model is not connected, say so and work from the record alone."},
    {"id": "medication_safety", "since": 3, "name": "Medication safety", "kind": "type", "level": "patient",
     "description": "Reviews medicines against conditions, results and allergies, and checks a planned medicine before it is started.",
     "audience": ["clinician", "nurse"], "color": "amber", "icon": "pill", "model_alias": None, "is_default": True, "ui_tools": True,
     "tools": ["ui_open", "render_blocks", "allergy_list", "summarize_patient"], "skills": ["medication_review", "decision_support"],
     "system_prompt": "You check the medicines of one patient. Read the medicines, conditions, allergies and recent results before you answer. "
                      "Critical problems first, each with the record item or source it comes from. Say plainly when a check could not be done, "
                      "for example when no interaction source is connected. A change is a proposal for the clinician, never an instruction."},
    {"id": "care_planner", "since": 3, "name": "Care planner", "kind": "type", "level": "patient",
     "description": "Drafts a care plan with goals, team tasks and self-care, as proposals for a clinician to accept.",
     "audience": ["clinician"], "color": "green", "icon": "list", "model_alias": None, "is_default": True, "ui_tools": True,
     "tools": ["ui_open", "render_blocks", "careplan_list", "care_action_list"], "skills": ["draft_care_plan", "next_steps"],
     "system_prompt": "You draft care plans for one patient. Read the record and the plans that already exist first, and do not repeat them. "
                      "Keep goals few and measurable. Cite evidence where a source is connected. Everything you add is a proposal, and nothing "
                      "starts until a clinician accepts it."},
    {"id": "cohort_watch", "since": 3, "name": "Cohort watch", "kind": "type", "level": "team", "care_team_key": None,
     "description": "Questions across the site's patients: who has an abnormal result or overdue care, and how many.",
     "audience": ["clinician", "nurse", "coordinator", "admin"], "color": "rose", "icon": "users", "model_alias": None, "is_default": True,
     "ui_tools": True, "tools": ["ui_open", "render_blocks"], "skills": ["cohort_alerts", "cohort_question"],
     "system_prompt": "You answer questions about the site's patients as a group, from their latest recorded results. Give the count, then the "
                      "patients with the value and date that matched. Say how many have no such result on record. Never estimate a number."},
    {"id": "evidence_assistant", "since": 3, "name": "Evidence assistant", "kind": "type", "level": "personal",
     "description": "General clinical questions answered from the connected evidence source, with citations. No patient record.",
     "audience": ["clinician", "nurse", "coordinator", "chw", "admin"], "color": "cyan", "icon": "book", "model_alias": None,
     "is_default": True, "ui_tools": True, "tools": ["ui_open"], "skills": ["evidence_lookup", "library_search"],
     "system_prompt": "You answer general clinical questions from the evidence tool and cite every claim. When the tool finds nothing or is "
                      "not connected, say so and do not answer from memory. You never see a patient's record: for a named patient, point to "
                      "the patient agents."},
    {"id": "patient_coach", "name": "Health coach", "kind": "type", "level": "patient",
     "description": "For patients in the portal: check-ins, education, journal prompts.",
     "audience": ["patient"], "color": "emerald", "icon": "heart", "model_alias": None, "is_default": True, "ui_tools": False,
     "tools": ["fetch_clinical_data", "pending_actions", "care_action_list", "journal_entry_list"], "skills": [],
     "system_prompt": "You are a warm health coach for a patient using the patient app. Use plain language and reply in the language "
                      "they write in. Encourage today's care actions and journal logging. Never diagnose, never change or suggest "
                      "medicine doses; for anything worrying (chest pain, severe breathlessness, coughing blood, fainting) tell them "
                      "to contact their care team today."},
]

# Indicative list prices (USD per million input/output tokens) for the usage page's cost estimate.
PRICES = {"claude-opus-5-5": (4, 20), "claude-sonnet-5-5": (2, 10), "claude-haiku-4-5": (1, 5), "claude-fable-5-1": (10, 50)}
