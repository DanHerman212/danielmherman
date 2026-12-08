---
id: 03
slug: orchestrator
plane: serving
name: Orchestrator
beat_summary: A stateless Starlette and LangGraph execution loop receives the validated request, routes structured slash commands down deterministic fast-paths or runs a bounded ReAct loop for open questions, verifies claims, and builds the UI response.
purpose: Control the end-to-end turn lifecycle between validated input, tool calls, guardrails, and streamed output.
boundary: Stateless across turns with strict step caps and deterministic post-model citation reconciliation.
stack: Starlette, LangGraph, Deterministic Fast-Paths, A2UI Composer
dd_from: Layer 01 Django BFF (/ask & /ask/stream) and Layer 08 session replay.
dd_to: Layer 04 Model Gateway, Layer 05 Tools & Grounding, Layer 08 Memory persistence.
dd_gov: Layer 09 Evaluation (turn quality), Layer 10 Observability (Langfuse spans), Layer 11 Security.
---

# Layer 3: Orchestrator

## 1. Layer Definition & Purpose

The Orchestrator turns each validated clinician request into a verified, structured answer. It runs as a stateless Cloud Run service that bundles prompts, workflow logic, tool schemas, and the pinned Vertex AI foundation model revision into one deployable release. Each turn, it routes slash commands down fixed tool paths or guides open questions through a capped ReAct loop, isolating tool outputs and verifying citations and guardrails before replying.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  BFF["Layer 1: Django BFF<br/>Request &amp; OIDC Token"] --> API["Starlette Ingress<br/>/ask &amp; /ask/stream"]

  subgraph L3["Layer 3 — Orchestrator (services/agent/)"]
    direction LR
    API --> ROUTE{"Routing Seam<br/>Command vs. Free Text"}

    ROUTE -->|"Command Intent<br/>/ehr /meds /labs /risk"| DET["Deterministic Path<br/>Fixed Tool Sequence"]
    ROUTE -->|"Free-Text Intent<br/>Clinical Queries"| REACT["LangGraph ReAct Loop<br/>agent &lt;--&gt; tool<br/>Max 10 Steps · 5 Tools"]

    DET --> POST["Post-Processing Seam<br/>Citations · Guardrails<br/>A2UI Canvas"]
    REACT --> POST
  end

  POST -->|"Terminal Payload"| API
  POST -->|"Emit SSE Events"| BFF

  REACT -.->|"Model Invocation"| L4["Layer 4: Model Gateway<br/>(Gemini Runtime)"]
  REACT -.->|"Tool Execution"| L5["Layer 5: Tools &amp; RAG<br/>(FastMCP Server)"]
  DET -.->|"Tool Execution"| L5
  API -.->|"Replay Prior Turns"| L8["Layer 8: Session State<br/>(Cloud SQL via BFF)"]
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Orchestrator** | An orchestrator is the central coordinator that steers a request through every step from input to output. Here, our stateless Cloud Run service builds prompts, routes turns, calls tools and the pinned Vertex AI foundation model revision, and verifies answers. |
| **Deterministic Fast Path** | A deterministic fast path handles known commands through a fixed sequence of operations, bypassing AI routing. In our system, clinical slash commands like `/ehr` run preset Layer 5 tool calls and go straight to final verification. |
| **ReAct Loop** | A Reason and Act (ReAct) loop lets an AI solve open questions iteratively, alternating between reasoning and calling tools until it gathers enough evidence. Layer 3 uses this LangGraph loop to pair Layer 4 model calls with typed Layer 5 tools. |
| **Superstep Cap** | A superstep cap is a hard ceiling on how many cycles a graph loop can run per request, keeping latency and token spend bounded. In our ReAct loop, Layer 3 limits each turn to 10 graph steps and 5 tool calls. |
| **Policy Seam** | A policy seam is a boundary where predictable application code, rather than an AI model, enforces rules so behavior stays consistent. Layer 3 uses policy seams for slash command routing and final checks that verify citations, apply guardrails, and suggest next questions. |
| **Delimiter Guard** | A delimiter guard isolates external text inside explicit wrapper tags so an AI model treats retrieved content strictly as plain data. Before returning Layer 5 evidence to the model, Layer 3 caps its size, escapes embedded delimiter angle brackets, and wraps it in `<tool_result>` tags. |
| **Structural Replay** | Structural replay rebuilds earlier conversation history into structured messages so a stateless service can continue an ongoing chat. Layer 3 reconstructs prior Cloud SQL turns with original tool calls and wrapped data outputs, keeping system instruction boundaries intact. |

## 4. Context in the Stack

### Receiving Requests and Replaying History

Clinician turns arrive over private Cloud Run networking from Layer 1's Django Backend-for-Frontend. Each request carries an OIDC token, trace headers, the patient admission ID, the clinician's prompt, and earlier turns from Layer 8's Cloud SQL database.

Layer 3 stays stateless across turns and bundles prompts, workflow logic, tool schemas, and the pinned Vertex AI foundation model revision into one release, so any container can serve any turn. Using structural replay, it rebuilds Cloud SQL turns into prior messages with original tool calls and wrapped data outputs, preserving instruction boundaries.

### Routing Turns and Isolating Tool Outputs

A deterministic router inspects intent. Clinical slash commands for records, medications, labs, and risk run fixed Layer 5 MCP tool sequences straight to verification. Open clinical questions enter a LangGraph ReAct loop capped at 10 steps and 5 tool calls per turn.

Across both paths, Layer 3 authenticates its Layer 5 MCP calls with an OIDC token scoped to the tool server. Inside the ReAct loop, it alternates between calling Layer 4's pinned Vertex AI foundation model revision, under bounded timeouts and thinking budgets, and running Layer 5 tools.

Before tool evidence enters model context, Layer 3 caps each output in size, escapes embedded delimiter angle brackets, and wraps it in `<tool_result>` tags as plain data.

### Verifying Answers and Streaming Results

Both paths meet outside the AI loop at a deterministic verification stage. Predictable application code reconciles citations against fetched tool evidence, enforces factual guardrails, generates suggested next questions, and builds the structured A2UI response.

Layer 3 returns the verified output to Layer 1's Backend-for-Frontend. Calls to `POST /ask` receive one complete JSON payload, while `POST /ask/stream` emits live Server-Sent Events progress stages ending with the final verified payload.
