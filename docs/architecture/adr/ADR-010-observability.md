# ADR-010: Observability

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `ADR-001`, `ADR-002`
- **Infrastructure Classification:** Required (`OpenTelemetry SDK`, `Structured JSON Logs`, `Postgres Diagnostics`); Recommended/Required in Compose Observability Profile (`OTel Collector`, `Prometheus`, `Grafana`)

---

## Context

`RAG-PRD-001` Principle 7 ("Observable by default"), FR-10 (structured logs, distributed tracing, request correlation IDs, pipeline execution traces, retrieval diagnostics, provider latency, error categorization, operational metrics, and operator answer explainability), and FR-09 operational metrics require comprehensive runtime and domain observability.

## Problem Statement

How should Groundline unify runtime telemetry (traces, metrics, logs) across `apps/api` and `workers/` while also delivering deep RAG-specific explainability (why an answer was generated and which chunks/scores contributed)?

## Decision Drivers

- **FR-10:** Operators must correlate HTTP requests, async worker jobs, external provider calls, and retrieval/citation decisions.
- **NFR-05 / Principle 4:** Avoid lock-in to proprietary APM vendors.
- **NFR-01:** Telemetry emission must not block request execution.

## Alternatives Considered

### Option A: OpenTelemetry (OTLP) + OTel Collector + Prometheus + Grafana + Persistent Domain Diagnostics in PostgreSQL [PROPOSED]
- **Runtime Telemetry:** Instrument FastAPI, `httpx`, `sqlalchemy`, `redis`, and custom pipeline stages with OpenTelemetry Python SDK, exporting traces and metrics asynchronously via OTLP to an OpenTelemetry Collector -> Prometheus (metrics) & Grafana (dashboards) + optional OTLP trace backend (Tempo/Jaeger).
- **Structured Logging:** JSON logs enriched automatically with `trace_id`, `span_id`, `request_id`, `tenant_id`, and `error_category`.
- **Domain Diagnostics:** Persist `RetrievalRun`, `RetrievedPassage`, `RerankingRun`, `Answer`, and `Citation` records in PostgreSQL for queryable answer provenance.

### Option B: Proprietary APM SDK (e.g., Datadog / LangSmith only)
- Vendor-specific tracing/LLM observability SDKs.

### Option C: Logs + Prometheus `/metrics` Scraping Only (No Distributed Tracing)
- Expose `/metrics` directly on pods without OpenTelemetry trace propagation.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: OTel + Prom + Grafana + Domain Diagnostics** | Vendor-neutral CNCF standard; native FastAPI OTel support; seamless trace correlation across HTTP -> Redis Streams -> Workers; Grafana dashboards; SQL-queryable retrieval/citation provenance | Adds OTel Collector container in full observability profile |
| **B: Proprietary APM** | Quick hosted UI | Vendor lock-in, violates open-source portability (NFR-06), sends sensitive enterprise prompts to third-party SaaS |
| **C: Metrics + Logs Only** | Fewer containers | Cannot trace async ingestion jobs from API upload through worker embedding/indexing or break down per-provider span waterfalls |

## Operational Implications

- `OTEL_EXPORTER_OTLP_ENDPOINT` toggles export cleanly: in minimal unit tests, no-op/in-memory exporters run with zero external collector dependency; in Compose (`observability` profile) and production, telemetry flows to the OTel Collector.
- Metrics cardinality rules: **Never** attach high-cardinality labels like `document_id`, `chunk_id`, or `query_text` to Prometheus metrics (put those in OTel span attributes / PostgreSQL `RetrievalRun` diagnostics, keeping Prometheus labels bounded to `service`, `operation`, `provider`, `model`, `status`, `error_category`).
- Sensitive data redaction: Logs and OTel spans omit raw document content, API keys, and raw prompts by default (configurable debug flag off in production).

## Security Implications

- Telemetry pipelines must strip `Authorization` and `X-API-Key` headers and never log secrets or unredacted PII.
- Access to domain diagnostics (`/api/v1/retrieval-runs/{id}`) is strictly tenant-isolated and RBAC-gated (`diagnostics:read` / `knowledge_admin`).

## Cost Implications

- Open-source CNCF stack (OTel, Prometheus, Grafana) carries zero licensing fees and lets operators forward OTLP to any existing enterprise APM (Datadog, Grafana Cloud, Jaeger, Honeycomb) via collector config alone.

## Proposed Decision

Standardize on **OpenTelemetry (OTLP)** + **Structured JSON Logging** + **OpenTelemetry Collector -> Prometheus + Grafana**, paired with **PostgreSQL-persisted Retrieval/Reranking/Citation Diagnostics**.

- **Why it fits:** Directly matches PRD Section 8 and FR-10 while decoupling runtime telemetry from domain explainability.
- **Why alternatives were rejected/deferred:** Proprietary APMs create lock-in and data-residency issues; metrics-only breaks async pipeline tracing.
- **Lock-in & Migration Path:** OTel Collector exports to any backend via YAML configuration changes without touching Python code.

## Consequences

- Must define standard span names, metric names, and `error_category` enum values in `packages/core/telemetry`.
- Must enforce Prometheus label cardinality guidelines during code review.
