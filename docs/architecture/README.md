# Architecture and infrastructure

Two products, one Django project, deployed as one service. This document covers what the
application is built from, where it runs, and the path a copilot question takes beyond it.

## Application

Ordinary Django: models define the data, class-based views select and shape it, templates
present it. The repository holds two apps — `content` for the site and `demo` for the
copilot — which share the platform below them and nothing else.

```mermaid
flowchart TD
  client["Browser"]

  subgraph app["Django application"]
    direction LR
    urls["URL dispatcher"] --> views["Views"]
    views --> templates["Templates"]
    views --> models["Models"]
    admin["Admin"] --> models
  end

  data["Primary database"]
  media["Object storage"]

  client -->|"HTTP request"| urls
  templates -->|"rendered page"| client
  models <-->|"ORM"| data
  media -.->|"uploaded images"| templates
```

The database is Postgres in production and SQLite in development, behind the same ORM.
Nothing in the application knows which one it is talking to.

## Deployment

Google Cloud, in `us-east1`. The service keeps one warm instance (`--min-instances 1`) to avoid cold-start latency on interactive `@` patient lookups and console loads, and the database is managed rather than run by the application.

```mermaid
flowchart TD
  client["Browser"]
  github["GitHub repository"]

  subgraph gcp["Google Cloud — us-east1"]
    direction LR
    web["Cloud Run<br/>Django"]
    jobs["Cloud Run jobs<br/>migrate · seed-demo-patients · purge-conversations"]
    sql["Cloud SQL<br/>Postgres"]
    store["Cloud Storage<br/>media"]
    secrets["Secret Manager"]
    build["Cloud Build"]
    registry["Artifact Registry"]
  end

  client -->|"custom domain, HTTPS"| web
  web -->|"socket"| sql
  web <-->|"media files"| store
  web -.->|"secrets as env vars"| secrets
  jobs -->|"apply migrations"| sql
  github -->|"push to main"| build
  build -->|"image"| registry
  registry -->|"deploy"| web
  build -->|"run"| jobs
```

## Repository Map

**A2UI** stands for **Agent-to-UI**, the server-driven UI protocol rendered in the console with Lit custom elements (`@a2ui/lit`).

| Path | Purpose |
| :--- | :--- |
| [`danielmherman/`](../../danielmherman/) | Django settings, ASGI entrypoint, URL routing, and CSP middleware |
| [`demo/`](../../demo/) | Live clinical copilot BFF: OAuth, atomic credits, SSE relay (`ask/`), Langfuse scores, and test suite (`tests/`) |
| [`content/`](../../content/) | Portfolio CMS, architecture hub, interactive resume, legal pages, and site funnel analytics |
| [`static/`](../../static/) | Frontend JS islands (`copilot_*.js`), Lit / A2UI components, and CSS |
| [`tests/js/`](../../tests/js/) | Offline `node --test` + `jsdom` frontend console and citation contract suite |
| [`infra/edge/`](../../infra/edge/) | Terraform edge stack (`edge.tf`, `certificate.tf`, `dns.tf`, `edge.sh`) and DNS zone records |
| [`docs/`](../../docs/) | Active architecture, copilot, CMS, frontend JS, and GCP deployment docs |
| [`Makefile`](../../Makefile) | Standardized offline verification targets (`make setup`, `make lint`, `make boundaries`, `make test`, `make check`) |
| [`cloudbuild.yaml`](../../cloudbuild.yaml) | CI/CD pipeline: JS & Django gates, Docker push, DB migrations, cohort seeding, zero-downtime deploy |

## Related Guides

| Guide | Focus |
| :--- | :--- |
| [Content Management System](../cms/README.md) | Personal portfolio, articles, resume lens switcher, and contact inbox |
| [Frontend JS Architecture Guide](../code_comprehension/frontend_javascript_architecture_code_comprehension_guide.md) | A2UI / Lit custom elements, Vite bundling, and island module seams |
| [Edge Infrastructure (`edge.tf`)](../../infra/edge/edge.tf) | Global External ALB, Cloud Armor throttles, Cloud CDN Option B, Certificate Manager |