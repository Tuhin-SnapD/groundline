# GROUNDLINE
## Repository Bootstrap & Environment Specification

**Document ID:** RAG-BOOT-001  
**Version:** 0.1.0  
**Status:** Approved — Project Owner Approved (2026-12-25)  
**Authoritative Baselines:**
- `docs/product/RAG-PRD-001.md` (v0.1.0, Approved)
- `docs/architecture/RAG-ARCH-001.md` (v0.1.0, Approved)
- `docs/architecture/RAG-COMP-001.md`, `RAG-ERD-001.md`, `RAG-API-001.md`, `RAG-SEC-001.md` (v0.1.0, Approved)
- `docs/architecture/adr/ADR-001` through `ADR-011` (Accepted)

> **Governance Gate:** This specification defines the exact repository layout, dependency manifest, toolchain rules, container profiles, database/vector/storage initialization, and verification criteria required before creating code or infrastructure scaffolding. No scaffolding or implementation files are created until `RAG-BOOT-001` is approved.

---

## 1. Local Environment Verification Baseline

Environment verified directly on the target development host (`2026-12-25`):

| Tool / Component | Observed Status | Bootstrap Requirement |
|---|---|---|
| **OS / Shell** | Windows (`PowerShell 5.1`) | Scripts and Compose workflows must support Windows PowerShell and Linux CI cleanly |
| **Python** | `Python 3.12.10` | Pin `requires-python = ">=3.12,<3.13"` |
| **Package Manager** | `uv 0.13.13`, `pip 26.2.1` (`poetry` absent) | Standardize on **`uv`** (`uv.lock` + `uv workspace`) |
| **Lint / Test Tools** | `ruff 0.17.6`, `pytest 8.4.2` (`mypy` absent globally) | Install pinned `ruff`, `mypy`, `pytest`, `pytest-asyncio`, `import-linter` inside `.venv` via `uv` |
| **Docker & Compose** | `Docker 29.9.3`, `Docker Compose v5.7.1` | Supported; **Prerequisite:** Start Docker Desktop Linux engine (`//./pipe/dockerDesktopLinuxEngine` was stopped during initial check) before container verification |

---

## 2. Canonical Repository Layout & Workspace Structure

Aligning `RAG-PRD-001` §11 with `ADR-001` and `RAG-COMP-001`:

```text
groundline/
├── apps/
│   ├── api/                        # FastAPI modular monolith edge, DI wiring, /api/v1/*, /health/*
│   └── dashboard/                  # Placeholder README only until Release 5
├── packages/
│   ├── core/                       # AuthContext, tenancy, RBAC, RLS session UoW, ports, errors, OTel, audit
│   ├── ingestion/                  # Upload validation, SHA-256 dedup, ObjectStoragePort, IngestionJob/Outbox
│   ├── processing/                 # Parsers (PDF/DOCX/TXT/MD/HTML), normalizer, chunkers, sparse tokenizer
│   ├── embeddings/                 # EmbeddingProviderPort, OpenAI/Ollama adapters, dimension validator
│   ├── retrieval/                  # VectorStorePort, SparseRetrieverPort, Qdrant adapter, ACL filter & revalidator
│   ├── reranking/                  # RerankerPort, API & cross-encoder sidecar adapters, fallback policy
│   ├── generation/                 # LLMProviderPort, ContextAssembler, prompt templates, CitationVerifier
│   ├── evaluation/                 # EvaluationDataset/Case/Run, IR & citation metrics, opt-in judge isolation
│   └── sdk-python/                 # Standalone typed sync/async httpx client (zero server-package deps)
├── workers/                        # worker-ingestion & worker-eval entrypoints, XAUTOCLAIM, OutboxRelay, reconcile
├── infrastructure/
│   ├── docker/                     # Dockerfiles (api, worker)
│   ├── postgres/                   # Init SQL (groundline_migrator / groundline_app roles & grants)
│   └── observability/              # OTel Collector, Prometheus, Grafana provisioning configs
├── migrations/                     # Alembic env + versioned SQL/Python migrations (run as groundline_migrator)
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contract/
│   ├── security/
│   └── evaluation/
├── docs/                           # Approved PRD, Architecture Specs, ADRs, Bootstrap Spec
├── scripts/                        # Dev bootstrap, Qdrant index init, benchmark & verification helpers
├── pyproject.toml                  # uv workspace root + ruff, mypy, pytest, import-linter config
├── uv.lock                         # Deterministic dependency lockfile
├── .env.example                    # Non-secret template environment configuration
├── .gitignore
├── LICENSE                         # Apache License 2.0 (per RAG-ARCH-001 §13 OQ-7)
├── README.md                       # Updated from design-only notice (align License section to Apache 2.0)
└── docker-compose.yml              # Profiled Compose stack (ADR-011)
```

