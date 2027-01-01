# Enterprise Clinical Copilot — the front door

Presentation layer for **Enterprise Clinical Copilot** — an AI clinical chart assistant for exploring 30-day readmission risk, discharge history, labs, medications, and PubMed literature with inline citations and deterministic guardrails.

![The copilot's front door](../assets/front-door.png)

## Capabilities

| Capability | What it does |
|---|---|
| Entry | A public front door that introduces the copilot and carries the clinician into the console. |
| Authentication | Uses Django middleware authentication in addition to `django-allauth` for social OAuth integration |
| Content security | Uses Django security middleware to inspect encrypted traffic and insert security headers/cookies into requests |
| Failed-login lockout | Uses Django axes middleware for failed security lockout policy |
| Session management | Stores session state as conversations used in memory retention policy integrated with agent orchestrator |
| Conversation | Uses Django middleware state management with memory retention policy to store and retrieve conversations with agents |
| Patient selection | `@` in the composer searches the admission cohort and pins one patient to the turn. |
| Slash Commands | `/ehr`, `/labs`, `/meds`, and `/pubmed` in the composer as shortcuts (single source of truth: backend [`routing.py`](https://github.com/DanHerman212/enterprise_clinical_copilot/blob/main/services/agent/routing/routing.py)) |
| Composer | Primary input for conversation integration with AI agents |
| Streaming | Receives real time streaming responses from agents with deterministic guardrails in parallel shaping responses |
| Canvas | Renders composable UI components direct from agent payloads using A2UI/Lit framework |
| Credits | Users receive fixed number of request credits to keep AI platform use within budget constraints |



