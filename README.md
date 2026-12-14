# danielmherman

Frontend web application, Django 6 Backend-for-Frontend (BFF), interactive A2UI/Lit clinician console, and GCP edge infrastructure powering [`danielmherman.com`](https://danielmherman.com).

This repository serves as **Layer 1 (Client & BFF)** and **Layer 2 (Edge & Front Door)** paired with the backend agent orchestrator, FastMCP tool server, and Vertex AI MLOps platform in [`enterprise_clinical_copilot`](https://github.com/DanHerman212/enterprise_clinical_copilot).

---

## System Topology

```text
Browser
  |
  v
Global External ALB (Edge: Cloud Armor path-scoped throttles + Cloud CDN Option B)
  |-- /videos/*  --> Cloud CDN (CACHE_ALL_STATIC)    --> GCS Media Bucket (HTTP 206 byte-range)
  '-- /*         --> Cloud CDN (USE_ORIGIN_HEADERS)  --> Cloud Run: Django 6 BFF (ASGI / uvicorn)
                                                           |-- content/ (Portfolio CMS, Resume, Legal)
                                                           '-- demo/    (A2UI Console, Auth, Quota)
                                                                 |
                                                                 | Server-to-server OIDC SSE stream
                                                                 v
                                                       Cloud Run: Agent Orchestrator (enterprise_clinical_copilot)
```

---

## Key Engineering & Security Boundaries

- **Authentication & Abuse Controls:** Public self-service onboarding uses Google and GitHub OAuth 2.0 + S256 PKCE ([`demo/oauth.py`](demo/oauth.py)); staff/issued password login is isolated at `/accounts/staff-login/` behind `django-axes`.
- **Spend & Session Containment:** Self-service accounts are capped globally (`DEMO_MAX_ACCOUNTS = 100`) and gated by atomic row-level `UPDATE` credit consumption (`20` lifetime conversation credits per account), admission-pinned conversations, and a scheduled 7-day retention purge (`purge_expired_conversations`).
- **Edge Protection & Caching:** Terraform in [`infra/edge/edge.tf`](infra/edge/edge.tf) configures Cloud Armor path-scoped `throttle` rules (`/accounts/login`, `/accounts/oauth`, `/demo/a2ui/ask`) without blanket IP bans, paired with Cloud CDN `CACHE_ALL_STATIC` for GCS video assets and `USE_ORIGIN_HEADERS` for WhiteNoise `/static/*` bundles.
- **Pure BFF Isolation:** Layer 1 code never imports backend agent orchestration, MCP, or ML/warehouse packages outside the local dev fixture flag (`DEMO_FIXTURE_MODE`), enforced offline by AST boundary tests in [`demo/tests/test_layer_separation.py`](demo/tests/test_layer_separation.py) and [`demo/tests/test_frontend_boundaries.py`](demo/tests/test_frontend_boundaries.py).
- **Content Security Policy:** Strict `django-csp` policy with per-request script nonces, SRI-pinned CDN dependencies, and sanitized rich-text rendering (`nh3`).

---

## Architecture & Documentation

| Document | Focus |
| :--- | :--- |
| [Copilot Front Door](docs/copilot/README.md) | Clinician console UX, patient pinning, slash commands, credits, and evidence citations |
| [Architecture Overview](docs/architecture/README.md) | Django app boundaries and Cloud Run / Cloud SQL / GCS runtime layout |
| [Content Management System](docs/cms/README.md) | Personal portfolio, articles, resume lens switcher, and contact inbox |
| [Frontend JS Architecture Guide](docs/code_comprehension/frontend_javascript_architecture_code_comprehension_guide.md) | A2UI / Lit custom elements, Vite bundling, and island module seams |
| [GCP Deployment Guide](docs/GCP_DEPLOYMENT_GUIDE.md) | Cloud Run, Cloud Build, Cloud SQL, Secret Manager, and custom domain setup |
| [Edge Infrastructure (`edge.tf`)](infra/edge/edge.tf) | Global External ALB, Cloud Armor throttles, Cloud CDN Option B, Certificate Manager |

---

## Repository Map

| Path | Purpose |
| :--- | :--- |
| [`danielmherman/`](danielmherman/) | Django settings, ASGI entrypoint, URL routing, and CSP middleware |
| [`demo/`](demo/) | Live clinical copilot BFF: OAuth, atomic credits, SSE relay (`ask/`), and test suite (`tests/`) |
| [`content/`](content/) | Portfolio CMS, architecture hub, interactive resume, legal pages, and funnel telemetry |
| [`static/`](static/) | Frontend JS islands (`copilot_*.js`), Lit / A2UI components, and CSS |
| [`tests/js/`](tests/js/) | Offline `node --test` + `jsdom` frontend console and citation contract suite |
| [`infra/edge/`](infra/edge/) | Terraform edge stack (`edge.tf`, `certificate.tf`, `dns.tf`, `edge.sh`) and DNS zone records |
| [`docs/`](docs/) | Active architecture, copilot, CMS, frontend JS, and GCP deployment docs |
| [`Makefile`](Makefile) | Standardized offline verification targets (`make lint`, `make boundaries`, `make test`, `make check`) |
| [`cloudbuild.yaml`](cloudbuild.yaml) | CI/CD pipeline: JS & Django gates, Docker push, DB migrations, cohort seeding, zero-downtime deploy |

---

## 60-Second Offline Quickstart

Zero cloud credentials are required to build, lint, certify AST/JS boundaries, and run the full test suites:

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
npm ci
make check
```

To run the local development server in offline fixture mode (`DEMO_FIXTURE_MODE=true`):

```bash
sh scripts/dev.sh
```
