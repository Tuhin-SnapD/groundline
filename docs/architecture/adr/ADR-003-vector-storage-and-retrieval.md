# ADR-003: Vector Storage and Retrieval

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `ADR-002`, `ADR-004`
- **Infrastructure Classification:** Required (`Qdrant`)

---

## Context

Groundline requires low-latency dense vector retrieval (FR-04), strict tenant/collection/document/metadata/authorization filtering during retrieval (FR-04, FR-08), support for multiple embedding models/dimensions and non-disruptive reindexing (FR-03), hybrid search latency P95 < 500 ms (NFR-01), and Docker/container portability (NFR-06).

## Problem Statement

Which vector storage engine and multi-tenant indexing layout should Groundline adopt to deliver high-recall filtered retrieval, clean embedding model migrations, and independent horizontal scalability?

## Decision Drivers

- **FR-04 / FR-08:** Filters (`tenant_id`, `collection_id`, `document_id`, `metadata`, `authorization_scope`) must not degrade recall or leak cross-tenant data.
- **FR-03:** Support multiple embedding models/dimensions and versioned reindexing.
- **NFR-01 / NFR-04:** Sub-500 ms hybrid retrieval P95 and independent retrieval scaling.
- **NFR-06:** Runs cleanly in local Docker Compose and Kubernetes.

## Alternatives Considered

### Option A: Qdrant with Payload-Based Multitenancy (`is_tenant` Index) & Versioned Collections/Namespaces [PROPOSED]
- Dedicated Qdrant cluster accessed exclusively through `VectorStorePort`.
- Shared collections partitioned by `tenant_id` payload index (`is_tenant=True` optimization) for standard tenants, with optional dedicated physical collections per `IndexConfiguration` dimension profile or enterprise-tier isolation.
- Point IDs map 1:1 to PostgreSQL `Chunk.id` (UUID).

### Option B: PostgreSQL `pgvector` (v0.8.0+ Iterative Scans)
- Store vectors in a `chunk_embeddings` Postgres table using HNSW indexes.

### Option C: Per-Tenant Qdrant Collections for Every Tenant
- Create a separate Qdrant collection per tenant/collection pair.

### Option D: Milvus / Weaviate
- Full-featured distributed vector databases.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: Qdrant (Payload Multitenancy)** | Single-stage filtering evaluates ACL/tenant predicates *during* HNSW traversal (no post-filter recall drop); native `is_tenant` index co-locates tenant segments on disk; supports named vectors & sparse vectors in the same point; Apache 2.0; low-footprint Rust binary | Requires maintaining sync with PostgreSQL SoR; fixed vector dimension per named vector slot requires new slot/collection per dimension |
| **B: `pgvector` (v0.8.0+)** | Single database; iterative scans fix basic overfiltering | Mixes HNSW RAM pressure with OLTP Postgres; lacks native sparse BM25 + dense RRF in one engine; `strict_order` iterative scans can still scan up to `max_scan_tuples` under narrow ACL filters |
| **C: Collection-per-Tenant** | Physical index isolation per tenant | Qdrant/HNSW collection metadata & segment overhead degrades rapidly at >1,000 tenants; complicates cross-collection org queries |
| **D: Milvus** | Massive billion-scale sharding | Heavy operational footprint (etcd, MinIO, Pulsar/Kafka dependencies) violates lean local Docker goal (NFR-06) |

## Operational Implications

- Vector dimension profiles are governed by `IndexConfiguration`: Qdrant collections are keyed or named by `(vector_profile / dimension + distance metric)` (e.g., `chunks_1536_cosine`, `chunks_3072_cosine`, `chunks_1024_cosine`) or named vector spaces so incompatible dimensions never collide (FR-03).
- Payload indexes are explicitly created on `tenant_id` (`is_tenant=true`), `collection_id`, `document_id`, `document_version_id`, `index_config_id`, `collection_visibility`, `collection_acl_principals`, `visibility`, `acl_principals`, `acl_version`, and `status` (`"active"` | `"inactive"` | `"deleting"`).
- `is_tenant=true` enables Qdrant's tenant-aware HNSW/storage locality while keeping collection count bounded.
- Enterprise physical isolation tier (dedicated collection per tenant) can be routed transparently via `TenantStorageRouter` without changing API contracts.

