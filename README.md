# Groundline

**API-First Enterprise RAG & Knowledge Intelligence Platform**

Groundline is an open-source, multi-tenant Retrieval-Augmented Generation (RAG) and Knowledge Intelligence Platform engineered to solve the reliability, security, and observability failures of production RAG systems—rather than shipping another brittle document-Q&A wrapper.

![Groundline Knowledge Intelligence Console](docs/assets/groundline-console.png)

*Groundline Knowledge Intelligence Console ([`apps/dashboard`](apps/dashboard/README.md)) running the **Search & Grounded QA** workspace: hybrid dense + sparse BM25 retrieval (`RRF k=60`), server-injected Qdrant ACL pre-filters, PostgreSQL `FORCE RLS` hydration dropping stale vector candidates in real time, strict `CitationVerifier` provenance (`3/3 VERIFIED`), and stage-by-stage latency waterfalls.*

---

## Why Groundline: Production RAG Failures Solved

| Production Failure Mode | Groundline Architecture Solution |
|---|---|
| **Vector-only search misses exact error codes & IDs** | Native **Dense + Sparse BM25 Hybrid Search** fused via configurable Reciprocal Rank Fusion (**RRF**) plus cross-encoder reranking. |
| **Cross-tenant data leaks or stale permissions** | Fail-closed **PostgreSQL `FORCE ROW LEVEL SECURITY`** with transaction-scoped `SET LOCAL`, server-injected Qdrant **`CollectionGate AND DocumentGate`** pre-filters, and Postgres ACL hydration revalidation before reranking or LLM context assembly. |
| **Hallucinated or unresolvable citations** | Deterministic **`CitationVerifier`** maps every inline citation back to an actual retrieved chunk, active `DocumentVersion`, and source location—or enforces explicit insufficient-evidence abstention. |
| **Silent ingestion drops & duplicate reprocessing** | SHA-256 document fingerprinting, explicit version lifecycle (`active` / `deleting` / `deleted`), **PostgreSQL Transactional Outbox + Redis Streams** consumer recovery, and structured dead-letter diagnostics. |
| **Blind tuning & prompt regressions** | Reproducible **Evaluation Framework** tracking `Recall@K`, `Precision@K`, `MRR`, `nDCG@K`, `Citation Validity`, and opt-in judge isolation (`external_judge_opt_in=false` by default). |
| **Vendor lock-in across embeddings, LLMs & rerankers** | Explicit provider interfaces decoupling `ingestion`, `processing`, `embeddings`, `retrieval`, `reranking`, and `generation`. |

---

## Knowledge Intelligence Console ([`apps/dashboard`](apps/dashboard/README.md))

The interactive React + TypeScript console provides full operational visibility across five workspaces:

- **Search & Grounded QA** — Execute Hybrid (`RRF`), Dense, or Sparse BM25 queries with live reranker toggles, insufficient-evidence abstention testing, clickable inline citation provenance, stale-ACL hydration alerts, and pipeline latency waterfalls.
- **Ingestion & Documents** — Inspect SHA-256 document versions, chunking strategies, processing failures/DLQ retry state, and collection-to-document ACL inheritance.
- **Retrieval Diagnostics** — Audit per-run candidate fusion scores, Qdrant vs. Postgres hydration drops, and OpenTelemetry trace correlation.
- **Evaluation Runs** — Compare retrieval and grounded-generation metrics across configuration baselines with tenant-isolated evaluation datasets.
- **Tenancy, ACL & Audit** — Simulate deterministic `CollectionGate AND DocumentGate` authorization outcomes, verify `FORCE RLS` status, and inspect append-only `audit_events`.

---

## Architecture & Technology Stack

| Layer | Technology |
|---|---|
| **API & Modular Monolith** | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic |
| **Authoritative Persistence** | PostgreSQL 16 (`FORCE ROW LEVEL SECURITY`, Transactional Outbox, Audit Events) |
| **Vector & Sparse Retrieval** | Qdrant (dense vectors + BM25 sparse vectors + RRF hybrid queries; optional OpenSearch lexical profile) |
| **Async Messaging & Cache** | Redis 7 (Redis Streams consumer groups, DLQ recovery, bounded cache) |
| **Object Storage** | S3-compatible storage (`rustfs/rustfs` for local Compose; AWS S3 / GCS compatible) |
| **Observability** | OpenTelemetry traces & correlation IDs, Prometheus metrics, Grafana dashboards |
| **Management Console** | React 18, TypeScript, Vite (`apps/dashboard`) |
| **Quality & Tooling** | `uv`, `ruff`, `mypy` (strict), `import-linter`, `pytest` |

---

## Repository Structure

```text
groundline/
├── apps/
│   ├── api/                  # FastAPI control plane, /health probes, versioned API shell
│   └── dashboard/            # Knowledge Intelligence Console (React + Vite + TypeScript)
├── packages/
│   ├── core/                 # Shared config, async DB/RLS helpers, structured errors, OTel
│   ├── ingestion/            # Document fingerprinting, upload validation, lifecycle
│   ├── processing/           # Parsing, normalization, versioned chunking pipelines
│   ├── embeddings/           # Pluggable embedding provider abstractions & batching
│   ├── retrieval/            # Dense, sparse BM25, RRF hybrid search & ACL pre-filters
│   ├── reranking/            # Provider-independent reranking contracts
│   ├── generation/           # Grounded LLM assembly, abstention policy & CitationVerifier
│   ├── evaluation/           # Retrieval & faithfulness metrics, reproducible datasets
│   └── sdk-python/           # Type-safe Python client SDK
├── workers/                  # Async Redis Streams & reconciliation worker runtime
├── infrastructure/           # Dockerfiles, Postgres RLS init, OTel/Prometheus/Grafana configs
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
  - **Milestone 2:** Repository bootstrap, Docker Compose multi-profile infrastructure, Alembic/RLS migration baseline, Qdrant & S3 init scripts, strict CI gates, and the **Knowledge Intelligence Console UI** (`apps/dashboard`).
  - **Milestone 3:** Release 1 Core Auth (`glk_*` API keys + OIDC JWT), Multi-Tenancy, RBAC (`6` baseline roles + `CollectionGate AND DocumentGate` evaluator), append-only `audit_events`, `/api/v1/{tenants,api-keys,audit-events}`, and PostgreSQL `FORCE ROW LEVEL SECURITY`.
  - **Milestone 4:** Release 1 Ingestion, Processing (`PDF`/`DOCX`/`TXT`/`MD`/`HTML`), Pluggable Embeddings, Qdrant Dense Retrieval with ACL pre-filters + PostgreSQL hydration revalidation, Redis Streams + Outbox worker runtime, S3 purge cascade, and typed Python SDK (`groundline_sdk`).
- **Next:**
  - **Release 2 (Milestone 5):** Sparse BM25 retrieval, Hybrid search + Reciprocal Rank Fusion (`RRF`), Reranking (`RerankerPort`), and retrieval diagnostics.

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
# Add OpenTelemetry Collector, Prometheus, and Grafana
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

When the FastAPI service is not running locally, the console runs in `SPEC DEMO` mode with realistic multi-tenant retrieval, stale-ACL hydration, and citation provenance scenarios; once `apps/api` is running on `:8000`, Vite proxies `/api` and `/health` automatically.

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
