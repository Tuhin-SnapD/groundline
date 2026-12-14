# ADR-002: Primary Persistence and Database Strategy

- **Status:** Proposed
- **Date:** 2026-12-15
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
- Connection pools are sized separately for `api` pods and `worker` pods; PgBouncer can be introduced seamlessly in production.
- Every tenant-scoped table enables PostgreSQL RLS (`SET LOCAL app.current_tenant_id`).
- Because PostgreSQL holds canonical `Chunk` text and metadata, Qdrant indexes can be completely rebuilt from PostgreSQL + Object Storage during model migrations (FR-03).

## Security Implications

- PostgreSQL RLS provides a mandatory database-level guardrail against cross-tenant data leakage even if an application query misses a `WHERE tenant_id = ?` predicate.
- Application DB role runs without `BYPASSRLS` privilege; administrative/migration roles are isolated.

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
