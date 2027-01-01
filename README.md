# Enterprise Clinical Copilot (Frontend & Edge)

[![Offline CI Gate](https://github.com/DanHerman212/danielmherman/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/DanHerman212/danielmherman/actions/workflows/ci.yml)

This repository is the public front door for **Enterprise Clinical Copilot** — an AI clinical chart assistant for exploring 30-day readmission risk, discharge history, labs, medications, and PubMed literature with inline citations and deterministic guardrails. It hosts the clinician web interface, Django backend-for-frontend (BFF), and Google Cloud edge infrastructure at **[danielmherman.com](https://www.danielmherman.com)** (plus the portfolio site and resume).

[![Clinician selecting a patient in Enterprise Clinical Copilot, streaming a cited chart summary, inspecting 30-day readmission risk drivers, and asking a follow-up lab question](docs/assets/demo_preview.gif)](https://www.danielmherman.com)

> **Not for clinical use.** This is a solo engineering project, not a medical device.
> The live demo serves no MIMIC-IV records and runs on synthetic patient records paired with clinical notes sourced from MTSamples.com for demonstration (not redistributed in this repository).

[Play the workflow preview](https://www.danielmherman.com/#projects) on the portfolio site.

## What the Console Does

- **`@` patient pinning:** Search the admission cohort in the composer and lock the session to a single hospital admission (`hadm_id`).
- **Structured slash commands:** Trigger deterministic `/ehr`, `/labs`, `/meds`, and `/pubmed` workflows alongside open-ended clinical Q&A.
- **Streaming answers with inline citations:** Stream guardrail-checked chart summaries, risk-driver cards, and lab trajectories with numbered citations linked to source passages and PubMed records.
- **Trace-linked clinician feedback:** Capture thumbs-up/down turn ratings in the UI and record `user-feedback` scores directly against each turn's Langfuse trace (`demo/langfuse_scores.py`).

**Where the AI system lives:** Keeping this repo separate from the backend isolates public authentication, spending caps, edge rate-limiting, and web assets from LLM orchestration and data pipelines. For the LangGraph/Gemini agent, Model Context Protocol (MCP) tool server, XGBoost readmission model, Langfuse telemetry, and evaluation scorecard, see **[DanHerman212/enterprise_clinical_copilot](https://github.com/DanHerman212/enterprise_clinical_copilot)**.

## How It Fits Together

![System architecture diagram showing requests flowing from Cloud Armor and the Django BFF through the LangGraph, Gemini, and guardrails Agent Orchestrator and MCP Tool Server to BigQuery, Vertex AI, and PubMed, with offline Dataform ELT and MLOps pipelines feeding BigQuery and Vertex AI](docs/assets/system_topology.png)

This repo owns the `danielmherman` group in the diagram (**Edge / WAF** + **Django BFF**): terminating TLS, throttling abusive traffic, authenticating users, enforcing credit quotas, persisting admission-pinned conversations in Cloud SQL, and relaying Server-Sent Events (SSE) streams over IAM/OIDC to `enterprise_clinical_copilot`.

## Where to Look First

| File | What It Demonstrates |
| :--- | :--- |
| [`demo/ask/relay.py`](demo/ask/relay.py) | OIDC-authenticated SSE relay from Django BFF to `services/agent`, with credit-refund handling |
| [`demo/langfuse_scores.py`](demo/langfuse_scores.py) | Attaches clinician turn ratings (`user-feedback`) to each turn's Langfuse trace without failing the reader |
| [`static/js/copilot_answer.js`](static/js/copilot_answer.js) | Streaming draft renderer, settled answer handoff, and lazy A2UI surface mount |
| [`demo/models.py`](demo/models.py) | Atomic credit ledger, admission-pinned conversation state, and retention schema |
| [`demo/oauth.py`](demo/oauth.py) | Google/GitHub OAuth 2.0 + S256 PKCE onboarding and account-cap enforcement |
| [`infra/edge/edge.tf`](infra/edge/edge.tf) | Global External ALB, Cloud Armor path-scoped throttles, and Cloud CDN routing |
| [`demo/tests/test_layer_separation.py`](demo/tests/test_layer_separation.py) | Offline AST gate enforcing strict Layer 1 BFF isolation |

```text
danielmherman/   Django settings, ASGI entrypoint, URL routing, and CSP middleware
demo/            Clinical copilot BFF: OAuth, credits, SSE relay, Langfuse scores, and tests
content/         Portfolio CMS, architecture hub, resume, legal pages, and site funnel analytics
static/          Frontend JS islands (copilot_*.js), Lit / A2UI components, and CSS
infra/edge/      Terraform edge stack (ALB, Cloud Armor, Cloud CDN, Certificate Manager)
```

Full directory map, A2UI definition, and CMS/JS/edge guides live in [Architecture Overview](docs/architecture/README.md).

## Local Verification (Zero Cloud Credentials)

Requires Python 3.12 and Node 22+ (`engines` in [`package.json`](package.json)). `make setup` installs [`requirements-ci.lock`](requirements-ci.lock) — pinned to the exact runtime versions in production [`requirements.lock`](requirements.lock) plus `ruff` and `bandit` — into `.venv` and runs `npm ci`. `.github/workflows/ci.yml` also checks out `enterprise_clinical_copilot` alongside this repo to enforce cross-repo wire-contract and cohort-parity tests (in a standalone clone, those sibling-repo tests skip cleanly unless both repos sit in the same parent directory):

```bash
python3.12 -m venv .venv
make setup
make check
```

**Run the console locally (fixture mode):** Run `ENVIRONMENT=development .venv/bin/python manage.py migrate && ENVIRONMENT=development .venv/bin/python manage.py seed_demo_patients && ENVIRONMENT=development .venv/bin/python manage.py createsuperuser` once to initialize SQLite, seed the synthetic cohort, and create a local Django user, then start `sh scripts/dev.sh`. It builds the Vite bundle and serves `http://127.0.0.1:8000` in fixture mode (`DEMO_FIXTURE_MODE=true` — serves canned responses with no live LLM, agent, ADC, or network; refused in production settings). Sign in at `/accounts/staff-login/` and open `/demo/a2ui/`.

## Security & Engineering Decisions

*Threat model: a public web demo that spends real LLM compute per request and must enforce strict per-admission isolation.*

- **Social sign-in (`demo/oauth.py`):** Public self-service uses Google and GitHub OAuth 2.0 with S256 PKCE instead of open password signups, reducing password attack surface while keeping onboarding fast. Staff password login is isolated at `/accounts/staff-login/` behind `django-axes`.
- **Bounded worst-case spend (`demo/models.py`):** Self-service caps at `100` accounts (`DEMO_MAX_ACCOUNTS = 100`) and `20` lifetime credits each (`2,000` conversations max, stored in the legacy `daily_limit` column to avoid migration risk), deducted via atomic row-level `UPDATE`. Each credit opens one admission-pinned conversation (up to `20` turns via `DEMO_CONVERSATION_TURN_CEILING`, plus up to `5` upstream-failure refunds/account) — roughly `$46` typical agent LLM cost at the `$0.023` 3-turn eval average; hard ceiling is `2,000 × 20 × $0.0077 ≈ $308` at the measured average cost per turn (up to `~$385` with max refunds; agent LLM cost only, excluding hosting).
- **Data minimization (`demo/management/commands/purge_expired_conversations.py`):** Scheduled retention sweeps delete stored conversations after `7` days (`DEMO_CONVERSATION_TTL_HOURS = 168`) rather than retaining session history indefinitely.
- **Path-scoped edge throttles (`infra/edge/edge.tf`):** Cloud Armor applies `throttle` rules (not `rate_based_ban`) on `/accounts/login`, `/accounts/staff-login`, `/accounts/oauth`, and `/demo/a2ui/ask` so shared hospital or corporate NAT IPs are throttled rather than banned, alongside Cloud CDN caching for GCS video assets.
- **OIDC-authenticated SSE relay (`demo/ask/relay.py`):** The Django BFF mints Cloud Run ID tokens to relay streaming responses from `enterprise_clinical_copilot`, keeping backend agent endpoints private (`--no-allow-unauthenticated`) and refunding credits cleanly on upstream failures.
- **AST-enforced layer isolation (`demo/tests/test_layer_separation.py`):** Offline AST import tests guarantee frontend code never imports agent, MCP, or ML packages; fixture mode (`DEMO_FIXTURE_MODE`) is refused in production settings (`danielmherman/settings.py`).
- **Content security (`danielmherman/settings.py`):** Strict `django-csp` headers enforce per-request script nonces and SRI-pinned CDN scripts, paired with server-side `nh3` rich-text sanitization against stored XSS.
- **Zero-downtime deployment (`cloudbuild.yaml`):** Cloud Build runs JS and Django test gates, pushes the container, deploys a `--no-traffic` Cloud Run revision, executes migrations, `check --deploy`, and cohort seeding, then promotes traffic only if every step passes.

## Known Limits

- **Per-account quotas:** Credits are tracked per account rather than per person, so one user with multiple Google or GitHub accounts can claim additional credits until the `100`-account global cap is reached.
- **No formal penetration test:** Edge rules, CSP headers, and OAuth flows are covered by automated tests, Bandit, and SonarQube, but the site has not undergone a third-party penetration test.

## Documentation

| Document | Focus |
| :--- | :--- |
| [Copilot Front Door](docs/copilot/README.md) | Clinician console UX, patient pinning, slash commands, credits, and evidence citations |
| [Architecture Overview](docs/architecture/README.md) | Full repository map, A2UI definition, Django app boundaries, Cloud Run runtime, and CMS/JS/edge guides |
| [GCP Deployment Guide](docs/GCP_DEPLOYMENT_GUIDE.md) | Cloud Run, Cloud Build, Cloud SQL, Secret Manager, and custom domain setup |
