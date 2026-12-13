---
id: 07
slug: data-and-indexes
plane: serving
name: Data & Indexes
beat_summary: Holds the analytical clinical tables, sectioned discharge notes, and approximate nearest-neighbor vector indexes that ground responses in patient data: strictly read-only during serving and fingerprint-locked to offline pipelines.
purpose: Serve structured EHR features and semantic note chunks quickly without ever mutating data on live turns.
boundary: Offline Dataform and indexing pipelines guarantee ingest and serve embeddings stay in identical coordinate space.
stack: BigQuery, Dataform, Vertex AI Vector Search (ScaNN Tree-AH), Cloud Storage
dd_from: Layer 05 FastMCP retrieval queries and offline Dataform / embedding batch pipelines.
dd_to: Clinical tables, EHR records, and matched note chunks back to Layer 05.
dd_gov: Layer 09 Evaluation (index recall gates), Layer 11 Security (IAM least-privilege access).
---

# Layer 7: Data & Indexes

## 1. Layer Definition & Purpose

The Data and Indexes layer holds the persistent clinical evidence that grounds every patient answer: BigQuery feature tables, discharge notes, and Vertex AI Vector Search indexes. Stored data outlives code deployments, and live requests only read from it while offline batch pipelines handle all updates. Source checksums, one shared embedding setup, and staged accuracy checks keep every index aligned with live queries before it serves traffic.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  SRC["Source Tables (BQ)<br/>Clinical Notes<br/>Encoded Features"] --> FP["Offline Ingest<br/>Data Fingerprint<br/>Split Scoping"]

  subgraph L7["Layer 7 — Data & Indexes"]
    direction LR
    FP --> CHK["Deterministic Chunker<br/>Section-Bounded<br/>Reproducible IDs"]
    CHK --> EMB["Vector Embedding<br/>Single Vector Space"]
    EMB --> MAN["Provenance Manifests<br/>Counts · Dimensions<br/>Data Digest"]
    MAN --> DEP["Blue/Green Indexer<br/>Staging Mount<br/>Recall@10 Gate"]
    DEP --> VS["Vertex Vector Search<br/>Admission-Restricted<br/>ANN Index"]
    SRC --> BQ["Read-Only Tables<br/>49-Feature View<br/>Authorized Cohort"]
  end

  VS -->|"IDs &amp; Distances"| L5["Layer 5: MCP Tools<br/>Retrieval &amp; Features"]
  BQ -->|"Notes &amp; Features"| L5
  BQ -->|"Training Splits"| L6["Layer 6: Custom ML<br/>(Training Pipeline)"]
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Read-Only Serving Substrate** | A data layer open strictly for reading during live traffic, with all writes isolated to offline batch pipelines. Our serving path reads BigQuery tables and Vector Search indexes, while Dataform and Vertex AI pipelines handle every update so evidence outlives code deployments. |
| **Deterministic Section Chunking** | A repeatable splitter that divides documents along standard headings into bounded passages with predictable IDs. Our pipeline splits notes into `{note_id}_{section}_{ordinal}` passages so Vector Search avoids storing a separate copy of the passage text while Layer 5 recovers it from BigQuery note rows. |
| **Single-Sourced Embedding Space** | One shared configuration for turning text into vectors so stored documents and live searches align in the same coordinate space. Both our offline indexing pipeline and Layer 5 online query encoder import the exact same model, dimension count, and task type constant. |
| **Data Fingerprint** | A cryptographic checksum tying derived outputs to an exact source data snapshot. Our pipeline hashes BigQuery table modification timestamps and row counts into Cloud Storage manifests for built indexes, reusing cached vectors only when both that digest and the embedding settings match. |
| **Admission Restriction Attribute** | A metadata tag stored on each vector so the search engine confines ranking to one scope inside the query itself. Our index tags every vector with a hospital admission ID (`hadm_id`), and live queries filter on that attribute so similarity matching covers one stay only. |
| **Recall-Gated Blue/Green Promotion** | A staged rollout pattern that tests a new search index alongside production before switching live traffic. Our deployer mounts each candidate under a staging ID, evaluates `recall@10` and empty result rates, and promotes passing builds while weak or unscored candidates undeploy cleanly. |
| **Authorized Cohort Derivation** | Building an application's allowed access list straight from the served tables so permissions stay aligned with real data. Our system derives the queryable admissions list programmatically from the admissions present in served BigQuery feature and note tables, keeping splits and fixtures in sync. |

## 4. Context in the Stack

### Preparing Tables and Building the Index

All writes happen offline so BigQuery tables, notes, and indexes outlive deployments while live traffic only reads. Dataform SQL builds analytical tables and a serving view of 49 features, sending training and validation splits (`analytics_dataset_encoded`) to Layer 6. The application derives its allowed admissions list programmatically from the served BigQuery feature and note tables.

Next, Vertex AI Pipelines hash BigQuery table timestamps and row counts, reusing cached vectors only when that checksum and shared embedding settings match. The ingestion pipeline excludes admissions from the training split when building the demonstration vector index.

It splits notes along standard headings into bounded passages with predictable IDs, embeds them using that setup, tags vectors with `hadm_id`, writes a Cloud Storage manifest, and enforces private Vector Search endpoints.

### Staging and Promoting New Indexes

Every candidate index goes through one staged blue/green path. The deployer reads its Cloud Storage manifest, mounts the candidate under a separate staging ID beside the live index, and checks `recall@10` and `empty_result_rate`. Passing candidates promote to production, while missing checks or scores below threshold trigger automatic staging removal as live traffic continues uninterrupted.

### Serving Live Clinical Queries

Layer 5's MCP server on Cloud Run mediates all live Layer 7 reads. For note search, Layer 5 encodes the query using the identical shared embedding config and queries Vector Search filtered by the admission tag, returning ranked passage IDs and similarity scores for that stay.

Layer 5 also queries BigQuery directly for full discharge notes, lab trends, medications, and the 49 features, then runs the same deterministic splitter over the note row to recover exact passage prose.
