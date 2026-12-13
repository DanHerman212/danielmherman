---
id: 10
slug: observability
plane: governance
name: Observability
beat_summary: Links every live answer back to its exact commit, model pin, ML bundle, tool sequence, and time-to-first-token: splitting zero-PII Cloud Logging archives from self-hosted Langfuse + ClickHouse traces via non-blocking callbacks.
purpose: Reconstruct production behavior, latency bottlenecks, and failures without reproducing live incidents.
boundary: Observability sinks are strictly non-blocking so a telemetry outage can never fail a clinical request.
stack: Self-Hosted Langfuse v4 + ClickHouse, Cloud Logging Archive, TTFT Stage Metrics
dd_from: Boundary timestamps and spans across Layers 01 through 08.
dd_to: Operational dashboards, latency regression audits, and Layer 09 trace datasets.
dd_gov: Cross-cuts all runtime services under Layer 11 PII-minimization rules.
---

# Layer 10: Observability

## 1. Layer Definition & Purpose

Layer 10 captures what happens on live clinical requests so engineers can reconstruct production behavior and bottlenecks after the fact. It splits monitoring into two linked streams: permanent logs free of patient text in Cloud Logging, and private detailed traces in Langfuse and ClickHouse inside our cloud project. Each response links to its exact code revision, models, tools, and timing breakdown, while background tracing keeps live requests fast.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  subgraph SERVE["Online Serving Path (Layers 1–5)"]
    direction LR
    L2["Layer 2: Edge<br/>Stamps Trace Context"] --> L1["Layer 1: Django BFF<br/>Forwards Context"]
    L1 --> L3["Layer 3: Orchestrator<br/>Record &amp; Spans"]
    L3 --> L4["Layer 4: Gateway<br/>Tokens &amp; Finish"]
    L3 --> L5["Layer 5: MCP Tools<br/>Latency &amp; Codes"]
  end

  subgraph L10["Layer 10 — Observability Plane"]
    direction LR
    L1 -->|"Request Summary"| ARCH["Cloud Logging<br/>1 JSON Record / Turn<br/>Zero PII"]
    L3 -->|"Structured JSON"| ARCH
    ARCH --> MET["Cloud Monitoring<br/>Metrics · 429 Alerts"]
    L3 -.->|"Async Callback<br/>(Non-Blocking)"| LF["Langfuse v4 + CH<br/>In-Tenancy Traces<br/>(Working Surface)"]
  end

  L9["Layer 9: Evaluation<br/>Scores &amp; Verdicts"] -.->|"Attach Scores<br/>by Trace ID"| LF
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Execution Record (The Archive)** | A permanent audit log for any turn outcome. Whether a turn succeeds or fails, Cloud Logging receives one JSON record with trace IDs, code and model versions, timings, tokens, tools, finish and safety metadata, error codes, guardrail flags, and structural metrics, free of clinical text. |
| **Working Surface** | An interactive trace viewer where engineers inspect detailed execution steps when debugging. In our system, a private Langfuse v4 and ClickHouse setup hosted inside our own cloud project holds every prompt, tool call, retrieved clinical passage, and answer for troubleshooting. |
| **Distributed Trace Context** | Tracking IDs connecting logs, spans, and scores to one request. Our system combines the request trace ID stamped at the edge and forwarded across our BFF and orchestrator with the Langfuse trace ID emitted per trace, linking Cloud Logging, Langfuse spans, and Layer 9 evaluation verdicts. |
| **End-to-End Lineage** | Complete version history tying any output back to the exact software and models behind it. Every turn in our system records the deployed code revision, the requested and served language models, our custom machine learning model version, and the tools called. |
| **Best-Effort Telemetry Sink** | A monitoring destination fed in the background so live traffic stays fast even when tracing is offline. Our orchestrator sends Langfuse traces via asynchronous callbacks that degrade quietly when unconfigured or unreachable, keeping clinical responses online. |
| **Application-Boundary Monitoring** | Measuring overall health, total response time, and traffic limits at the API boundary before inspecting internal steps. Our system tracks quota usage and Cloud Monitoring alerts for HTTP 429 rate limits and errors first, then drills into backend traces. |
| **Privacy-Safe Shape Logging** | A logging practice that records the overall shape of an exchange to protect sensitive text. Under Layer 11, Cloud Logging captures structural dimensions such as character lengths, token counts, note section names, and guardrail flag IDs rather than raw questions, answers, or clinical notes. |

## 4. Context in the Stack

### Tagging Requests at the Front Door

A clinical request arrives at Layer 2, where Google Cloud stamps the `X-Cloud-Trace-Context` header. The Layer 1 Django Backend-for-Frontend reads that request trace ID, passes it to the Layer 3 orchestrator, and logs a request summary to Cloud Logging when the call finishes.

Monitoring response times, quota usage, and HTTP status codes at this boundary shows service health before inspecting internal steps.

### Capturing Live Steps in Private Traces

Inside Layer 3, the orchestrator captures step timings and overall latency alongside downstream signals. Layer 5 reports tool names, durations, and error codes, while the Layer 4 Model Gateway reports requested and served models, finish reasons, safety filters, and input, output, thinking, and cached tokens.

Meanwhile, asynchronous callbacks stream prompts, tool calls, and retrieved passages to private Langfuse v4 and ClickHouse instances inside our project. Confined to our tenancy under Layer 11 rules, this store saves each question and answer so engineers can trace why an answer emerged from passages, while callbacks degrade quietly during outages.

### Writing Permanent Logs and Linking Evaluations

When a turn ends via normal completion, guardrail rewrite, timeout, or upstream error, the orchestrator prints one permanent JSON record to standard output for Cloud Logging.

Under Layer 11 rules, this archive stays free of clinical prose and records trace IDs linking to Langfuse, the code revision, language and custom model versions, timings, token counts, tool calls, finish and safety metadata, error codes, guardrail flags, and structural dimensions like character lengths and section names.

Cloud Monitoring watches these logs independently for HTTP `429` rate limit and error alerts, keeping the audit trail intact across Langfuse upgrades or teardowns. Finally, the response returns the Langfuse trace ID so Layer 9 can attach offline and online evaluation verdicts.
