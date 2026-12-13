---
id: 02
slug: edge-and-front-door
plane: serving
name: Edge & Front Door
beat_summary: Every public request meets the network perimeter here first: TLS terminates at the Global External Application Load Balancer, Cloud Armor enforces WAF and per-IP path throttling, and a global trace ID is stamped before app compute runs.
purpose: Filter malicious or volumetric traffic and terminate TLS at the network edge prior to application compute.
boundary: Throttles expensive login and inference routes per client IP while allowing normal static asset loads.
stack: Global External ALB, Cloud Armor WAF, Cloud DNS, Certificate Manager, Terraform
dd_from: Public HTTPS traffic resolved via Cloud DNS and Certificate Manager.
dd_to: Layer 01 Django BFF via serverless Network Endpoint Group (NEG).
dd_gov: Layer 11 Security (perimeter defense), Layer 10 Observability (edge trace headers), Layer 12 Terraform IaC.
---

# Layer 2: Edge & Front Door

## 1. Layer Definition & Purpose

Layer 2 is the platform's front door, protecting the system before the app checks authentication or runs code. Once Cloud DNS resolves the domain name, the load balancer decrypts HTTPS, stamps a trace ID, and applies Cloud Armor rate limits per IP address. Admitted requests reach the Layer 1 Django Backend-for-Frontend, while separate Cloud Run ingress rules block direct URL bypasses.

## 2. Architecture & Boundary Diagram

```mermaid
flowchart LR
  U["Public Client"] --> DNS["Cloud DNS<br/>TTL 300s"]

  subgraph L2["Layer 2 — Edge & Network Perimeter"]
    direction LR
    DNS -->|"Active Edge"| ALB["Global External ALB<br/>Anycast IP · Managed TLS"]
    ALB --> WAF["Cloud Armor WAF<br/>Path-Scoped Throttle"]
    DNS -.->|"Cost-Saving Drain"| DM["Cloud Run Mapping<br/>Managed TLS"]
  end

  WAF -->|"Ingress: LB Only<br/>+ Trace Context"| BFF["Layer 1: Django BFF<br/>(Public Surface)"]
  DM -.->|"Ingress: All<br/>+ Trace Context"| BFF
  BFF -->|"OIDC Bearer Token<br/>+ Trace Context"| AG["Layer 3: Agent Service<br/>(IAM-Private)"]
  AG -->|"OIDC Bearer Token"| MCP["Layer 5: MCP Server<br/>(IAM-Private)"]
```

## 3. Core Engineering Terms

| Term | Definition |
| --- | --- |
| **Global External Application Load Balancer (ALB)** | A worldwide Google Cloud entry point that routes users to the nearest edge location through one static public IP address. Here, it decrypts HTTPS using prepared Certificate Manager certificates and stamps a trace ID onto every request before Layer 1 sees it. |
| **Serverless NEG (Network Endpoint Group)** | A Google Cloud connector that wires a load balancer straight to a Cloud Run service without managing servers or ports. Our edge uses it to hand admitted traffic to the Layer 1 Django app with each caller's real IP address intact. |
| **Cloud Armor Throttle** | A stateless edge firewall rule that caps request rates from any IP address before Layer 1 checks authentication. Here, it returns HTTP 429 past 30 requests per minute on login or 60 on the ask endpoint, while letting static JavaScript and CSS files load freely. |
| **Cloud Run Ingress Control** | A Cloud Run network gate that limits which callers can reach a hosted container. When our load balancer is active, this setting restricts the Layer 1 app to load balancer and internal traffic, rejecting direct `*.run.app` requests with HTTP 404 separately from Cloud Armor. |
| **Two-Phase DNS Drain** | A cutover pattern that separates creating edge infrastructure from changing DNS records. In Terraform, our load balancer and Cloud Run's native domain mapping both stay live across one 300s DNS TTL window, so toggling edge mode drops zero connections. |
| **Distributed Trace Context** | A shared request identifier passed between services so engineers can link every log entry and timing record for one call from start to finish. Our edge stamps `X-Cloud-Trace-Context` on every inbound request before app code runs, and downstream services forward it. |

## 4. Context in the Stack

### Domain lookup and edge entry

A browser starts by querying Cloud DNS, which resolves the domain name to an IP address with a 300s TTL for resolvers to cache rather than proxying HTTP traffic. Meanwhile, Certificate Manager keeps persistent DNS authorizations and prepared TLS certificates ready.

Actual HTTPS requests connect straight to the Global External Application Load Balancer on one static anycast IP address. There, the edge decrypts TLS and stamps `X-Cloud-Trace-Context` onto every request before any app compute or database query runs.

### Filtering traffic and guarding Layer 1

Before Layer 1 checks authentication on a request, Cloud Armor WAF throttles traffic per IP address by route. It caps `/accounts/login` at 30 requests per minute and `/demo/a2ui/ask` at 60 requests per minute, returning HTTP 429 when exceeded while letting static JavaScript and CSS assets load unthrottled.

Admitted requests cross a Serverless NEG into the Layer 1 Django Backend-for-Frontend on Cloud Run with the client's real IP address and trace ID intact. Separately from Cloud Armor, Cloud Run ingress control locks Layer 1 so direct hits to the default `*.run.app` URL fail with HTTP 404.

### Private service hops and idle transitions

Layer 1 is the only public app surface behind Layer 2, while the Layer 3 Agent service and Layer 5 MCP tool server remain private IAM services. Layer 1 calls Layer 3, and Layer 3 calls Layer 5, each presenting a temporary OIDC token minted for that target by its caller's service account alongside the trace ID.

Between demos, Terraform separates building edge infrastructure from updating DNS records. Both the load balancer and Cloud Run's native domain mapping serve together across one 300s DNS TTL window, letting operators switch into or out of idle mode without dropping connections.
