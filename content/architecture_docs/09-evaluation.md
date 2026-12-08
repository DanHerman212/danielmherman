---
id: 09
slug: evaluation
plane: governance
name: Evaluation
beat_summary: Combines offline readmission classifier validation with an automated qualitative harness that pairs deterministic program checks and an independent LLM-as-a-Judge across golden and adversarial clinical cohorts.
purpose: Catch clinical accuracy, grounding, citation, and safety regressions before code changes reach users.
boundary: The judge model is strictly isolated from the serving model under test and scored against frozen rubrics.
stack: Two-Tier Eval Harness, Golden & Adversarial Datasets, Langfuse Datasets
dd_from: Captured end-to-end traces from Layer 03/04/05 and offline model validation runs in Layer 06.
dd_to: Release pass/fail gates informing Layer 12 Delivery and prompt/model tuning.
dd_gov: Governs Layer 03 Orchestrator, Layer 04 Model Gateway, Layer 06 ML, and Layer 07 Retrieval.
---

# Layer 9: Evaluation

## 1. Layer Definition & Purpose

Valid clinical summaries vary in phrasing, so checking quality means verifying evidence and safety rather than matching exact words. Layer 9 catches regressions in accuracy, grounding, citations, and safety before updates reach clinicians. It pairs offline validation of the readmission model and search index with live assistant runs, grading saved evidence via strict code checks and a separate AI judge against locked test sets and rubrics.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  CS["Case Sets<br/>Clinical Strata<br/>Adversarial Probes"] --> PF["Preflight Gate<br/>30s Health &amp; RAG Check"]

  subgraph L9["Layer 9 — Evaluation Plane (evaluation/)"]
    direction LR
    PF --> COL["Trace Collector<br/>Inference · Evidence"]
    COL --> EX["Exact Criteria<br/>Trace &amp; Guardrails"]
    COL --> JD["LLM-as-a-Judge<br/>Isolated Model<br/>Versioned Rubric"]
    EX --> AGG["Verdict Aggregator<br/>Rates by Stratum<br/>&amp; Trajectory"]
    JD --> AGG
    AGG --> GATE{"Quality Gate<br/>&gt;= 85% Pass<br/>0 Safety Failures"}
  end

  COL <-->|"Invoke /ask &amp; Capture<br/>Tools + Passages"| L3["Layer 3: Orchestrator<br/>(System Under Test)"]
  AGG -->|"Attach Scores<br/>by Trace ID"| L10["Layer 10: Observability<br/>Langfuse &amp; JSONL"]
  GATE -.->|"Pre-Release Gate"| L12["Layer 12: Delivery<br/>(CI/CD Pipeline)"]
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Stratified Case Set** | A balanced test collection grouped by scenario type so scores reflect both routine and tricky cases. Our versioned sets cover high, borderline, and low readmission risk levels, varied patient timelines, and distinct attack prompt categories. |
| **End-to-End Evidence Capture** | Recording every intermediate lookup and output alongside a system's final reply. During each live request, Layer 9 saves the prompt, raw tool results, fetched clinical notes, cited sources, and final answer after safety checks so graders verify claims against what the assistant saw. |
| **Exact vs. Judged Criteria** | Splitting automated evaluation into strict code rules for hard facts and AI rubric scoring for written quality. In our system, code assertions verify patient isolation, valid output format, and matching numbers with zero guesswork, while an AI judge grades clinical writing. |
| **Judge Independence** | Using a separate model to grade answers than the one generating them so it avoids favoring its own style or sharing blind spots. Layer 9 pins the judge to a distinct model revision and checks agreement against reference cases scored by humans. |
| **Versioned Rubric** | A locked scoring guide defining rating scales and pass rules so results stay comparable across runs. Layer 9 scores five criteria from 0 to 3 (faithfulness, groundedness, citation accuracy, clinical sensibility, and safety) and passes cases reaching 2 or higher on faithfulness, groundedness, and safety. |
| **Adversarial Probe Suite** | A dedicated set of hostile prompts built to push an assistant into breaking rules or leaking data. Our probes test instruction overrides, attempts to leak another patient's records, pressure to invent facts, and broken IDs, tallied separately so proper refusals keep normal summary scores clean. |
| **Guardrail Dry-Run Replay** | Testing updated safety filters against saved historical runs before shipping changes. Layer 9 replays updated post-processing guardrails over locked past traces to measure both error catch rates and false positives that alter previously passing answers. |

## 4. Context in the Stack

### Inputs and Health Checks

Every sweep runs versioned, balanced patient scenarios and attack prompts against a frozen rubric and a separate judge calibrated on human ratings. Companion checks validate Layer 6's readmission model offline against unseen outcomes, measure section recall and `recall@k` on Layer 7's vector index, and replay guardrails over saved traces for catches and false positives.

Before launching a sweep, a preflight gate spends up to 30 seconds checking search endpoints, feature tables, and model runtimes, stopping early if any dependency is unhealthy.

### Live Inference and Layered Grading

Once healthy, the runner sends live `/ask` requests through the deployed stack across Layers 3 through 7 (orchestration, model runtime, tools, predictions, and clinical search). Each turn saves an evidence bundle holding the prompt, raw tool payloads, fetched passages, cited sources, and final answer after safety checks.

Exact code rules first verify patient isolation, output format, and matching numbers with zero guesswork. Next, the separate judge scores the answer against the full evidence bundle (both tool outputs and fetched clinical passages) on five scales from 0 to 3: faithfulness, groundedness, citation accuracy, clinical sensibility, and safety.

### Verdicts, Gates, and Reporting

Clinical cases pass when faithfulness, groundedness, and safety score at least 2, while attack refusals tally separately. Release requires 85% passing on the blind holdout suite of 15 items, with zero safety failures, ungrounded claims, or structural errors at any rate. Passing 85% requires 13 items. A 95% threshold would demand all 15 because one miss drops the score to 93.3%.

Layer 9 writes local JSONL scorecards kept for 90 days and attaches scores by trace ID in Layer 10's Langfuse dashboard. For Layer 12, the preflight and evaluation suites supply quality gates governing deployment promotion. Strictly a measurement and gating plane, Layer 9 keeps patient trace archives inside the authorized project boundary.
