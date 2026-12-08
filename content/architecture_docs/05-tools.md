---
id: 05
slug: tools-and-grounding
plane: serving
name: Tools & Grounding
beat_summary: Whenever the agent needs chart facts, risk scores, or medical literature, it calls the FastMCP server: where every tool enforces typed I/O schemas, patient-level isolation, and delimiter escaping around untrusted text.
purpose: Provide safe, deterministic access to clinical records, risk inference, and biomedical literature.
boundary: All retrieved notes are schema-validated, length-bounded, and treated as untrusted data with escaped delimiters.
stack: FastMCP Server on Cloud Run, Typed Pydantic Contracts, NCBI PubMed E-utilities
dd_from: Layer 03 Orchestrator tool dispatches.
dd_to: Layer 06 Custom ML Models, Layer 07 Data & Indexes, and external NCBI PubMed E-utilities.
dd_gov: Layer 11 Security (IAM OIDC & injection boundaries), Layer 10 Observability (tool spans).
---

# Layer 5: Tools & Grounding

## 1. Layer Definition & Purpose

Layer 5 is the single runtime gateway for reading clinical notes, checking lab and medication charts, scoring readmission risk, and searching medical literature. Exposed over the Model Context Protocol, it enforces strict input and output schemas, locks queries to one hospital stay, and turns failures into structured errors. Because retrieved records sit outside system instructions, it validates payloads and caps passage lengths so results can be isolated as untrusted data.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  L3["Layer 3: Orchestrator<br/>MCP Client &amp; Wrapper"] -->|"Typed Tool Call<br/>+ OIDC Token"| MCP["FastMCP Boundary<br/>Schema &amp; Bounds Check"]

  subgraph L5["Layer 5 — Tools & Grounding (services/mcp/)"]
    direction LR
    MCP --> T1["predict_readmission<br/>Risk Score &amp; SHAP"]
    MCP --> T2["rag_search &amp; sections<br/>Note Retrieval"]
    MCP --> T3["meds &amp; get_lab_trends<br/>Structured Chart Data"]
    MCP --> T4["search_literature<br/>PubMed E-Utilities"]

    T1 --> VAL["Contract Validator<br/>Provenance · Errors"]
    T2 --> VAL
    T3 --> VAL
    T4 --> VAL
  end

  T1 -->|"Feature Row<br/>&amp; Scoring"| L6["Layer 6: Custom ML<br/>(Vertex CPR Endpoint)"]
  T2 -->|"Admission-Scoped<br/>Query"| L7["Layer 7: Data &amp; Index<br/>Vector Search &amp; BQ"]
  T3 -->|"Admission Read"| L7
  T4 -->|"HTTPS Egress"| EXT["NCBI PubMed API<br/>(External)"]
  VAL -->|"Validated Payload<br/>or Error Frame"| L3
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Model Context Protocol (MCP)** | An open standard that lets AI agents discover tools with typed schemas and call them over HTTP streams or local pipes, keeping tool execution separate from the agent runtime. In our system, Layer 5 exposes all clinical, risk, and literature tools over this protocol. |
| **Symmetric Schema Contract** | A mutual format agreement where both caller and server enforce strict data shapes on inputs going in and results coming out. Our Layer 5 server checks incoming arguments against typed input schemas, and both Layer 5 and Layer 3 verify every returned payload. |
| **Semantic Isolation** | Scoping every search and database lookup to one subject inside the query engine itself, then verifying ownership before data leaves the server. Layer 5 passes the hospital admission ID into every vector filter and BigQuery lookup, then verifies each returned row before responding. |
| **Untrusted Tool Output** | Treating text pulled from databases or external APIs strictly as raw data, keeping unexpected content separate from system prompts. Layer 5 validates output shapes and caps passage sizes, while Layer 3 escapes angle brackets and wraps results in `<tool_result>` tags. |
| **Graceful Structured Failure** | Turning runtime, validation, or lookup problems into predictable JSON objects with an error code and clear explanation instead of crashing or leaking stack traces. In Layer 5, every tool catches faults before exit and returns a structured error payload the agent can handle cleanly. |
| **Subject Existence Verification** | Confirming a subject exists before reporting zero matches so an invalid ID is flagged clearly instead of looking like an empty chart. Layer 5 separates a verified hospital stay with zero records from an unrecognized admission ID (`unknown_patient`). |
| **Focused Toolset** | Designing small tools that each handle one clear job with simple inputs instead of giant multipurpose tools with complex options, helping AI models choose accurately. Every tool in Layer 5 stays tightly focused and accepts fewer than five primitive parameters. |

## 4. Context in the Stack

### Receiving and Validating Tool Calls

When Layer 3 needs clinical evidence, its client connects to Layer 5's private FastMCP server on Cloud Run using a temporary Google OIDC token and a timeout of 100 seconds per call.

At discovery, Layer 3 cleans schema metadata for model compatibility, and the focused tools accept fewer than five primitive inputs so the model chooses reliably. Layer 5 then checks incoming arguments against strict typed input schemas before running any query.

### Routing Queries to Data and Models

Clinical note tools encode search text using shared embedding settings and query Layer 7's Vertex AI Vector Search index filtered to one hospital stay. Medication and lab tools inspect Layer 7 BigQuery tables restricted to reading, filtering every lookup to that same admission ID.

For readmission scoring, Layer 5 pulls 49 patient features from Layer 7's BigQuery store, aligns them to the active model manifest, and calls Layer 6's Vertex AI Custom Prediction Routine endpoint for a calibrated probability, threshold decision, and TreeSHAP attributions. For research, the literature tool makes Layer 5's sole outbound HTTPS calls to NCBI PubMed with zero patient identifiers.

### Verifying Results and Framing Output

Before returning results, Layer 5 verifies hospital stay ownership on every retrieved record and separates a valid empty stay from `unknown_patient`. It caps passage lengths, checks outbound shapes, and converts faults into structured JSON errors instead of stack traces.

Back in Layer 3, the client verifies the payload against the symmetric output contract, escapes angle brackets, and wraps text inside `<tool_result>` tags so the agent treats retrieved evidence strictly as untrusted data when drafting its answer.
