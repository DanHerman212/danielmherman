---
id: 11
slug: security-and-identity
plane: governance
name: Security & Identity
beat_summary: Treats every external input: user prompts, database rows, and retrieved clinical notes: as untrusted, isolating every microservice with per-service IAM identities, OIDC tokens, and escaped data boundaries.
purpose: Ensure compromised inputs or services cannot escalate privileges or cross patient admission boundaries.
boundary: No shared wildcard credentials; zero raw patient prose enters durable operational logs.
stack: Cloud IAM, Service OIDC Tokens, Secret Manager, Delimiter Guards
dd_from: Enforces trust boundaries at Layer 01, Layer 02, Layer 03, Layer 05, and Layer 10.
dd_to: Verified identities and scrubbed payloads across the entire serving stack.
dd_gov: Cross-cuts Layers 01–10 and relies on Layer 12 digest pinning.
---

# Layer 11: Security & Identity

## 1. Layer Definition & Purpose

Layer 11 exists to keep bad inputs or compromised components contained by treating every user prompt, database row, and clinical note as untrusted. It assigns each microservice a dedicated Google Cloud identity with minimal permissions and authenticates internal calls with temporary signed tokens. Across serving and delivery, it also isolates patient stays, shields prompts from injected instructions, minimizes stored data, and deploys verified SHA-256 digests.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  U["Untrusted Caller"] -->|"HTTPS + WAF<br/>(Layer 2)"| BFF["Layer 1: Django BFF<br/>SA: website-sa<br/>Sole Public Surface"]

  subgraph L11["Layer 11 — Security & Identity Plane"]
    direction LR
    BFF -->|"OIDC Token<br/>aud = agent URL"| AG["Layer 3: Agent<br/>SA: agent-sa<br/>IAM-Private"]
    AG -->|"OIDC Token<br/>aud = mcp URL"| MCP["Layer 5: MCP Server<br/>SA: mcp-server-sa<br/>IAM-Private"]
    MCP -->|"Workload Identity<br/>+ hadm_id Filter"| DATA["Layers 6 &amp; 7: Vertex/BQ<br/>Read-Only Data Scope"]
    AG -->|"Pinned Model<br/>&amp; Thresholds"| MOD["Layer 4: Model Gateway<br/>Vertex Safety Filters"]
  end

  NOTE["Untrusted Notes"] -->|"Retrieved Data"| MCP
  MCP -.->|"Size-Capped<br/>&lt;tool_result&gt; Frame"| AG
  CICD["Layer 12: Cloud Build<br/>SA: cicd-deployer"] -.->|"Digest Image"| AG
  SEC[("Secret Manager<br/>Process-Start Read")] -.-> BFF
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Trust Boundary** | A trust boundary is a handoff point between components with different permission levels where crossings require authentication, schema checks, and input cleaning. Our stack enforces this check at every hop across the edge, web backend, agent, tool server, and data stores. |
| **Least-Privilege Workload Identity** | This practice binds each service to its own runtime identity holding only the permissions required for its job, authenticated solely through cloud workload identity. Our web backend, agent, tool server, and deployment pipeline each run under a dedicated Google Cloud IAM service account. |
| **Service-to-Service OIDC Token** | This is a temporary, signed OpenID Connect token locked to one target URL so one service can prove its identity to another. In our stack, Cloud Run callers mint these tokens from the metadata server, and IAM verifies them before waking the target container. |
| **Indirect Prompt Injection Defense** | This defense shields an AI model from instructions hidden inside retrieved documents so external text remains plain data. Our agent trims clinical passages, wraps them in `<tool_result>` tags with escaped angle brackets, and runs deterministic guardrails afterward to strip unverified clinical details. |
| **Data Minimization & Zero-PII Logging** | Data minimization keeps minimal clinical data per turn and excludes raw prose from operational logs. Our system stores citation IDs in session history for seven days, writes execution logs and telemetry to Cloud Logging while omitting prompts and answers, and limits public demos to de-identified corpora. |
| **Prompt-as-Code** | This practice manages AI instructions and safety settings inside version control under automated tests just like application code. Our stack tracks system prompts, routing rules, pinned model versions, and Vertex AI safety thresholds in git so filtering remains consistent across deployments. |
| **Supply-Chain Digest Pinning** | This practice deploys containers and model packages using exact, unchangeable cryptographic hashes so production runs only verified artifacts. Our pipeline builds software under a dedicated Cloud Build deployer account and pins every container image and model serving bundle to its immutable SHA-256 digest. |

## 4. Context in the Stack

### Build Integrity, Startup, and Edge Entry

Security starts before traffic arrives. Layer 12 builds under a dedicated deployer identity and deploys containers and model bundles by immutable SHA-256 digest. At startup, Layer 1's Backend-for-Frontend loads secrets like its signing key once from Google Cloud Secret Manager into memory.

Untrusted traffic passes through Layer 2's load balancer and Cloud Armor firewall to Layer 1, the sole public service. Every microservice uses its own IAM account.

Layer 1 calls Layer 3 and Layer 3 calls Layer 5 using temporary OIDC tokens scoped to each target URL. Cloud Run IAM verifies each token at the platform layer, while the receiving application code checks for an authorization header.

### Patient Isolation and Prompt Defense

Layer 5 connects to Layers 6 and 7 via workload identity with read access only. It filters searches by hospital admission ID and verifies note ownership in BigQuery, aborting mismatches with an isolation error logged solely on the server.

Because retrieved notes share the prompt with system instructions, Layer 3 caps passage lengths and escapes angle brackets inside `<tool_result>` tags. Layer 4 pins model versions and Vertex AI safety thresholds in version control, while Layer 3's deterministic guardrails strip unverified clinical numbers, medications, or ages.

### Data Minimization and Continuous Testing

Layer 8 stores citation IDs with chat history in Cloud SQL and deletes conversations after seven days. Layer 10 writes execution logs plus token, latency, and error telemetry to Cloud Logging Archive omitting prompts and answers, and links traces to code, model, and tool lineage in internally hosted Langfuse and ClickHouse. Public demos use de-identified corpora.

Outside live traffic, Layer 9 tests these defenses with twenty adversarial probes mapped to OWASP LLM risks, covering instruction overrides, access across patients, fabrication pressure, and citation integrity.
