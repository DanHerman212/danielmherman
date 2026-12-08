---
id: 01
slug: client-and-bff
plane: serving
name: Client & BFF
beat_summary: The clinician-facing browser renders interactive clinical views without holding secrets or logic, while the Django BFF serves as the sole public app boundary handling sessions, quotas, OIDC token minting, and SSE stream relay.
purpose: Authenticate users, enforce per-user quotas, persist conversation metadata, and relay streaming responses.
boundary: Browser stays an untrusted rendering surface; only the Django BFF talks to the private Agent service.
stack: Browser UI (A2UI), Django BFF on Cloud Run, Google OIDC, SSE
dd_from: Clinician browser requests (after Layer 02 Edge inspection) and SSE events returning from Layer 03.
dd_to: Layer 03 Orchestrator (/ask & /ask/stream) and Layer 08 PostgreSQL session tables.
dd_gov: Layer 11 Security (IAM & OIDC), Layer 10 Observability (edge trace IDs), Layer 12 Delivery.
---

# Layer 1: Client & BFF

## 1. Layer Definition & Purpose

Layer 1 keeps credentials and clinical logic safely on our servers while giving clinicians an interactive workspace in the browser. The browser only displays interface layouts prepared on the server and sends requests back to our backend. Behind Layer 2, the Django Backend-for-Frontend acts as the sole public entry point, managing user logins, usage quotas, conversation history, private Layer 3 calls, and live response streams.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  U["Clinician"] -->|"HTTPS"| B["Browser Workspace<br/>HTML / CSS / JS<br/>+ A2UI Renderer<br/>(Untrusted Surface)"]

  subgraph L1["Layer 1 — Client & Backend-for-Frontend"]
    direction LR
    B --> REQ["POST /demo/a2ui/ask/<br/>Intent · Cookie · CSRF<br/>CSP: connect-src 'self'"]
    REQ --> MW["Django Middleware<br/>Security · Session · Auth<br/>CSRF · Lockout"]
    MW --> BFF["Django BFF Views<br/>(Cloud Run)<br/>Cohort · Quota<br/>Turn Loader · SSE Relay"]
  end

  BFF -->|"Read / Write<br/>Session &amp; Turns"| DB[("Layer 8: Cloud SQL<br/>Session &amp; Turn Store")]
  BFF -->|"Bearer OIDC<br/>+ Trace ID"| AG["Layer 3: Orchestrator<br/>IAM-Private Cloud Run"]
  AG -.->|"SSE Frames<br/>+ Verified Payload"| BFF
  BFF -.->|"Relayed SSE"| B
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Backend-for-Frontend (BFF)** | A dedicated web server built for one application so the browser passes through a single controlled doorway. In our system, the Django BFF on Cloud Run serves the clinician workspace, manages logins and quotas, and calls the private Layer 3 Orchestrator. |
| **Django Middleware Pipeline** | A fixed chain of security checks that every incoming HTTP request passes before reaching application code. Our BFF uses Django's standard checks to enforce HTTPS, look up database sessions, identify the clinician, verify CSRF tokens, and block repeated failed logins. |
| **Session & Authentication State** | Keeping login records safely on the server so every request is verified centrally. The browser holds only a random session cookie sent over encrypted HTTPS, which our BFF looks up in Cloud SQL on each request to identify the clinician. |
| **Rendering vs. Interpretation** | Separating the work of drawing the screen from the work of analyzing clinical data. In our system, the browser only displays prepared UI layouts, matched citations, and suggested questions, while backend services match chart passages and format clinical details. |
| **Content Security Policy (CSP)** | A browser security rule sent in an HTTP header that restricts which servers page scripts may contact. We send the `connect-src 'self'` policy so the clinician's browser communicates strictly with our Django BFF. |
| **OIDC Identity Token** | A temporary, signed digital ID token that lets one cloud service prove its identity to another. Our Django BFF fetches a token scoped to the Layer 3 Orchestrator from Cloud Run's identity service and sends it in the request header. |
| **Server-Sent Events (SSE)** | A continuous HTTP stream from server to browser that pushes live updates over an open connection. Our BFF relays Orchestrator stage updates, such as planning, tool calls, tool results, and verification, over this stream before delivering the verified answer. |

## 4. Context in the Stack

### 1. Request Arrival and Security Checks

When a clinician asks a question or clicks a prompt button, the browser sends an HTTPS request with a session cookie and CSRF token, confined by Content Security Policy to our Django server. Layer 2 (load balancer and Cloud Armor) handles TLS encryption, filters malicious traffic, limits each IP's request rate, and attaches a trace ID.

On Cloud Run, our Django BFF is the sole public entry point. Its security pipeline enforces HTTPS, looks up the session cookie in Cloud SQL to authenticate the clinician, checks CSRF tokens, and blocks repeated failed logins.

The BFF validates a strict set of inputs (question or prompt choice, hospital admission ID, and optional conversation ID), rejecting unexpected fields before spending quota or calling Layer 3.

### 2. State Checks and Orchestrator Call

Staying stateless between requests, the BFF queries Cloud SQL in Layer 8 before dispatching work. It confirms cohort access for the clinician, claims a quota credit on new conversations, and loads recent turn history.

Next, the BFF mints a temporary Google Cloud OIDC identity token scoped to the Layer 3 Orchestrator's URL. It sends the validated input, formatted history, token, and forwarded trace ID to the private Orchestrator.

### 3. Live Streaming and Saving Verified Turns

While Layer 3 runs, the BFF relays live Server-Sent Events progress updates to the browser so clinicians see planning, tool calls, tool results, and verification steps as they happen.

Once Layer 3 returns a verified answer with matched citations, prepared UI components, and suggested next questions, the BFF saves the completed turn to Cloud SQL. It forwards that verified answer to the browser for display while keeping internal error traces and cloud metadata on the server.
