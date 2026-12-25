# ADR-002: Primary Persistence and Database Strategy

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `RAG-ERD-001`
- **Infrastructure Classification:** Required (`PostgreSQL 16+`)

---

## Context

Groundline manages rich relational state across 25+ domain entities (`Organization`, `Tenant`, `User`, `Role`, `APIKey`, `Collection`, `Document`, `DocumentVersion`, `DocumentSource`, `IngestionJob`, `ProcessingRun`, `Chunk`, `IndexConfiguration`, `RetrievalConfiguration`, `RetrievalRun`, `RetrievedPassage`, `RerankingRun`, `Query`, `Answer`, `Citation`, `EvaluationDataset`, `EvaluationCase`, `EvaluationRun`, `AuditEvent`). It requires ACID consistency for document lifecycles (NFR-02), strong tenant isolation (FR-08, NFR-03), and reproducible configuration snapshots (FR-02, FR-09).

## Problem Statement

Which primary relational database strategy should serve as Groundline's System of Record, and should vector storage be co-located inside it (`pgvector`) or separated into a dedicated vector engine?

## Decision Drivers

- **NFR-02:** Consistent document lifecycle state, idempotent ingestion, recoverable async jobs.
- **FR-08 / NFR-03:** Strong tenant isolation enforced at the data layer.
- **FR-02 / FR-07 / FR-09:** Canonical storage of chunk text, source locations, citations, and reproducible run diagnostics.
- **NFR-04:** Independent scaling of transactional API metadata vs. vector/search workloads.

## Alternatives Considered

### Option A: PostgreSQL 16+ as Relational System of Record + Dedicated Vector Store (Qdrant) [PROPOSED]
- PostgreSQL owns all domain entities, lifecycle state machines, canonical `Chunk` text/source locations, versioned configurations, run diagnostics, and `AuditEvent`s, protected by Row-Level Security (RLS).
- Qdrant serves as the derived, rebuildable vector + sparse search index keyed by canonical `chunk_id`.

### Option B: PostgreSQL + `pgvector` as Unified Database and Vector Store
- Store both relational entities and vector embeddings (HNSW indexes) in PostgreSQL using `pgvector` (v0.8.0+ with iterative index scans).

### Option C: Document Database (MongoDB) + Separate Search Engine
- Store documents/chunks/runs in MongoDB with application-level tenant filtering.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: PostgreSQL SoR + Qdrant** | Clean ACID OLTP separate from high-RAM HNSW memory; native PostgreSQL RLS; Qdrant gives single-stage filtered dense + sparse BM25 + RRF in one call; vector index is rebuildable | Two stateful datastores to operate and keep synchronized via idempotent upserts & reconciliation |
| **B: PostgreSQL + `pgvector`** | Single datastore to back up and query transactionally; v0.8.0 iterative scans (`hnsw.iterative_scan`) improve filtered recall | Couples OLTP transactional IOPS/RAM with large HNSW index RAM footprints; lacks native BM25 sparse+dense RRF universal query API; harder to scale vector search independently (NFR-04) |
| **C: MongoDB** | Flexible schema | Lacks PostgreSQL RLS defense-in-depth, relational integrity across 25+ linked entities, and deviates from PRD direction |

## Operational Implications

- PostgreSQL runs via `asyncpg` + SQLAlchemy 2.0 async with Alembic migrations.
- **Role & Migration Separation:**
  - `groundline_migrator` owns tables/schemas and executes Alembic DDL migrations exclusively in migration jobs (never used by runtime API or worker pools).
  - `groundline_app` is the runtime role used by `apps/api` and `workers/` with `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`, minimal `SELECT/INSERT/UPDATE/DELETE` privileges on domain tables, and `INSERT/SELECT` only on `audit_events` (append-only).
- **Transaction-Scoped Context & Connection Pool Isolation:**
  - Runtime queries execute inside explicit transactions starting with `SET LOCAL app.current_tenant_id = '<uuid>';` (and `SET LOCAL ROLE groundline_app;` if pooled through a proxy). Because `SET LOCAL` is strictly transaction-scoped, PostgreSQL automatically clears the setting at `COMMIT` or `ROLLBACK`.
  - SQLAlchemy connection pools enforce `pool_reset_on_return='rollback'` and are fully compatible with PgBouncer `transaction` pooling mode (which forbids session-level `SET` but cleanly isolates `SET LOCAL`).
- **PostgreSQL–Qdrant Consistency Model:**
  - PostgreSQL is the strict System of Record (SoR); Qdrant is an eventually consistent derived search index.
  - Because PostgreSQL holds canonical `Chunk` text, `Document.current_version_id`, `Document.lifecycle_status`, and `acl_principals`/`acl_version`, retrieval always hydrates and revalidates chunks against PostgreSQL *before* reranking or LLM context assembly. Therefore, Qdrant indexing lag or partial writes cannot expose deleted, superseded, or unauthorized passages.
  - During model migrations (FR-03), Qdrant indexes can be completely rebuilt from PostgreSQL + Object Storage.

## Security Implications

- **Permissive + Restrictive RLS, `FORCE ROW LEVEL SECURITY` & Superuser Limitations:**
  - PostgreSQL RLS requires a `PERMISSIVE` policy (`AS PERMISSIVE`) to permit matching tenant rows (`tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid`); optional `RESTRICTIVE` policies (`AS RESTRICTIVE`) further constrain non-deleted visibility (e.g., `lifecycle_status <> 'deleted'`). Defining only `RESTRICTIVE` policies without a `PERMISSIVE` policy denies 100% of rows.
  - Every tenant-scoped table enables `ENABLE ROW LEVEL SECURITY` **and** `FORCE ROW LEVEL SECURITY` so even table-owner queries cannot accidentally bypass policies—**however**, PostgreSQL superusers and any role granted `BYPASSRLS` still bypass all RLS policies regardless of `FORCE ROW LEVEL SECURITY`. Therefore, runtime connection strings must strictly forbid superuser and `BYPASSRLS` credentials.
  - Cross-tenant and connection-pool isolation is verified by automated tests executing as `groundline_app` (see `ADR-009` and `RAG-SEC-001`).

## Cost Implications

- Separating high-memory vector indexes (Qdrant) from PostgreSQL allows PostgreSQL to stay lean on SSD/IOPS-optimized nodes rather than provisioning expensive high-RAM DB instances solely to keep HNSW graphs resident.

## Proposed Decision

Use **PostgreSQL 16+ exclusively as the Relational System of Record** (with RLS, JSONB for versioned configuration snapshots, and async SQLAlchemy/Alembic), paired with a dedicated vector search engine (ADR-003).

- **Why it fits:** Guarantees ACID lifecycle integrity (NFR-02), RLS defense-in-depth (FR-08), and independent vector scaling (NFR-04).
- **Why alternatives were rejected/deferred:** `pgvector` couples OLTP and vector RAM scaling and lacks native sparse+dense RRF; MongoDB sacrifices relational integrity and RLS.
- **Lock-in & Migration Path:** Standard SQL + SQLAlchemy repository layer; `pgvector` remains easy to support as a future small-footprint `VectorStorePort` adapter for single-node edge deployments if ever desired.

## Consequences

- Must implement deterministic chunk IDs and transactional state transitions so PostgreSQL and Qdrant converge reliably (addressed via idempotent workers and reconciliation sweeps).
- `RetrievalRun` and `RetrievedPassage` diagnostics must be written asynchronously or via batched inserts to avoid slowing retrieval API latency (NFR-01).
