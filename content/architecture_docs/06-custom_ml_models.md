---
id: 06
slug: custom-ml-models
plane: serving
name: Custom ML Models
beat_summary: Scores each patient's 30-day unplanned readmission risk using a custom-trained XGBoost container on MIMIC-IV cohorts, and computes exact TreeSHAP attributions showing which clinical factors drove the risk score.
purpose: Deliver reproducible, calibrated readmission probability and per-patient feature attributions on demand.
boundary: Models are built and gated offline; serving endpoints load immutable, SHA-256 verified feature bundles.
stack: XGBoost CPR Container, TreeSHAP, Vertex AI Pipelines (KFP), Model Registry
dd_from: Online calls from Layer 05 FastMCP tools; offline model bundles from Vertex AI Registry.
dd_to: Structured risk score + SHAP driver payloads returned to Layer 05.
dd_gov: Layer 09 Evaluation (quantitative MLOps tier), Layer 12 Delivery (immutable digest promotion).
---

# Layer 6: Custom ML Models

## 1. Layer Definition & Purpose

Layer 6 exists to deliver reproducible, calibrated 30-day hospital readmission predictions backed by clear clinical explanations. Its offline Vertex AI pipeline trains our custom XGBoost classifier, enforces four automated quality gates, and packages verified model bundles with full lineage before deploying updates with no downtime. During live requests, the serving container returns calibrated risk probabilities and top clinical drivers to Layer 5.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  L7["Layer 7: Data &amp; Index<br/>BQ Encoded Features"] --> PIPE["Vertex Training<br/>Drift · HPO · Fit"]

  subgraph L6["Layer 6 — Custom ML Models (mlops/)"]
    direction LR
    PIPE --> GATES{"4 Pipeline Gates<br/>Drift · Benchmark<br/>Held-Out · Order"}
    GATES -->|"Pass"| REG["Vertex Registry<br/>Run · Commit · Data"]
    REG --> BDL["GCS Serving Bundle<br/>model.bst · manifest<br/>threshold · SHA-256"]
    BDL --> DEP["Blue/Green Deploy<br/>Digest CPR Image<br/>Live Health Probe"]
    DEP --> EP["Vertex CPR Endpoint<br/>Probability · Decision<br/>TreeSHAP"]
  end

  L5["Layer 5: MCP Tools<br/>predict_readmission"] -->|"49 Keyed Features"| EP
  EP -->|"Score + SHAP<br/>+ Model ID"| L5
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Custom Prediction Routine (CPR)** | A custom prediction container on Vertex AI that combines validation, scoring, and explanation inside one request. Ours verifies bundle checksums and 49 named numeric features, returning a calibrated risk probability, 0.11 decision flag, top 10 drivers, and model version tags. |
| **Serving Bundle** | A locked, versioned folder of model files stored together so weights and configuration always stay in sync. Passing runs save the trained model, the spec and clinical groupings for all 49 features, 0.11 threshold, gate scores, and SHA-256 checksums to Cloud Storage. |
| **Hard Pipeline Gate** | An automated checkpoint locked into pipeline code that blocks release when a model falls short. Our pipeline requires at most 20% feature drift, at least 0.01 AUCPR over the HOSPITAL baseline, at most 0.02 test drop, and completed fairness and explainability checks. |
| **ML Metadata Lineage** | An automatic audit trail linking a model back to the exact code and data that built it. Each approved Vertex AI Model Registry entry records its pipeline run, Git commit, container digest, and BigQuery source table timestamp and row counts. |
| **TreeSHAP Attribution** | An exact calculation for tree models showing how much each input pushed a risk score above or below the cohort baseline. During live scoring, our container sums the SHAP attributions for individual features into parent clinical categories and returns the top 10 drivers. |
| **Content-Addressed Image Digest** | Pinning a container image to its unique SHA-256 fingerprint, rather than a changeable tag, so production runs the exact bytes verified at build time. Layer 6 deploys prediction containers strictly by their immutable SHA-256 digest. |
| **Blue/Green Endpoint Promotion** | Rolling out a new model beside the live one with no downtime before retiring the old version. Deployment mounts the digest container at 0% traffic, runs a test probe checking health and model identity, shifts to 100%, and retires the prior revision. |

## 4. Context in the Stack

### Offline Training and Quality Gates

An offline Vertex AI pipeline pulls Layer 7's prepared BigQuery features, logging the table timestamp and row counts for lineage. It keeps each patient's hospital stays inside one split across training, validation, and testing, then trains an unweighted logistic XGBoost classifier for 30-day unplanned readmission.

Four fixed pipeline gates must pass before approval: at most 20% feature drift between training and validation, a model using default settings beating the HOSPITAL baseline by at least 0.01 AUCPR, unseen test results beating that baseline within a 0.02 AUCPR drop from validation, and completed subgroup fairness and explainability audits.

### Packaging, Registration, and Rollout

Passing runs save a versioned Cloud Storage bundle containing the model, ordered spec and clinical groupings for all 49 features, 0.11 threshold, gate scores, and SHA-256 checksums. Vertex AI Model Registry records the approved model with lineage to its pipeline run, Git commit, container digest, and BigQuery snapshot.

Blue/green rollout deploys the container pinned by its immutable SHA-256 digest. Automation mounts that container on the Vertex AI endpoint at 0% traffic, passes a synthetic health and model identity probe, shifts to 100% traffic, and retires the prior revision.

### Live Scoring and Traceability

Online, Layer 5's `predict_readmission` tool fetches one stay's 49 features from Layer 7 and sends a named dictionary to the Vertex AI container. In one pass, the container verifies bundle SHA-256 checksums and finite numeric values for all 49 keys.

The container returns a calibrated 30-day readmission probability, yes or no decision at the 0.11 threshold, top 10 TreeSHAP drivers grouped by clinical category, and model version tags. Layer 5 sends that payload to Layer 3 for clinical prose and charts, while Layer 10 traces link every answer to its model.
