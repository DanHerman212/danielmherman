"""Canonical 12-layer architecture metadata for the interactive SVG overview map."""

ARCHITECTURE_LAYERS: list[dict[str, str]] = [
    {
        "id": "01",
        "name": "Client & BFF",
        "beat_summary": "The clinician-facing browser renders interactive clinical views without holding secrets or logic, while the Django BFF serves as the sole public app boundary handling sessions, quotas, OIDC token minting, and SSE stream relay.",
        "purpose": "Authenticate users, enforce per-user quotas, persist conversation metadata, and relay streaming responses.",
        "boundary": "Browser stays an untrusted rendering surface; only the Django BFF talks to the private Agent service.",
        "stack": "Browser UI (A2UI), Django BFF on Cloud Run, Google OIDC, SSE",
    },
    {
        "id": "02",
        "name": "Edge & Front Door",
        "beat_summary": "Every public request meets the network perimeter here first: TLS terminates at the Global External Application Load Balancer, Cloud Armor enforces WAF and per-IP path throttling, and a global trace ID is stamped before app compute runs.",
        "purpose": "Filter malicious or volumetric traffic and terminate TLS at the network edge prior to application compute.",
        "boundary": "Throttles expensive login and inference routes per client IP while allowing normal static asset loads.",
        "stack": "Global External ALB, Cloud Armor WAF, Cloud DNS, Certificate Manager, Terraform",
    },
    {
        "id": "03",
        "name": "Orchestrator",
        "beat_summary": "A stateless Starlette and LangGraph execution loop receives the validated request, routes structured slash commands down deterministic fast-paths or runs a bounded ReAct loop for open questions, verifies claims, and builds the UI response.",
        "purpose": "Control the end-to-end turn lifecycle between validated input, tool calls, guardrails, and streamed output.",
        "boundary": "Stateless across turns with strict step caps and deterministic post-model citation reconciliation.",
        "stack": "Starlette, LangGraph, Deterministic Fast-Paths, A2UI Composer",
    },
    {
        "id": "04",
        "name": "Model Runtime & Gateway",
        "beat_summary": "Every LLM call flows through one centralized gateway that pins exact Vertex AI Gemini model revisions, sets per-call timeouts and thinking budgets, handles rate-limit retries cleanly, and meters token usage.",
        "purpose": "Isolate foundation model invocation behind a single policy boundary with predictable latency and cost bounds.",
        "boundary": "No direct provider SDK calls outside the gateway; every timeout, retry, and safety threshold is explicit.",
        "stack": "Vertex AI Gemini (gemini-4-hydrogen, gemini-2.5-flash), Timeout & Retry Policy",
    },
    {
        "id": "05",
        "name": "Tools & Grounding",
        "beat_summary": "Whenever the agent needs chart facts, risk scores, or medical literature, it calls the FastMCP server: where every tool enforces typed I/O schemas, patient-level isolation, and delimiter escaping around untrusted text.",
        "purpose": "Provide safe, deterministic access to clinical records, risk inference, and biomedical literature.",
        "boundary": "All retrieved notes are schema-validated, length-bounded, and treated as untrusted data with escaped delimiters.",
        "stack": "FastMCP Server on Cloud Run, Typed Pydantic Contracts, NCBI PubMed E-utilities",
    },
    {
        "id": "06",
        "name": "Custom ML Models",
        "beat_summary": "Scores each patient's 30-day unplanned readmission risk using a custom-trained XGBoost container on MIMIC-IV cohorts, and computes exact TreeSHAP attributions showing which clinical factors drove the risk score.",
        "purpose": "Deliver reproducible, calibrated readmission probability and per-patient feature attributions on demand.",
        "boundary": "Models are built and gated offline; serving endpoints load immutable, SHA-256 verified feature bundles.",
        "stack": "XGBoost CPR Container, TreeSHAP, Vertex AI Pipelines (KFP), Model Registry",
    },
    {
        "id": "07",
        "name": "Data & Indexes",
        "beat_summary": "Holds the analytical clinical tables, sectioned discharge notes, and approximate nearest-neighbor vector indexes that ground responses in patient data: strictly read-only during serving and fingerprint-locked to offline pipelines.",
        "purpose": "Serve structured EHR features and semantic note chunks quickly without ever mutating data on live turns.",
        "boundary": "Offline Dataform and indexing pipelines guarantee ingest and serve embeddings stay in identical coordinate space.",
        "stack": "BigQuery, Dataform, Vertex AI Vector Search (ScaNN Tree-AH), Cloud Storage",
    },
    {
        "id": "08",
        "name": "Memory & Session State",
        "beat_summary": "Because the orchestrator holds zero in-memory state, multi-turn history lives in Cloud SQL PostgreSQL: with each session locked to one patient admission and prior tool outputs replayed structurally by passage ID.",
        "purpose": "Preserve multi-turn continuity cleanly across stateless container restarts and horizontal scaling.",
        "boundary": "Sessions never duplicate raw clinical note text into transactional storage; citations resolve cleanly on replay.",
        "stack": "Cloud SQL PostgreSQL, Structural Replay Engine, Cloud Run Retention Jobs",
    },
    {
        "id": "09",
        "name": "Evaluation",
        "beat_summary": "Combines offline readmission classifier validation with an automated qualitative harness that pairs deterministic program checks and an independent LLM-as-a-Judge across golden and adversarial clinical cohorts.",
        "purpose": "Catch clinical accuracy, grounding, citation, and safety regressions before code changes reach users.",
        "boundary": "The judge model is strictly isolated from the serving model under test and scored against frozen rubrics.",
        "stack": "Two-Tier Eval Harness, Golden & Adversarial Datasets, Langfuse Datasets",
    },
    {
        "id": "10",
        "name": "Observability",
        "beat_summary": "Links every live answer back to its exact commit, model pin, ML bundle, tool sequence, and time-to-first-token: splitting zero-PII Cloud Logging archives from self-hosted Langfuse + ClickHouse traces via non-blocking callbacks.",
        "purpose": "Reconstruct production behavior, latency bottlenecks, and failures without reproducing live incidents.",
        "boundary": "Observability sinks are strictly non-blocking so a telemetry outage can never fail a clinical request.",
        "stack": "Self-Hosted Langfuse v4 + ClickHouse, Cloud Logging Archive, TTFT Stage Metrics",
    },
    {
        "id": "11",
        "name": "Security & Identity",
        "beat_summary": "Treats every external input: user prompts, database rows, and retrieved clinical notes: as untrusted, isolating every microservice with per-service IAM identities, OIDC tokens, and escaped data boundaries.",
        "purpose": "Ensure compromised inputs or services cannot escalate privileges or cross patient admission boundaries.",
        "boundary": "No shared wildcard credentials; zero raw patient prose enters durable operational logs.",
        "stack": "Cloud IAM, Service OIDC Tokens, Secret Manager, Delimiter Guards",
    },
    {
        "id": "12",
        "name": "Delivery (CI/CD)",
        "beat_summary": "Builds, migrates, and promotes immutable container images via version-controlled Cloud Build pipelines under a dedicated deployer identity: completing migrations before shifting live traffic.",
        "purpose": "Ensure code, prompts, schemas, and containers ship identically and can roll back cleanly in seconds.",
        "boundary": "Zero manual console edits; every production Cloud Run revision traces directly to a tested Git commit.",
        "stack": "Cloud Build (cloudbuild.yaml), Artifact Registry, Cloud Run Revisions, Terraform",
    },
]

