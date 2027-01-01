# Groundline

**API-First Enterprise RAG & Knowledge Intelligence Platform**

Groundline is an open-source, multi-tenant Retrieval-Augmented Generation (RAG) and Knowledge Intelligence Platform, built in milestones against approved specifications. Release 1 is in `main` today: the control plane, tenancy and access control, ingestion and processing, embeddings, and dense retrieval with ACL enforcement at both Qdrant and PostgreSQL. Hybrid retrieval, reranking, grounded generation and evaluation are specified and scoped to Release 2.

Every claim below is marked **Built** (the code is in `main` today) or **Designed** (spec and interfaces approved, package not implemented yet).

![Groundline Knowledge Intelligence Console](docs/assets/groundline-console.png)

*The Knowledge Intelligence Console ([`apps/dashboard`](apps/dashboard/README.md)) is a UI mock: every workspace renders sample data from `apps/dashboard/src/data/mockConsoleData.ts`, and the only network call in the app is a `/health/ready` probe. The screen shows the Search & Grounded QA workspace as designed, with hybrid dense + sparse BM25 retrieval fused by RRF, server-injected Qdrant ACL pre-filters, PostgreSQL `FORCE RLS` hydration, `CitationVerifier` provenance and per-stage latency waterfalls. Of those, dense retrieval, the ACL pre-filters and the RLS hydration exist; the sparse, RRF, reranking and citation layers are Release 2.*

---

## Why Groundline: Production RAG Failure Modes

| Production failure mode | Approach | Status |
|---|---|---|
| **Vector-only search misses exact error codes & IDs** | Dense + sparse BM25 hybrid search fused with configurable Reciprocal Rank Fusion, plus cross-encoder reranking. Dense retrieval itself is live; `RetrievalService.retrieve` accepts `mode="dense"` only and `sparse_strategy` defaults to `none`. | **Designed** (Release 2) |
| **Cross-tenant data leaks or stale permissions** | Fail-closed PostgreSQL `FORCE ROW LEVEL SECURITY` with transaction-scoped `SET LOCAL`, server-injected Qdrant `CollectionGate AND DocumentGate` pre-filters, and Postgres ACL hydration revalidation before results are returned. | **Built** |
| **Hallucinated or unresolvable citations** | Deterministic `CitationVerifier` mapping every inline citation back to a retrieved chunk, the active `DocumentVersion` and a source location, with explicit insufficient-evidence abstention. No generation or verification code exists yet. | **Designed** (Release 2) |
| **Silent ingestion drops & duplicate reprocessing** | SHA-256 document fingerprinting, explicit version lifecycle (`active` / `deleting` / `deleted`), PostgreSQL transactional outbox with Redis Streams consumer recovery, dead-letter diagnostics and an S3 purge cascade. | **Built** |
| **Blind tuning & prompt regressions** | Evaluation framework tracking `Recall@K`, `Precision@K`, `MRR`, `nDCG@K` and citation validity, with opt-in judge isolation (`external_judge_opt_in=false` by default). Nothing measures retrieval quality yet. | **Designed** (Release 2) |
| **Vendor lock-in across embeddings, LLMs & rerankers** | Provider interfaces in `groundline_core.ports` (`ObjectStoragePort`, `JobQueuePort`, `EmbeddingProviderPort`, `VectorStorePort`) keep the built layers swappable. Embeddings ship two providers plus a caching wrapper. There is no reranker or generation port yet. | **Partially built** |

---

## Release 2: designed, not built

These are the pieces the top of this README used to describe in the present tense. Each one is specified under `docs/`, and none of them runs today.

- **Sparse BM25 retrieval.** `sparse_strategy` is a per-`IndexConfiguration` field (`none` | `qdrant_bm25` | `opensearch`) that defaults to `none`. No sparse indexing or query path is implemented.
- **Hybrid search and RRF.** `RetrievalService.retrieve` (`packages/retrieval/groundline_retrieval/service.py`) rejects every mode except `dense`: `Mode '{mode}' is not enabled in Release 1; use 'dense'`.
- **Reranking.** `packages/reranking/groundline_reranking` is a placeholder module that re-exports `GroundlineError`.
- **Grounded generation and `CitationVerifier`.** `packages/generation/groundline_generation` is the same placeholder. No prompt assembly, abstention policy or citation verification runs.
- **Evaluation framework.** `packages/evaluation/groundline_evaluation` is the same placeholder. No IR or citation metrics are computed.

