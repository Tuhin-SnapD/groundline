# ADR-004: Sparse and Hybrid Retrieval

- **Status:** Proposed
- **Date:** 2026-12-15
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `ADR-003`
- **Infrastructure Classification:** Required (`Qdrant Native Sparse + RRF`); Optional (`OpenSearch`)

---

## Context

`RAG-PRD-001` FR-04 mandates three retrieval modes:
1. Dense vector retrieval.
2. Sparse keyword retrieval using BM25-compatible search.
3. Hybrid retrieval combining both via Reciprocal Rank Fusion (RRF) or another explicitly configurable fusion strategy, with filters for Tenant, Collection, Document, Metadata, and Authorization scope.

At the same time, Section 7 of the architecture prompt mandates avoiding unnecessary infrastructure unless justified.

## Problem Statement

Should Groundline introduce a separate dedicated lexical search cluster (e.g., OpenSearch) as required infrastructure from Release 2, rely on PostgreSQL Full-Text Search, or leverage Qdrant's native sparse vector BM25/IDF and RRF capabilities with a pluggable `SparseRetrieverPort`?

## Decision Drivers

- **FR-04 / FR-08:** BM25-compatible sparse search, RRF hybrid fusion, and identical tenant/ACL pre-filtering across dense and sparse legs.
- **NFR-01:** Hybrid retrieval P95 < 500 ms.
- **NFR-02:** Atomic consistency between dense and sparse indexes on document updates and deletions.
- **NFR-06:** Minimal local Docker infrastructure footprint without sacrificing enterprise upgrade paths.

## Alternatives Considered

### Option A: Qdrant Native Sparse Vectors (BM25 / IDF) + Built-in RRF as Required Default, Behind `SparseRetrieverPort` with Optional OpenSearch Adapter [PROPOSED]
- Every indexed chunk in Qdrant stores both a named `dense` vector and a named `sparse` BM25/IDF token-weight vector in a single atomic point upsert.
- Hybrid retrieval uses Qdrant's Universal Query API (`query_points` with `prefetch` on `dense` and `sparse`, each carrying identical tenant/ACL pre-filters, fused via `RrfQuery` or application-level configurable weighted fusion).
- `SparseRetrieverPort` and `HybridRetrieverPort` allow plugging in an **OpenSearch** cluster adapter when enterprise deployments require full Lucene analyzers, phrase proximity slop, fuzzy matching, or OpenSearch DLS/FLS.

### Option B: OpenSearch as Mandatory Core Infrastructure Alongside Qdrant
- Require both Qdrant (dense) and OpenSearch (BM25) in every local and production deployment, synchronizing chunk writes/deletes across two search clusters and fusing ranks in Python.

### Option C: PostgreSQL Full-Text Search (`tsvector` + GIN)
- Use Postgres `to_tsvector` / `ts_rank_cd` for sparse retrieval alongside Qdrant for dense retrieval.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: Qdrant Sparse+RRF Default + OpenSearch Port** | Single atomic upsert/delete for dense + sparse vectors (zero dual-index drift!); single network round-trip for hybrid RRF; tenant-scoped `idf` supported in Qdrant; zero JVM cluster needed in Docker Compose; clean OpenSearch adapter path | Qdrant sparse BM25 lacks full Lucene query DSL (wildcards, complex phrase proximity slop, multi-language custom stemmer pipelines) compared to OpenSearch |
| **B: Mandatory Qdrant + OpenSearch** | Best-in-class lexical analyzers and BM25 DSL out of the box | Adds heavy JVM cluster (2–4 GB+ RAM minimum locally) + dual-write consistency bugs + 2x network calls + client-side fusion overhead |
| **C: PostgreSQL `tsvector`** | No extra service | `ts_rank`/`ts_rank_cd` does not compute true corpus-wide BM25 IDF/document-length normalization; mixes full-text I/O with OLTP database; separate network hop and Python RRF required |

## Operational Implications

- **Baseline stack (`core` Compose profile):** Only PostgreSQL, Qdrant, Redis, and MinIO are required—no JVM search cluster overhead for developers or baseline deployments.
- **Enterprise profile (`opensearch` optional):** Enabling `SPARSE_BACKEND=opensearch` routes sparse queries and indexing through `OpenSearchSparseAdapter` with pre-filtered BM25 + configurable fusion in Python or OpenSearch search pipelines.
- Note on Qdrant IDF scoping: Multi-tenant sparse BM25 scoring must avoid global corpus IDF distortion across tenants; Groundline configures tenant-scoped IDF / TF-IDF token weighting strategies and documents exact scoring behavior in diagnostics (`RetrievalRun`).

## Security Implications

- In Option A, dense and sparse `prefetch` sub-queries share the exact same mandatory `tenant_id` and `acl_principals` payload filter, eliminating authorization drift between two separate search engines.
- When the optional OpenSearch adapter is enabled, identical `tenant_id` and `acl_principals` term filters must be enforced on every OpenSearch `bool.filter` clause.

## Cost Implications

- Saves significant RAM/CPU costs in dev, CI, and small-to-medium production clusters by eliminating a dedicated OpenSearch cluster until lexical complexity truly warrants it.

## Proposed Decision

Adopt **Qdrant Native Sparse Vectors (BM25/IDF) + Built-in RRF** as the **Required** Release 2 baseline for sparse and hybrid retrieval, abstracted behind **`SparseRetrieverPort` / `HybridRetrieverPort`** with **OpenSearch** designated as an **Optional** enterprise adapter.

- **Why it fits:** Meets FR-04 (dense, BM25-compatible sparse, RRF), NFR-01 (single-hop hybrid query), NFR-02 (atomic dense+sparse lifecycle), and NFR-06 (lean Docker stack).
- **Why alternatives were rejected/deferred:** Mandatory OpenSearch adds premature JVM and dual-write complexity; PostgreSQL `tsvector` lacks true BM25 IDF semantics and burdens OLTP.
- **Lock-in & Migration Path:** Canonical chunk text is persisted in PostgreSQL. Migrating a tenant or deployment from Qdrant sparse to OpenSearch requires enabling the OpenSearch adapter and running a standard reindex job (`POST /api/v1/indexes/reindex`).

## Consequences

- `packages/processing` must include a deterministic lexical tokenizer/BM25-TF-weight generator compatible with Qdrant sparse vectors (and configurable language stopword/stemming rules).
- Open Question #5 in `RAG-ARCH-001` flags this baseline choice for Project Owner confirmation before Release 2.