> **License Alignment Note:** Remote commit `1ca255e` created `README.md` stating `MIT (no code yet)`, whereas `RAG-ARCH-001` §13 (`OQ-7`, approved `2026-12-25`) selected **Apache License 2.0**. During bootstrap execution, `LICENSE` will be written as Apache 2.0 and `README.md` updated accordingly (unless the Project Owner directs otherwise).

---

## 3. Dependency Policy & Workspace Package Boundaries

Per `RAG-PRD-001` §17 ("No silently introduced dependencies"), every baseline dependency traces directly to an approved ADR:

### 3.1 Approved Core Dependencies

| Category | Packages | Tracing ADR |
|---|---|---|
| **API & Validation** | `fastapi`, `uvicorn[standard]`, `pydantic`, `pydantic-settings`, `python-multipart` | ADR-001 |
| **PostgreSQL & Migrations** | `sqlalchemy[asyncio]`, `asyncpg`, `alembic` | ADR-002, ADR-009 |
| **Vector & Sparse Search** | `qdrant-client` (`opensearch-py` optional extra `[opensearch]`) | ADR-003, ADR-004 |
| **Queue & Cache** | `redis` (`redis.asyncio`) | ADR-005 |
| **Object Storage** | `aioboto3` (or `boto3` async wrapper) for S3/MinIO | ADR-006 |
| **HTTP & Providers** | `httpx` (OpenAI, Anthropic, Ollama/OAI-compat, API rerankers) | ADR-007, ADR-008 |
| **Security & Auth** | `pyjwt[crypto]`, `argon2-cffi` | RAG-SEC-001, ADR-009 |
| **Observability** | `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-instrumentation-fastapi`, `opentelemetry-instrumentation-sqlalchemy`, `opentelemetry-instrumentation-httpx`, `opentelemetry-exporter-otlp`, `structlog` | ADR-010 |
| **Document Parsing (Release 1)** | `pypdf` / `pymupdf`, `python-docx`, `beautifulsoup4` + `lxml`, `markdown-it-py` (evaluated at Release 1 ingestion milestone; kept minimal in bootstrap) | FR-01, FR-02 |
| **Dev & Quality** | `pytest`, `pytest-asyncio`, `pytest-cov`, `ruff`, `mypy`, `import-linter` | NFR-05 |

### 3.2 Enforced Import-Boundary Contracts (`import-linter`)

CI and local checks must enforce `RAG-COMP-001` §1.1:
1. `packages/core` imports **zero** sibling domain packages, `apps/*`, or `workers/*`.
2. Domain packages (`ingestion`, `processing`, `embeddings`, `retrieval`, `reranking`, `generation`, `evaluation`) may import `packages/core` and `Protocol`/DTO contracts only—forbidden from cross-importing another domain package's ORM models or private repositories.
3. `packages/sdk-python` has **zero** imports from any server package (`apps/*`, `workers/*`, `packages/core`, etc.).

---

## 4. Toolchain & Quality Gates (`pyproject.toml`)

- **Formatting & Linting (`ruff`):** Target Python `3.12`, line length `100`, rules `E, F, I, B, UP, S, ASYNC, RUF` (`S` bandit security rules enabled).
- **Static Typing (`mypy --strict`):** Enforced across `apps/api`, `packages/*`, and `workers/`.
- **Test Taxonomy (`pytest`):**
  - `unit`: Pure in-memory/fake-port tests (`0` external containers required).
  - `integration`: Live PostgreSQL, Qdrant, Redis, and MinIO container tests.
  - `contract`: OpenAPI / RFC 9457 / Python SDK schema contract tests.
  - `security`: Non-privileged `groundline_app` RLS isolation, pool reuse, fail-closed auth, ACL truth table, and upload fuzz tests.
  - `evaluation`: Reproducible IR/citation benchmark and evaluation runner tests.

---

## 5. Container & Local Infrastructure Specification (`docker-compose.yml`)

### 5.1 Compose Profiles (`ADR-011`)

| Profile | Services | Purpose |
|---|---|---|
| `core` | `postgres` (16-alpine), `qdrant`, `redis` (7-alpine, `appendonly yes`), `object_storage` (`rustfs/rustfs` S3-compatible), `migrate` (one-shot), `api`, `worker-ingestion`, `worker-eval` | Default local development & integration test stack |
| `observability` | `otel-collector`, `prometheus`, `grafana` | Traces, metrics, and dashboards |
| `local-models` | `ollama`, `reranker-sidecar` | Offline embeddings/LLM/cross-encoder testing |
| `opensearch` | `opensearch` | Optional enterprise lexical adapter testing |