---

## Knowledge Intelligence Console ([`apps/dashboard`](apps/dashboard/README.md))

A React + TypeScript console for the workflows the platform is designed to expose. It is a mock today: all five workspaces render fixtures from `apps/dashboard/src/data/mockConsoleData.ts`, and the app's only network call is the `/health/ready` probe, so the views show the intended shape of the data rather than live tenant data.

- **Search & Grounded QA** — the intended hybrid (`RRF`), dense and sparse query modes with a reranker toggle, abstention testing, inline citation provenance and latency waterfalls. The API behind it (`POST /api/v1/search`, `POST /api/v1/retrieve`) runs dense retrieval only.
- **Ingestion & Documents** — SHA-256 versions, chunking strategies, DLQ retry state and collection-to-document ACL inheritance. The endpoints behind this view are real (`/api/v1/documents`, `/api/v1/collections/{id}/documents`, `/api/v1/ingestion-jobs/{id}`); the view is not wired to them.
- **Retrieval Diagnostics** — per-run fusion scores, Qdrant vs. Postgres hydration drops and OpenTelemetry trace correlation. Partially built: `GET /api/v1/retrieval-runs/{run_id}` returns the candidates evaluated, the stale-filtered count, latency, diagnostics and ranked passages stored in `retrieval_runs`; there is no list endpoint, and fusion scores arrive with hybrid retrieval in Release 2. The view does not call it.
- **Evaluation Runs** — designed; `packages/evaluation` is a placeholder.
- **Tenancy, ACL & Audit** — designed in the UI, over endpoints that exist: `/api/v1/tenants`, `/api/v1/api-keys`, `/api/v1/audit-events`, collection ACLs and `FORCE RLS`.

---

## Architecture & Technology Stack

