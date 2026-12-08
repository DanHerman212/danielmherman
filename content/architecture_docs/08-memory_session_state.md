---
id: 08
slug: memory-and-session-state
plane: serving
name: Memory & Session State
beat_summary: Because the orchestrator holds zero in-memory state, multi-turn history lives in Cloud SQL PostgreSQL: with each session locked to one patient admission and prior tool outputs replayed structurally by passage ID.
purpose: Preserve multi-turn continuity cleanly across stateless container restarts and horizontal scaling.
boundary: Sessions never duplicate raw clinical note text into transactional storage; citations resolve cleanly on replay.
stack: Cloud SQL PostgreSQL, Structural Replay Engine, Cloud Run Retention Jobs
dd_from: Layer 01 Django BFF session management and Layer 03 Orchestrator replay/save hooks.
dd_to: Hydrated conversation turns supplied to Layer 03 at the start of each follow-up.
dd_gov: Layer 11 Security (data minimization), Layer 12 Delivery (schema migrations before traffic).
---

# Layer 8: Memory & Session State

## 1. Layer Definition & Purpose

Because our AI orchestrator stays stateless across requests, Layer 8 stores conversation history in Cloud SQL PostgreSQL so any server can handle any turn. It locks every thread to a single hospital stay, records compact passage references and snapshot risk scores in place of raw clinical notes, and rebuilds recent messages for replay. A nightly batch job removes expired threads after seven days.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  B["Layer 1: Browser UI<br/>(conversation_id)"] -->|"Follow-Up Intent<br/>+ conversation_id"| BFF["Layer 1: Django BFF<br/>Owner &amp; Isolation"]

  subgraph L8["Layer 8 — Memory & Session State"]
    direction LR
    BFF <-->|"Read / Write Turns<br/>20-Turn Ceiling"| STORE[("Cloud SQL (Postgres)<br/>Conversation Store<br/>7-Day Retention")]
    SWEEP["Scheduled Sweep<br/>Daily 03:00 ET<br/>Batch Purge"] -->|"Cascade Delete"| STORE
    BFF -->|"Anchor Window<br/>Turn 1 + Recent 5"| REPLAY["Replay Builder<br/>Dialogue + Tool Calls"]
  end

  REPLAY -->|"Stateless Envelope<br/>Question + Turns"| L3["Layer 3: Orchestrator<br/>Rebuilds &lt;tool_result&gt;<br/>Frames"]
  L7["Layer 7: Data &amp; Index<br/>Deterministic Corpus"] -.->|"Re-Derive Passages<br/>by Citation ID"| L3
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Externalized Session State** | Keeping conversation history in an external database instead of server memory lets any compute instance handle any request without sticky routing. Our system stores threads in Cloud SQL PostgreSQL so the Layer 3 orchestrator and Layer 5 tool server stay completely stateless. |
| **Subject Pinning** | Subject pinning permanently locks a conversation to one specific record at creation and verifies that binding on every later turn. Our Django backend attaches each thread to a single hospital admission when opened so patient contexts stay strictly isolated. |
| **Structural Replay** | Structural replay rebuilds conversation history as structured chat messages rather than pasting a flat text log into the prompt. Layer 3 reconstructs each prior question, tool request, delimited tool output, and answer as native message objects to keep evidence separate from instructions. |
| **Retrieval Re-Resolution** | Storing lightweight pointers to source documents lets a system fetch the exact text again whenever history reloads. Cloud SQL saves only passage identifiers and tool inputs, so Layer 3 deterministically pulls the cited clinical notes from Layer 7 via Layer 5 during replay. |
| **Non-Rederivable Payload Persistence** | When a calculation depends on changing state, saving its original output keeps historical answers consistent over time. Because Layer 6 model endpoints evolve, each turn stores calibrated readmission probabilities and TreeSHAP explanations directly so past risk scores stay identical on replay. |
| **Anchor Replay Window** | An anchor window trims long chats by keeping the opening turn plus the newest exchanges. To preserve the clinical baseline safely, our backend sends Turn 1 and up to five recent turns, capped at six turns total and five tool calls per turn. |
| **Scheduled Retention Sweep** | A scheduled sweep removes expired data proactively on a timer rather than waiting for user traffic. Nightly at 3:00 AM ET, a Cloud Run job triggered by Cloud Scheduler deletes Cloud SQL conversations and their turns in small batches seven days after creation. |

## 4. Context in the Stack

### Opening and Continuing a Thread

When a clinician starts a chat for a hospital stay, the Layer 1 Django backend creates an isolated thread in Cloud SQL PostgreSQL pinned to that admission and claims one quota credit covering up to 20 turns. The browser stores only the conversation ID and screen view.

On later questions, the Django backend rejects client history and verifies ownership, limits of 7 days and 20 turns, and the admission lock. It loads Cloud SQL turns through the Anchor Replay Window (Turn 1 plus up to five recent turns, five tool calls per turn) for stateless Layer 3.

### Rebuilding Messages and Evidence

Inside Layer 3's Starlette and LangGraph runtime, Structural Replay rebuilds turns as native message sequences: questions, tool calls, tool outputs, and replies. Cited notes are fetched deterministically by passage ID from Layer 7's unchanging note archive through Layer 5's tool server, leaving raw clinical prose outside Cloud SQL.

Layer 6 predictions, including calibrated readmission probabilities and TreeSHAP attributions, come straight from the turn record so past risk scores stay identical. Replayed tool outputs pass through the same `<tool_result>` wrapper and angle bracket escaping as live tools, keeping evidence separate from instructions.

### Saving Turns and Scheduled Cleanup

After Layer 3 replies, the Django backend writes the turn to Cloud SQL with passage IDs, tool inputs, saved predictions, card layout metadata, and audit stamps (model, code version, trace ID, and guardrail flags) linking to Layer 10 observability in Langfuse and Cloud Logging.

Retention follows three schedules: local retrieval caches rebuild on demand, Cloud SQL threads last 7 days (168 hours) from creation, and evaluation archives last 90 days. Nightly at 3:00 AM ET, Cloud Scheduler runs a Cloud Run job that deletes expired threads and turns in small batches.