### 5.2 Non-Root OCI Runtime Rules
- `Dockerfile.api` and `Dockerfile.worker` use multi-stage `python:3.12-slim` builds with `uv sync --frozen --no-dev`, running as non-root user `groundline` (`UID 10001`).
- `api` exposes `/health/live` and `/health/ready` (checking PostgreSQL, Qdrant, Redis, MinIO).
- `worker-ingestion` and `worker-eval` handle `SIGTERM` gracefully (draining active unit of work or leaving un-`XACK`ed entries for `XAUTOCLAIM`).

---

## 6. Stateful Service Bootstrap Sequence

1. **PostgreSQL Roles & Permissions (`infrastructure/postgres/init.sql`):**
   - Create `groundline_migrator` (owns schema/tables, runs Alembic DDL migrations).
   - Create `groundline_app` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT`) with `SELECT, INSERT, UPDATE, DELETE` on domain tables and `SELECT, INSERT` only on `audit_events`.
2. **Alembic Migrations (`migrations/`):**
   - Executed via `migrate` job (`alembic upgrade head`) using `groundline_migrator` credentials before `api`/`workers` start.
   - All tenant-scoped tables enable `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` with `AS PERMISSIVE` tenant isolation (`SET LOCAL app.current_tenant_id`) + applicable `AS RESTRICTIVE` policies (`ADR-002`, `ADR-009`, `RAG-ERD-001` §5).
3. **Qdrant Bootstrap (`scripts/init_qdrant.py`):**
   - Idempotently creates dimension-profile collections (e.g., `chunks_1536_cosine` with named `dense` + `sparse` BM25/IDF vectors) and payload indexes: `tenant_id` (`is_tenant=true`), `collection_id`, `document_id`, `document_version_id`, `index_config_id`, `collection_visibility`, `collection_acl_principals`, `visibility`, `acl_principals`, `acl_version`, `status`, and `metadata.*`.
4. **S3-Compatible Storage & Redis Bootstrap:**
   - `migrate` runs `scripts/init_s3.py` (using `boto3`) to idempotently create the private `groundline-documents` bucket against `object_storage` (`rustfs/rustfs`, replacing discontinued `minio/minio` images per `ADR-006`).
   - Workers idempotently initialize Redis Streams consumer groups (`XGROUP CREATE ... 0 MKSTREAM`) for `groundline:ingest`, `groundline:reindex`, `groundline:eval`, and `groundline:dlq`.

---

## 7. Phased Execution Plan After Bootstrap Approval

| Milestone | Scope | Verification Gate |
|---|---|---|
| **M2 — Bootstrap Scaffolding & Env Verification** | Create `pyproject.toml`, `uv.lock`, package skeletons, `Dockerfile`s, `docker-compose.yml`, Postgres role init, Qdrant/MinIO init, `/health/live` + `/health/ready`, and CI lint/type/import-linter checks. | `uv sync --frozen`, `ruff check`, `mypy --strict`, `lint-imports`, Docker Compose `core` stack boots green and `/health/ready` returns `200`. |
| **M3 — Release 1 Core Auth, Tenancy & RLS** | Implement `packages/core` (`Organization`, `Tenant`, `User`, `Role`, `APIKey`, `AuthContext`, RBAC, `AuditEvent`, `UnitOfWork` with `SET LOCAL`, Alembic initial schema + RLS). | Automated `tests/security/` suite passing as `groundline_app` (unset context, cross-tenant isolation, pool reuse, fail-closed auth). |
| **M4 — Release 1 Ingestion, Processing & Dense Retrieval** | Implement `Collection`, `IndexConfiguration`, `Document`/`DocumentVersion` upload -> S3 -> `outbox_events`/Redis Streams -> `worker-ingestion` parsing/chunking/embedding -> Qdrant upsert -> Dense retrieval + Doc ACL `CollectionGate AND DocumentGate` + Python SDK. | End-to-end integration + security ACL truth-table tests + failure/recovery tests (`XAUTOCLAIM`, Redis outage replay, deletion purge). |

---

## 8. Bootstrap Acceptance Criteria (`M2` Done Definition)

Bootstrap (`M2`) is complete only when all checks pass:
1. Repository structure matches Section 2 with zero unauthorized dependencies.
2. `uv sync --frozen` succeeds cleanly on Python `3.12.10`.
3. `ruff check .`, `mypy --strict`, and `lint-imports` pass with `0` errors.
4. `docker compose --profile core up -d` starts `postgres`, `qdrant`, `redis`, `minio`, `migrate`, `api`, `worker-ingestion`, and `worker-eval` with healthy status.
5. `GET /health/live` and `GET /health/ready` return `200 OK` verifying live connectivity to PostgreSQL (as `groundline_app`), Qdrant, Redis, and MinIO.
6. Automated smoke test verifies `groundline_app` lacks `SUPERUSER`/`BYPASSRLS` and fails closed when `app.current_tenant_id` is unset.
7. `pytest` baseline suite (health + boundary + RLS smoke tests) passes without skipped assertions.
