---
id: 12
slug: delivery-ci-cd
plane: governance
name: Delivery (CI/CD)
beat_summary: Builds, migrates, and promotes immutable container images via version-controlled Cloud Build pipelines under a dedicated deployer identity: completing migrations before shifting live traffic.
purpose: Ensure code, prompts, schemas, and containers ship identically and can roll back cleanly in seconds.
boundary: Zero manual console edits; every production Cloud Run revision traces directly to a tested Git commit.
stack: Cloud Build (cloudbuild.yaml), Artifact Registry, Cloud Run Revisions, Terraform
dd_from: Git commits across application code, prompts, schemas, and Terraform IaC.
dd_to: Versioned Cloud Run services across Layers 01, 03, and 05 plus Layer 02 Edge infrastructure.
dd_gov: Gated by automated unit/integration tests and Layer 09 Evaluation suites.
---

# Layer 12: Delivery (CI/CD)

## 1. Layer Definition & Purpose

The Delivery layer catches faulty code, prompt, database, and infrastructure changes before they reach clinicians, ensuring every live deployment traces directly to Git. Through automated Cloud Build pipelines stored in code, it tests each commit, builds permanent container images once, runs database updates ahead of live requests, and checks a silent staging copy before switching users over. If trouble appears, traffic shifts straight back to a proven version in seconds.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  GIT["Git Push to main<br/>Prompt · Chain · Code"] -->|"GitHub Webhook"| TRIG["Cloud Build Trigger<br/>SA: cicd-deployer"]

  subgraph L12["Layer 12 — Delivery Plane (CI/CD Pipelines)"]
    direction LR
    TRIG --> TEST["Automated Tests<br/>Unit · Integration<br/>Eval Preflight"]
    TEST --> BUILD["Artifact Registry<br/>Immutable Digest"]

    BUILD -->|"Site Pipeline"| STAGE["Staged Revision<br/>--no-traffic"]
    STAGE --> MIG["Cloud Run Jobs<br/>check · migrate<br/>seed_cohort"]
    MIG -->|"Pass"| PROM["Promote 100%<br/>Atomic Cutover"]
    MIG -.->|"Fail (Abort)"| ROLL["Zero-Downtime<br/>Rollback"]

    BUILD -->|"Agent &amp; MCP"| SVC["Private Services<br/>CODE_REVISION<br/>MCP_URL"]
  end

  PROM --> L1["Layer 1: Django BFF<br/>(Live Revision)"]
  SVC --> L3["Layer 3: Orchestrator<br/>(Live Revision)"]
  SVC --> L5["Layer 5: MCP Server<br/>(Live Revision)"]
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Pipeline as Control** | This pattern treats the automated release pipeline as an active safety gate that stops faulty releases before users experience them. In our platform, Cloud Build halts deployment automatically whenever automated tests, database migrations, or Layer 9 preflight checks fail. |
| **Build Once, Promote by Digest** | Compiling an image once and tracking it by cryptographic fingerprint guarantees deployed bytes match tested bytes. Cloud Build compiles each service image once per commit, pushes its permanent `@sha256` digest to Artifact Registry, and promotes that exact digest across staging and live traffic. |
| **Staged No-Traffic Deployment** | This approach launches a candidate version with zero live traffic while the active version keeps serving users. Cloud Build stages our Layer 1 web backend with `--no-traffic` so readiness checks, database tasks, and staging smoke checks finish safely before cutover. |
| **Pre-Promotion Schema Migration** | This ordering updates database tables and verifies production settings ahead of live requests so schemas always match incoming code. Cloud Build runs blocking Cloud Run Jobs for Django deployment checks, PostgreSQL migrations, and patient cohort seeding into the database before shifting traffic. |
| **Configuration as Code** | This practice stores every build step, scaling limit, secret link, and runtime flag in Git so services rebuild consistently from source. Cloud Build loads all instance bounds, secret bindings, and commit stamps straight from versioned `cloudbuild.yaml` manifests. |
| **Least-Privilege Deployer Identity** | This security boundary gives automated deployments a dedicated service account scoped strictly to pushing images, deploying services, and writing logs. Our Cloud Build triggers run explicitly under the `cicd-deployer` account, with its permissions and image controls enforced by Layer 11. |
| **Atomic Revision Rollback** | This safeguard shifts all live traffic straight back to a proven deployment in one step, reusing stored artifacts for instant recovery. If staging checks fail, the current live revision stays at full traffic, and later issues route directly back to an earlier Cloud Run revision ID. |

## 4. Context in the Stack

### Build Triggers and Early Verification

Pushing code, prompts, schemas, or infrastructure to the main branch triggers Cloud Build under a dedicated deployer account. Layer 11 enforces that account's permissions and supply chain controls while `cloudbuild.yaml` drives independent pipelines for Layers 1, 3, and 5.

Before compilation, commits pass automated unit, integration, and contract tests alongside Layer 9 preflight evaluations, while Layer 9 capacity and load baselines set prerequisites for scaling traffic. Cloud Build then compiles each image once and pushes a permanent SHA-256 digest to Artifact Registry.

### Private Deploys and Staged Web Cutover

Independent pipelines deploy private services directly to Cloud Run: Layer 5 deploys the tool server, and Layer 3 deploys the orchestrator while resolving `MCP_URL` from Layer 5 and stamping the commit hash into `CODE_REVISION` alongside Cloud Run revision IDs.

Only the Layer 1 web backend stages with `--no-traffic` while the active revision keeps serving users. Cloud Build runs blocking Cloud Run Jobs for Django deployment checks, PostgreSQL migrations, and seeding the authorized patient cohort from a Layer 7 artifact into the application database, followed by staging smoke checks.

Once all jobs and smoke checks pass, Cloud Run shifts full traffic atomically to the new Layer 1 revision. Any failure halts promotion so the active revision keeps serving everyone, and operators roll back later issues directly to an earlier Cloud Run revision ID.

### Live Tracing and Shared Release Gates

In production, Layer 10 reads those commit and revision stamps in logs, traces, and execution records to tie latency or error shifts to exact deployments. Offline pipelines follow the same gating discipline: Layer 6 tests mounted model endpoints at zero traffic with a synthetic probe, and Layer 7 gates staging indexes on retrieval recall.
