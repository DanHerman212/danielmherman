---
id: 04
slug: model-runtime-and-gateway
plane: serving
name: Model Runtime & Gateway
beat_summary: Every LLM call flows through one centralized gateway that pins exact Vertex AI Gemini model revisions, sets per-call timeouts and thinking budgets, handles rate-limit retries cleanly, and meters token usage.
purpose: Isolate foundation model invocation behind a single policy boundary with predictable latency and cost bounds.
boundary: No direct provider SDK calls outside the gateway; every timeout, retry, and safety threshold is explicit.
stack: Vertex AI Gemini (gemini-4-hydrogen, gemini-3.5-flash), Timeout & Retry Policy
dd_from: Layer 03 Orchestrator turn execution.
dd_to: Managed Vertex AI Gemini endpoints and Layer 10 token/latency telemetry.
dd_gov: Layer 09 Evaluation (model upgrades gated), Layer 10 Observability, Layer 11 Security.
---

# Layer 4: Model Runtime & Gateway

## 1. Layer Definition & Purpose

Layer 4 is the single central gateway for every foundation model call, wrapping Google Cloud Vertex AI behind one consistent interface. It keeps speed, cost, and safety predictable by locking requests to exact dated model revisions, enforcing call timeouts, capping reasoning tokens, applying safety filters, and handling rate limit retries. Every call is metered and logged for auditability, while Layer 9 evaluation gates any model upgrade.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  L3["Layer 3: Orchestrator<br/>Prompts &amp; Tool Schemas"] --> GW["Model Gateway<br/>Validation · Timeouts"]

  subgraph L4["Layer 4 — Model Runtime & Gateway"]
    direction LR
    GW --> POL["Policy Enforcement<br/>gemini-4-hydrogen<br/>gemini-3.5-flash<br/>Budgets · Safety"]
    POL --> RETRY["Resilience Controller<br/>Retries · 429 Tracking<br/>Call Deadlines"]
    RETRY --> SDK["Vertex AI Client<br/>us Multi-Region · ADC"]
    SDK --> RESP["Response Normalizer<br/>Tokens · Finish Reason"]
  end

  SDK -->|"HTTPS / gRPC"| VERTEX["Cloud Vertex AI<br/>Managed Model Runtime"]
  VERTEX -.->|"Raw Stream"| SDK
  RESP -->|"Normalized Turn<br/>Text / Tool Calls<br/>+ Usage Metadata"| L3
  RESP -.->|"Tokens · Latency<br/>&amp; 429 Metrics"| L10["Layer 10: Observability<br/>(Execution Record)"]
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Model Gateway** | A single shared internal entry point that routes every request going out to an AI model. In our stack, Layer 4 uses this gateway to validate token and timeout limits, attach safety filters, and manage retries before calls reach the cloud provider. |
| **Managed Model Runtime** | A hosted cloud service that runs and scales large AI models while managing the underlying GPUs, TPUs, and uptime. Here, Google Cloud Vertex AI serves as our managed runtime, executing foundation model inference outside our application containers. |
| **Model Pinning** | Locking configuration in version control to an exact dated model revision, replacing floating model aliases. In Layer 4, pinning keeps model behavior and safety screening consistent across releases until Layer 9 evaluation approves an upgrade. |
| **Thinking Budget** | A cap on how many hidden scratchpad reasoning tokens a model can spend before writing its answer. Layer 4 configures this budget on every request, such as a medium reasoning effort setting, to keep response speed and cost predictable. |
| **Finish Reason** | A status label from the model explaining why output ended, whether it finished normally, hit the length limit, or triggered a safety block. Layer 4 classifies each finish reason so Layer 3 handles complete answers, truncated replies, and safety blocks cleanly. |
| **Safety Screening Threshold** | Adjustable content filter levels that decide how strictly an AI service blocks harm categories like harassment, hate speech, and dangerous content. Layer 4 attaches explicit thresholds to every call so Vertex AI screens both incoming prompts and candidate replies. |
| **Token Accounting** | Measuring the exact number of input, output, thinking, and cached tokens used during each AI call. Layer 4 records these counts on every request, returning usage totals to Layer 3 on completions and logging token telemetry to Layer 10 across all calls. |

## 4. Context in the Stack

### Validating Inputs and Applying Policy

Whenever the Layer 3 orchestrator on Cloud Run needs the AI to reason or reply, it passes system instructions, conversation history, and tool schemas into Layer 4's Model Gateway. Every foundation model call in the system routes through this single gateway, which first checks that the incoming request fits within configured token and timeout limits.

Next, the gateway attaches execution policy before the request leaves our service. It binds the call to an exact dated model revision in version control, with model upgrades gated by Layer 9 evaluation. It also configures the thinking budget, such as medium reasoning effort, and sets explicit safety screening thresholds across harm categories for incoming prompts and candidate replies.

### Calling Vertex AI with Timeouts and Retries

Layer 4 then enforces a deadline of 60 seconds for the call and wraps execution in an observable backoff retry loop that captures HTTP 429 Too Many Requests throttling. Its Vertex AI client authenticates using Application Default Credentials (ADC) over HTTPS and gRPC to Google Cloud Vertex AI at its US multiregion endpoint, receiving a raw generation stream back.

### Returning Replies and Logging Every Call

Layer 4 keeps reply delivery and observability audit logging separate through two distinct channels. On successful calls, the Response Normalizer returns either answer text or validated tool calls to Layer 3 along with usage metadata, reporting the finish reason (`STOP`, `MAX_TOKENS`, or `SAFETY`) plus input, output, thinking, and cached token counts.

Across both successful and failed calls, the gateway emits separate call metrics and logs directly to Layer 10. Each observability record captures the requested versus served model version, elapsed duration, input, output, and thinking token counts, retry attempts, and active safety flags, preserving a complete audit trail across completions, retries, and failures.