### PostgreSQL–Qdrant Consistency & Reconciliation

PostgreSQL is authoritative; Qdrant is derived. Groundline manages cross-store consistency across all lifecycle mutations:
1. **Document Updates:** New `DocumentVersion` points are upserted with their own `document_version_id`. `Document.current_version_id` updates in PostgreSQL *only after* 100% of Qdrant batches succeed. Superseded version points are marked `status = inactive` / deleted asynchronously, and Postgres hydration filters out any point whose `document_version_id != document.current_version_id`.
2. **Document Deletion:** `DELETE` atomically sets `Document.lifecycle_status = deleting` in PostgreSQL (immediately hiding all chunks at hydration), synchronously attempts Qdrant `set_payload(status="deleting")` or point deletion, and enqueues an async purge job (`qdrant_delete` + `s3_delete` + Postgres cleanup).
3. **ACL Changes:** Incrementing `acl_version` in PostgreSQL updates authoritative permissions immediately (blocking unauthorized chunks at Postgres hydration) and enqueues/executes Qdrant payload updates (`acl_principals`, `acl_version`).
4. **Indexing Failures & Partial Writes:** Deterministic `chunk_id` (`uuid5(processing_run_id, chunk_index)`) makes retries idempotent; incomplete runs never promote `current_version_id`.
5. **Index Reconciliation:** A periodic `IndexReconciliationWorker` compares active PostgreSQL `Embedding`/`Chunk` state against Qdrant payloads (`document_version_id`, `acl_version`, `status`) to repair missed deletes or stale ACLs.

## Security Implications

- Every Qdrant search/query MUST pass a server-constructed `Filter` enforcing `tenant_id == ctx.tenant_id`, `status == "active"`, `CollectionGate` (`collection_visibility == "tenant" OR collection_acl_principals IN ctx.principals`), and `DocumentGate` (`visibility == "tenant" OR acl_principals IN ctx.principals`).
- Qdrant pre-filtering is paired with PostgreSQL authorization revalidation during chunk hydration so stale Qdrant payloads cannot leak revoked passages to reranking or LLM context assembly.
- Qdrant network port is strictly internal (never exposed to clients); API authenticates to Qdrant via API key/TLS in production.

## Cost Implications

- Qdrant's Rust runtime and optional quantization/on-disk HNSW segments keep RAM costs predictable; payload partitioning avoids per-tenant idle RAM waste.

## Proposed Decision

Adopt **Qdrant** as Groundline's primary vector store behind `VectorStorePort`, using **payload-based multitenancy (`is_tenant=true` on `tenant_id`)** and dimension-typed index namespaces mapped to `IndexConfiguration`.

- **Why it fits:** Verified support for single-stage HNSW payload filtering, native named dense + sparse vectors, built-in RRF (`query_points` + `prefetch`), tenant-aware storage locality, and lightweight Docker deployment.
- **Why alternatives were rejected/deferred:** `pgvector` couples OLTP/vector scaling and lacks native sparse+dense RRF; collection-per-tenant fails to scale past hundreds of tenants; Milvus is too heavy for baseline Docker Compose.
- **Lock-in & Migration Path:** Only `Chunk.id`, vectors, and filterable payload keys are stored in Qdrant; canonical text and metadata reside in PostgreSQL. Swapping to another vector store requires only implementing `VectorStorePort` and triggering a reindex job from PostgreSQL.

## Consequences

- Must run a collection/payload-index bootstrapper during migrations or config creation.
- Must validate `embedding.dimensions == index_config.dimensions` before upserting to prevent Qdrant schema errors (FR-03).
- When `DocumentVersion` is updated or deleted, old version points must be marked inactive or deleted promptly and verified via reconciliation.