| Layer | Technology | Status |
|---|---|---|
| **API & Modular Monolith** | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic | Built |
| **Authoritative Persistence** | PostgreSQL 16 (`FORCE ROW LEVEL SECURITY`, transactional outbox, audit events) | Built |
| **Dense Retrieval** | Qdrant dense vectors with `CollectionGate AND DocumentGate` pre-filters and Postgres ACL revalidation | Built |
| **Sparse & Hybrid Retrieval** | Qdrant BM25 sparse vectors, RRF hybrid queries, optional OpenSearch lexical profile | Designed (Release 2) |
| **Async Messaging & Cache** | Redis 7 (Streams consumer groups, DLQ, bounded cache) | Built |
| **Object Storage** | S3-compatible storage (`rustfs/rustfs` for local Compose; AWS S3 / GCS compatible) | Built |
| **Observability** | OpenTelemetry traces and correlation IDs wired in `groundline_core`; Prometheus scrape and OTel Collector configs in `infrastructure/observability`; no Grafana dashboards yet | Partially built |
| **Management Console** | React 18, TypeScript, Vite (`apps/dashboard`), sample data | Built (mock) |
| **Quality & Tooling** | `uv`, `ruff`, `mypy` (strict), `import-linter`, `pytest` | Configured; run locally, no workflow runs them on push or PR yet (#3) |

---

## Repository Structure

```text
groundline/
├── apps/
│   ├── api/                  # FastAPI control plane, /health probes, versioned API
│   └── dashboard/            # Knowledge Intelligence Console (React + Vite + TypeScript)
├── packages/
│   ├── core/                 # Shared config, async DB/RLS helpers, ports, queue, OTel
│   ├── ingestion/            # Document fingerprinting, upload validation, lifecycle, purge
│   ├── processing/           # Parsing, normalization, versioned chunking pipelines
│   ├── embeddings/           # Embedding provider abstractions, batching, caching
│   ├── retrieval/            # Dense search, ACL pre-filters, hydration revalidation
│   ├── reranking/            # Placeholder — Release 2
│   ├── generation/           # Placeholder — Release 2
│   ├── evaluation/           # Placeholder — Release 2
│   └── sdk-python/           # Typed Python client SDK
├── workers/                  # Redis Streams consumer runtime and persistence
├── infrastructure/           # Dockerfiles, Postgres RLS init, OTel/Prometheus configs
├── migrations/               # Alembic migrations (including RLS isolation probe)
├── scripts/                  # Qdrant & S3-compatible bucket initialization utilities
├── tests/                    # unit/, contract/, integration/, security/, evaluation/
└── docs/                     # Approved PRD, Architecture Specs, ADRs, Assets
```

---

## Governance & Approved Specifications

Every component traces back to approved engineering artifacts under [`docs/`](docs/):

- [`RAG-PRD-001`](docs/product/RAG-PRD-001.md) — Approved Product Requirements Specification (`v0.1.0`)
- [`RAG-ARCH-001`](docs/architecture/RAG-ARCH-001.md) — Approved System Architecture Specification (`v0.1.0`)
- [`RAG-COMP-001`](docs/architecture/RAG-COMP-001.md) — Approved Component Specification (`v0.1.0`)
- [`RAG-ERD-001`](docs/architecture/RAG-ERD-001.md) — Approved Data Architecture & Entity Relationships (`v0.1.0`)
- [`RAG-API-001`](docs/architecture/RAG-API-001.md) — Approved API Architecture & Contracts (`v0.1.0`)
- [`RAG-SEC-001`](docs/architecture/RAG-SEC-001.md) — Approved Security Architecture (`v0.1.0`)
- [`RAG-BOOT-001`](docs/architecture/RAG-BOOT-001.md) — Approved Bootstrap & Environment Specification (`v0.1.0`)
- [`RAG-ARCH-REVIEW-001`](docs/architecture/RAG-ARCH-REVIEW-001.md) — Architecture Review & Remediation Register
- [Architecture Decision Records](docs/architecture/adr/) — `ADR-001` through `ADR-011` (`Accepted`)

---

## Current Milestone Status

- **Completed:**
  - **Milestone 1:** Approved PRD, System Architecture, Security, ERD, API, Component specs, and `ADR-001`–`ADR-011`.
  - **Milestone 2:** Repository bootstrap, Docker Compose multi-profile infrastructure, Alembic/RLS migration baseline, Qdrant & S3 init scripts, strict local gates (`ruff`, `mypy`, `import-linter`, `pytest`), and the **Knowledge Intelligence Console UI** (`apps/dashboard`, sample data).
  - **Milestone 3:** Release 1 Core Auth (`glk_*` API keys + OIDC JWT), Multi-Tenancy, RBAC (`6` baseline roles + `CollectionGate AND DocumentGate` evaluator), append-only `audit_events`, `/api/v1/{tenants,api-keys,audit-events}`, and PostgreSQL `FORCE ROW LEVEL SECURITY`.
  - **Milestone 4:** Release 1 Ingestion, Processing (`PDF`/`DOCX`/`TXT`/`MD`/`HTML`), Pluggable Embeddings, Qdrant Dense Retrieval with ACL pre-filters + PostgreSQL hydration revalidation, Redis Streams + Outbox worker runtime, S3 purge cascade, and typed Python SDK (`groundline_sdk`).
- **Next:**
  - **Release 2 (Milestone 5):** Sparse BM25 retrieval, Hybrid search + Reciprocal Rank Fusion (`RRF`), Reranking (`RerankerPort`), and the diagnostics list view with per-stage fusion scores.
  - **Release 2 (Milestone 6):** Grounded generation, `CitationVerifier`, and the evaluation framework.

---

## Local Development Quickstart

### 1. Backend & Core Infrastructure

```bash
cp .env.example .env
uv sync --frozen
docker compose --profile core up -d
```

Optional Compose profiles:

```bash
# Add OpenTelemetry Collector and Prometheus
docker compose --profile core --profile observability up -d

# Include optional OpenSearch lexical retrieval profile
docker compose --profile core --profile opensearch up -d
```

### 2. Knowledge Intelligence Console (`apps/dashboard`)

```bash
cd apps/dashboard
npm install
npm run dev
```

The console always renders sample data. When `apps/api` is not running on `:8000` the `/health/ready` probe fails and the header shows `SPEC DEMO`; with the API up, the probe succeeds and the header shows `LIVE API`, while the workspaces still render the same fixtures. Vite proxies `/api` and `/health` automatically.

### 3. Verification Suite

```bash
# Python static checks, strict typing, and architectural boundary contracts
uv run ruff check .
uv run mypy apps packages workers scripts tests
uv run lint-imports

# Unit & contract tests (fast, offline)
uv run pytest -m "unit or contract" -v

# Full suite including live Docker Compose integration & security RLS probes
GROUNDLINE_RUN_LIVE_TESTS=1 uv run pytest -v

# Dashboard type-check & production bundle
cd apps/dashboard && npm run build
```

---

## License

Licensed under the [Apache License 2.0](LICENSE) (per `RAG-ARCH-001` §13).