ARCHITECTURE_TRACE_STEPS = [
    {
        "layer": "01",
        "edges": [],
        "gov": ["10", "11"],
        "story": "A clinician enters a discharge question in the browser workspace. The Django BFF validates the session, enforces per-user quotas, and prepares an authenticated call.",
    },
    {
        "layer": "02",
        "edges": ["edge-01-02"],
        "gov": ["10", "11"],
        "story": "Public traffic crosses the Global External ALB and Cloud Armor WAF, enforcing path-scoped throttling and stamping a global trace ID ahead of app compute.",
    },
    {
        "layer": "03",
        "edges": ["edge-02-03"],
        "gov": ["09", "10", "11"],
        "story": "The stateless Starlette & LangGraph Orchestrator receives the request with an OIDC token and selects either a deterministic fast-path or a bounded reasoning loop.",
    },
    {
        "layer": "08",
        "edges": ["edge-03-08"],
        "gov": ["10", "11"],
        "story": "Before generating a response, the Orchestrator loads admission-pinned conversation history from Cloud SQL PostgreSQL and replays prior tool calls structurally.",
    },
    {
        "layer": "04",
        "edges": ["edge-03-04"],
        "gov": ["09", "10", "11"],
        "story": "Model inference routes through the Model Runtime & Gateway, applying the pinned Vertex AI Gemini revision, timeout deadline, thinking budget, and token accounting.",
    },
    {
        "layer": "05",
        "edges": ["edge-03-05"],
        "gov": ["10", "11"],
        "story": "When patient evidence or scoring is needed, the FastMCP Tools & Grounding server validates typed arguments and isolates queries to the pinned admission.",
    },
    {
        "layer": "06",
        "edges": ["edge-05-06"],
        "gov": ["09", "10", "12"],
        "story": "To assess readmission risk, Layer 05 invokes the Custom ML Models endpoint—returning calibrated XGBoost probabilities alongside exact per-patient TreeSHAP drivers.",
    },
    {
        "layer": "07",
        "edges": ["edge-05-07"],
        "gov": ["09", "10", "11"],
        "story": "Simultaneously, Layer 05 queries read-only BigQuery tables and the ScaNN Tree-AH vector index, returning grounded evidence for Layer 03 guardrails to stream back through Layer 01.",
    },
]


def build_hub_payload() -> dict:
    """Serialize minimal interactive map + beat payload for json_script."""
    return {
        "layers": {
            layer["id"]: {
                "id": layer["id"],
                "name": layer["name"],
                "beatSummary": layer["beat_summary"],
                "purpose": layer["purpose"],
                "boundary": layer["boundary"],
                "stack": layer["stack"],
            }
            for layer in ARCHITECTURE_LAYERS
        },
        "traceSteps": ARCHITECTURE_TRACE_STEPS,
    }
