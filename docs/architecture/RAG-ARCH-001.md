# GROUNDLINE
## System Architecture Specification

**Document ID:** RAG-ARCH-001  
**Version:** 0.1.0  
**Status:** Approved — Project Owner Approved (2026-12-25)  
**Authoritative Requirements Baseline:** `docs/product/RAG-PRD-001.md` (v0.1.0, Approved)  
**Repository:** `groundline`  
**Related Specifications:**
- `docs/architecture/RAG-COMP-001.md` (Component Specification)
- `docs/architecture/RAG-ERD-001.md` (Data Architecture & Entity Relationships)
- `docs/architecture/RAG-API-001.md` (API Architecture)
- `docs/architecture/RAG-SEC-001.md` (Security Architecture)
- `docs/architecture/adr/ADR-001` through `ADR-011` (Architecture Decision Records — Status: Accepted)

---

## 1. Executive Architecture Summary

Groundline is an API-first, multi-tenant Enterprise RAG and Knowledge Intelligence Platform designed around four strict architectural imperatives derived from `RAG-PRD-001`:

1. **Retrieval-first & observable:** Ingestion, processing, dense/sparse indexing, hybrid fusion, reranking, grounded generation, citation verification, and evaluation are decoupled into explicit pipeline stages with persisted diagnostics.
2. **Modular monolith with independent worker scaling:** The synchronous control and query plane runs as a modular FastAPI monolith (`apps/api`) organized into domain-isolated Python packages (`packages/*`), while asynchronous I/O- and compute-intensive pipelines (document parsing, chunking, embedding, indexing, reindexing, evaluation runs) execute in horizontally scalable worker processes (`workers/`). Future extraction of dedicated services (e.g., self-hosted reranker or evaluation runner) is preserved through clean port/adapter interfaces without premature microservices complexity.
3. **Pragmatic, lean infrastructure footprint:**
   - **Required Core Infrastructure:** PostgreSQL 16+ (System of Record, ACID lifecycle state, Row-Level Security), Qdrant (single-stage filtered dense + sparse BM25/IDF vector search and RRF hybrid fusion), Redis (Streams consumer groups for background jobs, rate limiting, and short-lived safe caching), and S3-compatible Object Storage (MinIO locally; S3/GCS/compatible in cloud) for immutable raw source documents.
   - **Required Observability Infrastructure:** OpenTelemetry instrumentation (traces, metrics, correlated structured JSON logs) exporting via OTLP to an OpenTelemetry Collector, Prometheus, and Grafana.
   - **Optional / Future Infrastructure:** OpenSearch (pluggable enterprise BM25 adapter if rich lexical DSL/analyzers are required), Apache Kafka in KRaft mode (pluggable event-streaming broker if extreme ingestion throughput or multi-consumer event fan-out justifies the cluster), and dedicated GPU/CPU reranker inference sidecars (e.g., ONNX/TEI cross-encoders).
4. **Security by design & fail-closed isolation:** Tenant context and principal permissions are resolved on every request, enforced at the API boundary, backed by PostgreSQL Row-Level Security (RLS), and injected server-side as mandatory pre-filters into Qdrant prior to ranking and LLM context assembly.

> **Governance Note:** `RAG-ARCH-001` and `ADR-001` through `ADR-011` are **Approved / Accepted** by the Project Owner (`2026-12-25`). Repository scaffolding and Milestone 1 implementation proceed through the Bootstrap Specification (`RAG-BOOT-001`) and environment verification gate.

---

## 2. Architecture Principles

| # | Principle | Architectural Enforcement | PRD Traceability |
|---|---|---|---|
| AP-01 | **Modular Domain Boundaries** | Domain packages under `packages/*` communicate exclusively via explicit Python `Protocol` interfaces and DTOs; no package directly queries another package's internal tables. | Principles 8, 10; NFR-05 |
| AP-02 | **Separation of Pipelines** | Ingestion/processing, retrieval/reranking, generation/citation verification, and evaluation are distinct pipelines with versioned configs and persisted run records. | Principles 1, 2, 6; FR-01–FR-09 |
| AP-03 | **Provider Independence** | Embeddings, LLMs, rerankers, vector stores, sparse retrievers, object stores, and job queues are accessed strictly through ports/adapters. | Principle 4; FR-03, FR-05, FR-06 |
| AP-04 | **Fail-Closed Multi-Tenancy** | Requests missing verified `AuthContext` are rejected immediately; tenant and ACL filters are server-injected in both PostgreSQL (RLS) and Qdrant (payload pre-filters). | Principle 5, 9; FR-08; NFR-03 |
| AP-05 | **Authorization-Aware Retrieval** | Authorization filters execute *during* vector/sparse retrieval before candidate fusion, reranking, or LLM prompt assembly. | Principle 9; FR-04, FR-08 |
| AP-06 | **Versioned & Reproducible State** | `DocumentVersion`, `Chunk` configs, `IndexConfiguration`, `RetrievalConfiguration`, and `EvaluationRun` records bind immutable version identifiers to every artifact. | Principle 6; FR-02, FR-03, FR-09 |
| AP-07 | **Idempotent, Recoverable Async Execution** | Ingestion relies on content hashes (`sha256`), idempotency keys, transactional state transitions in PostgreSQL, and `XACK`/`XAUTOCLAIM` recovery in Redis Streams. | NFR-02; Section 13 |
| AP-08 | **Observable & Debuggable by Default** | Every API call and worker job propagates W3C `traceparent` and `request_id`; retrieval/generation pipelines record per-stage candidates, scores, latencies, and citations. | Principle 7; FR-10 |
| AP-09 | **Lean Required Stack, Clean Extraction Paths** | Avoid unnecessary distributed brokers or duplicate search clusters initially while preserving swap-in interfaces for OpenSearch, Kafka, or dedicated services. | NFR-04, NFR-06 |
| AP-10 | **Evidence-Grounded Output** | Citation verification resolves every citation to a retrieved passage in the current run and flags or rejects unresolvable references; insufficient evidence triggers configurable abstention. | Principle 3; FR-06, FR-07 |

---

## 3. Requirements-to-Architecture Traceability Matrix

| PRD ID | Requirement Summary | Primary Architectural Components | Backing Infrastructure | Supporting ADRs |
|---|---|---|---|---|
| **FR-01** | Multi-format ingestion (PDF, DOCX, TXT, MD, HTML), fingerprinting, dedup, versioning, async status, delete/reindex | `IngestionService`, `FormatValidator`, `DeduplicationGuard`, `worker-ingestion` | PostgreSQL, Object Storage (MinIO/S3), Redis Streams | ADR-001, ADR-002, ADR-005, ADR-006 |
| **FR-02** | Configurable parsing, normalization, chunking (fixed, recursive, structure-aware, semantic), versioned configs | `ParserRegistry`, `TextNormalizer`, `ChunkingEngine`, `ProcessingPipeline` | PostgreSQL, Object Storage, Embedding Providers | ADR-001, ADR-002, ADR-007 |
| **FR-03** | Pluggable embedding providers, dimension validation, batching, retries, model versioning, reindexing | `EmbeddingProviderPort`, `ProviderRegistry`, `BatchEmbedder`, `ReindexOrchestrator` | External/Local Embedding APIs, PostgreSQL, Qdrant | ADR-003, ADR-007 |
| **FR-04** | Dense, sparse (BM25-compatible), and hybrid retrieval (RRF / configurable fusion) with tenant/collection/doc/metadata/ACL filters | `RetrievalEngine`, `DenseRetriever`, `SparseRetriever`, `HybridFusionEngine` | Qdrant (dense + sparse/IDF + RRF); optional OpenSearch adapter | ADR-003, ADR-004 |
| **FR-05** | Provider-independent reranking of initial candidates to top-K with scores, latency, and metadata preservation | `RerankerPort`, `RerankingPipeline`, `CrossEncoderAdapter`, `APIRerankerAdapter` | External Rerank APIs or Local Cross-Encoder Service | ADR-008 |
| **FR-06** | Grounded LLM generation, context assembly, prompt templates, window management, insufficient-evidence behavior, token/latency tracking | `GenerationService`, `ContextAssembler`, `PromptTemplateRegistry`, `LLMProviderPort` | External/Local LLM Providers, PostgreSQL | ADR-007 |
| **FR-07** | Citation verification against retrieved passages (doc ID, version, chunk ID, source location), invalid/missing detection | `CitationExtractor`, `CitationVerifier`, `PassageRegistry` | PostgreSQL (`RetrievalRun`, `RetrievedPassage`, `Citation`) | ADR-001, ADR-002 |
| **FR-08** | Multi-tenancy, org/tenant scoping, API auth, RBAC, audit events, isolation, fail-closed authorization | `AuthMiddleware`, `RBACEvaluator`, `TenantContextManager`, `AuditLogger` | PostgreSQL (RLS + tables), Redis (auth/rate cache), Qdrant (payload filters) | ADR-002, ADR-003, ADR-009 |
| **FR-09** | Reproducible evaluation: retrieval (Recall@K, Precision@K, MRR, nDCG@K), generation (faithfulness, relevance, citation validity, unsupported claims), operational metrics | `EvaluationEngine`, `RetrievalEvaluator`, `GenerationEvaluator`, `worker-eval` | PostgreSQL, Redis Streams, LLM/NLI Judge Providers | ADR-001, ADR-002, ADR-005, ADR-007 |
| **FR-10** | Structured logs, distributed tracing, correlation IDs, pipeline traces, retrieval diagnostics, provider latency, error categorization | `TelemetrySetup`, `StructuredLogger`, `RetrievalDiagnosticsStore` | OpenTelemetry Collector, Prometheus, Grafana, PostgreSQL | ADR-010 |
| **FR-11** | Versioned REST APIs (`/api/v1/*`) across tenants, collections, docs, indexing, search, retrieve, QA, eval, health | `APIRouterV1`, `ProblemDetailsHandler`, `IdempotencyMiddleware` | FastAPI (`apps/api`), Redis, PostgreSQL | ADR-001 |
| **FR-12** | Type-safe Python SDK (`packages/sdk-python`) with retries/auth; future MCP server compatibility | `GroundlineClient` (sync/async), future `MCPAdapter` | REST API (`/api/v1`) | ADR-001 |
| **FR-13** | Administrative Knowledge Management Interface (future dashboard in `apps/dashboard`) | `DashboardApp` consuming `/api/v1/*` admin & diagnostics endpoints | REST API (`/api/v1`) | ADR-001, ADR-011 |
| **NFR-01** | API overhead P95 < 100 ms; hybrid retrieval P95 < 500 ms (benchmarked against reference profile); non-blocking batch ingestion | Async FastAPI, connection pooling, single-stage Qdrant query, Redis Streams workers | FastAPI, asyncpg/SQLAlchemy, Qdrant, Redis | ADR-001, ADR-003, ADR-004, ADR-005 |
| **NFR-02** | Graceful provider degradation, bounded retries, idempotent ingestion, recoverable async jobs, consistent lifecycle state | `RetryPolicy`, `CircuitBreaker`, `OutboxDispatcher`, `JobRecoverySweeper` | PostgreSQL, Redis Streams (`XAUTOCLAIM` + DLQ) | ADR-005, ADR-007, ADR-008 |
| **NFR-03** | Tenant isolation, authN/authZ, secret management, upload validation, auditability, secure defaults | `UploadValidator`, `SecretProvider`, `RLSPolicyEnforcer`, `PromptBoundaryGuard` | PostgreSQL RLS, Secrets Manager/Env, Qdrant filters | ADR-009 |
| **NFR-04** | Independent scaling of API, processing workers, embeddings, retrieval, reranking | Stateless API pods, independent worker pools, Qdrant cluster, external/sidecar inference | Kubernetes HPA / Docker Compose replicas | ADR-001, ADR-011 |
| **NFR-05** | Typed Python, modular boundaries, explicit interfaces, DI, automated tests, docs | Strict `mypy`/`pyright` typing, `Protocol` ports, FastAPI DI container | Python 3.12+, Pytest | ADR-001 |
| **NFR-06** | Local Docker Compose reproducibility & containerized cloud portability | Multi-stage OCI images, Compose profiles, Helm/Kustomize manifests | Docker, Docker Compose, Kubernetes | ADR-011 |

---

## 4. Technology Evaluation Summary

Every technology candidate from `RAG-PRD-001` Section 8 was evaluated against functional needs, operational overhead, scaling profile, lock-in risk, and migration path. Infrastructure is explicitly classified into **Required**, **Optional**, and **Future**.

| Layer | Evaluated Options | Proposed Choice | Classification | Rationale & Rejected/Deferred Alternatives |
|---|---|---|---|---|
| **Backend API** | FastAPI modular monolith vs. microservices | **FastAPI (Python 3.12+) Modular Monolith** (`apps/api`) + async `workers/` | **Required** | Async I/O concurrency, Pydantic v2 validation, native OpenAPI, built-in OTel support. Microservices deferred to avoid premature RPC latency and distributed failure complexity while preserving extraction boundaries (ADR-001). |
| **Primary Database** | PostgreSQL vs. PostgreSQL+pgvector vs. SQLite/MySQL | **PostgreSQL 16+** (System of Record only) | **Required** | ACID transactions for document/version/job state, Row-Level Security (RLS), JSONB for versioned configs. `pgvector` rejected as primary vector index to avoid coupling OLTP memory/I/O with HNSW RAM footprints and lacking unified native sparse+dense RRF (ADR-002). |
| **Vector Store** | Qdrant vs. pgvector 0.8+ vs. Milvus/Weaviate | **Qdrant** (payload-partitioned multitenancy) | **Required** | Single-stage pre-filtering during HNSW traversal, named vectors for zero-downtime reindexing, native payload `is_tenant` indexing, Apache 2.0, lean binary/Docker footprint (ADR-003). |
| **Sparse & Hybrid Retrieval** | Qdrant Sparse (BM25/IDF) vs. OpenSearch vs. PostgreSQL FTS (`tsvector`) | **Qdrant Native Sparse Vectors + Built-in RRF** (default); **OpenSearch** via `SparseRetrieverPort` (optional) | **Required** (Qdrant) / **Optional** (OpenSearch) | Qdrant executes dense + sparse BM25/IDF + RRF in one round-trip with atomic chunk sync and zero extra cluster overhead. Postgres `tsvector` lacks true BM25 IDF normalization. OpenSearch remains a clean adapter option for rich Lucene analyzers/DLS (ADR-004). |
| **Async Messaging / Queue** | Redis Streams vs. Apache Kafka (KRaft) vs. RabbitMQ vs. Celery | **Redis Streams** (`XREADGROUP`/`XACK`/`XAUTOCLAIM` + Postgres job table) | **Required** (Redis) / **Future** (Kafka) | Kafka is **not justified** for initial releases: document ingestion/evaluation are work-queue jobs, not multi-subscriber event streams, and Kafka adds heavy JVM/broker overhead. Redis Streams reuses the already-required Redis instance with Postgres durability; `JobQueuePort` enables future Kafka adoption (ADR-005). |
| **Caching** | Redis vs. In-memory only | **Redis 7+** (selective, tenant-safe caching & rate limiting) | **Required** | Used for rate-limit buckets, short-TTL auth/API-key metadata, config metadata, and tenant-scoped query embedding cache. Raw passages and generated answers are **never** cached cross-request (ADR-005, RAG-SEC-001). |
| **Object Storage** | S3-compatible (MinIO / AWS S3) vs. PostgreSQL BYTEA vs. local FS | **S3-compatible Object Storage** (MinIO locally; S3/GCS in prod) | **Required** | Prevents Postgres bloat on multi-MB PDFs/DOCXs, enables stateless horizontally scaled API/worker pods, supports immutable versioned keys (ADR-006). |
| **Embeddings & LLMs** | Direct SDKs vs. Unified Provider Ports | **Provider-independent `EmbeddingProviderPort` & `LLMProviderPort`** (OpenAI, Anthropic, Ollama/OpenAI-compatible) | **Required** | Prevents vendor lock-in; enforces dimension/model version compatibility checks before indexing or retrieval (ADR-007). |
| **Reranking** | API rerankers vs. self-hosted cross-encoders | **Provider-independent `RerankerPort`** (API adapters + optional self-hosted cross-encoder sidecar) | **Optional** (feature-flagged per pipeline; API or local) | Enables Release 2 reranking without mandatory GPU nodes locally while supporting isolated GPU scaling in production (ADR-008). |
| **Observability** | OpenTelemetry + Prometheus + Grafana vs. proprietary APM | **OpenTelemetry (OTLP) + OTel Collector + Prometheus + Grafana** + Postgres diagnostics | **Required** | Vendor-neutral telemetry standard, FastAPI OTel integration, unified trace/metric correlation plus persistent domain-level retrieval/citation traces (ADR-010). |
| **Deployment** | Docker Compose + Kubernetes vs. bare-metal | **Docker Compose** (local/dev) & **Kubernetes** (production) | **Required** (Compose) / **Future** (K8s) | Satisfies NFR-06 portability and NFR-04 per-workload scaling (ADR-011). |

---

## 5. Logical & Physical Architecture

### 5.1 High-Level System Architecture

```mermaid
flowchart LR
    Clients["Clients (Apps, Python SDK, AI Agents, Future Dashboard)"]
    GW["API Gateway / Ingress (TLS, Rate Limit)"]
    API["apps/api: FastAPI Modular Monolith"]

    subgraph Domain["Domain Packages (packages/*)"]
        Auth["Auth & Tenant Context"]
        Ingest["Ingestion & Processing"]
        Ret["Retrieval & Hybrid Fusion"]
        Rerank["Reranking"]
        Gen["Generation & Citation Verification"]
        Eval["Evaluation Engine"]
    end

    subgraph Async["Async Execution Tier"]
        Streams["Redis Streams (Job Queues + DLQ)"]
        Workers["workers/: Ingestion, Indexing & Eval Workers"]
    end

    subgraph Data["Persistence & Search Tier"]
        PG["PostgreSQL 16+ (SoR + RLS)"]
        Qdrant["Qdrant (Dense + Sparse Vectors + RRF)"]
        S3["S3 / MinIO (Raw Docs & Artifacts)"]
        Redis["Redis (Rate Limits & Safe Cache)"]
        OS["OpenSearch (Optional Enterprise Sparse)"]
    end

    subgraph Providers["Pluggable Model Providers"]
        Emb["Embedding Providers (OpenAI / Local / Ollama)"]
        LLM["LLM Providers (OpenAI / Anthropic / Local)"]
        Rrk["Reranker Providers (API / Cross-Encoder)"]
    end

    subgraph Obs["Observability Tier"]
        OTel["OpenTelemetry Collector"]
        Prom["Prometheus"]
        Graf["Grafana & Trace Backend"]
    end

    Clients --> GW --> API
    API --> Auth
    API --> Ingest
    API --> Ret
    API --> Gen
    API --> Eval

    Ingest --> PG
    Ingest --> S3
    Ingest --> Streams
    Streams --> Workers
    Workers --> PG
    Workers --> S3
    Workers --> Emb
    Workers --> Qdrant
    Workers -.-> OS

    Ret --> Qdrant
    Ret -.-> OS
    Ret --> Emb
    Ret --> Rerank
    Rerank --> Rrk
    Gen --> LLM
    Gen --> PG
    Eval --> PG
    Eval --> Ret
    Eval --> Gen

    Auth --> PG
    Auth --> Redis
    API --> OTel
    Workers --> OTel
    OTel --> Prom --> Graf
```

### 5.2 Service & Package Boundaries

| Module | Owner Package | Primary Responsibility | Direct Data Access |
|---|---|---|---|
| **API Edge** | `apps/api` | HTTP routing (`/api/v1/*`), OpenAPI schemas, auth middleware, correlation IDs, idempotency keys, DI wiring | None directly (delegates to domain services) |
| **Core Kernel** | `packages/core` | `AuthContext`, tenant/RBAC models, domain exceptions, retry/circuit-breaker primitives, OTel context helpers, `AuditEvent` emitter | PostgreSQL (`organizations`, `tenants`, `users`, `roles`, `api_keys`, `audit_events`) |
| **Ingestion** | `packages/ingestion` | Upload validation (MIME, size, magic bytes), SHA-256 fingerprinting, dedup check, `Document`/`DocumentVersion`/`IngestionJob` creation, S3 upload, job dispatch | PostgreSQL (`document_sources`, `documents`, `document_versions`, `ingestion_jobs`), Object Storage |
| **Processing** | `packages/processing` | Format parsers (PDF, DOCX, TXT, MD, HTML), text normalization, structural extraction, chunking strategies (fixed, recursive, structure, semantic), `Chunk` persistence | PostgreSQL (`processing_runs`, `chunks`), Object Storage (read raw bytes) |
| **Embeddings** | `packages/embeddings` | `EmbeddingProviderPort`, provider adapters, dimension/model validation, batching, retry/backoff, token accounting | None (stateless provider gateway + Redis optional query embedding cache) |
| **Retrieval** | `packages/retrieval` | `VectorStorePort`, `SparseRetrieverPort`, Qdrant adapter (dense, sparse BM25/IDF, RRF), optional OpenSearch adapter, mandatory tenant/ACL filter builder, `RetrievalRun` logging | Qdrant, PostgreSQL (`index_configurations`, `retrieval_configurations`, `retrieval_runs`, `retrieved_passages`) |
| **Reranking** | `packages/reranking` | `RerankerPort`, API & cross-encoder adapters, candidate truncation, latency/score capture, graceful fallback | PostgreSQL (`reranking_runs`) |
| **Generation** | `packages/generation` | `LLMProviderPort`, prompt templates, context-window budget manager, insufficient-evidence policies, `CitationExtractor`, `CitationVerifier`, `Answer`/`Citation` persistence | PostgreSQL (`queries`, `answers`, `citations`) |
| **Evaluation** | `packages/evaluation` | `EvaluationDataset`/`Case`/`Run` lifecycle, deterministic IR metrics (Recall@K, Precision@K, MRR, nDCG@K), generation/citation metrics, regression comparison | PostgreSQL (`evaluation_datasets`, `evaluation_cases`, `evaluation_runs`, `evaluation_case_results`) |
| **Python SDK** | `packages/sdk-python` | Typed sync/async HTTP client (`httpx` + Pydantic v2), auth headers, retries, structured errors | None (HTTP client over `/api/v1`) |
| **Workers** | `workers/` | Consumer-group workers: `worker-ingestion` (ingestion, processing, indexing, reindexing, ACL sync, reconciliation) and `worker-eval` (evaluation runs), `XAUTOCLAIM` recovery, DLQ routing, graceful SIGTERM drain | Redis Streams, invokes domain services |

---

## 6. Core Execution Pipelines

### 6.1 Document Ingestion & Processing Pipeline (FR-01, FR-02, FR-03)

1. **Synchronous Upload & Registration (`apps/api` + `packages/ingestion`):**
   - Request passes `AuthMiddleware` (`AuthContext` validated, RBAC `documents:write` checked) and optional `Idempotency-Key` check.
   - `UploadValidator` verifies file extension, MIME type, magic bytes, and tenant size limits before streaming to Object Storage staging/versioned prefix.
   - `SHA-256` fingerprint is computed. If `(tenant_id, collection_id, source_key/document_id)` matches an existing active `DocumentVersion` with identical `sha256` and active `IndexConfiguration`, Groundline returns a deterministic duplicate/no-op response (or creates a new version if content or `IndexConfiguration` changed).
   - Within a single PostgreSQL transaction: `Document` (if new), `DocumentVersion` (`status = pending`), `IngestionJob` (`status = queued`), and an `Outbox` / Redis Stream dispatch record are committed.
   - API returns `202 Accepted` with `job_id`, `document_id`, `version_id`, and status polling URI (satisfying NFR-01 non-blocking batch ingestion).
2. **Asynchronous Worker Processing (`workers/` + `packages/processing` + `packages/embeddings`):**
   - Worker consumes job from Redis Stream (`XREADGROUP`), creates a `ProcessingRun` tied to the pinned `IndexConfiguration` version, transitions `DocumentVersion` to `processing`.
   - Downloads raw bytes from S3/MinIO, invokes format-specific parser (PDF/DOCX/TXT/MD/HTML), extracts structural spans (page numbers, headings, sections, byte/char offsets) and metadata.
   - Normalizes text and executes the configured chunking strategy (`fixed`, `recursive`, `structure_aware`, or `semantic`), stamping every `Chunk` with deterministic UUIDs, `chunk_index`, `source_location` JSON, `content_hash`, and `token_count`.
   - Persists `Chunk` rows into PostgreSQL, then calls `BatchEmbedder` (validating `embedding_model` + `dimensions` against `IndexConfiguration`) and generates sparse BM25/IDF representations.
   - Upserts points into Qdrant (named dense + sparse vectors + canonical payload containing `tenant_id`, `collection_id`, `document_id`, `document_version_id`, `index_config_id`, `collection_visibility`, `collection_acl_principals`, `visibility`, `acl_principals`, `acl_version`, `status = "active"`, and merged `metadata.*` per `RAG-ERD-001` §4.3).
   - Marks `ProcessingRun = succeeded`, `DocumentVersion = indexed`, updates `Document.current_version_id`, supersedes prior version points in Qdrant (status flip or deletion after new version is live so searches never see a gap!), and acknowledges the Redis Stream message (`XACK`).

```mermaid
sequenceDiagram
    autonumber
    actor Client
    participant API as FastAPI API
    participant Auth as Auth & RBAC
    participant S3 as Object Storage (MinIO/S3)
    participant PG as PostgreSQL (SoR)
    participant Queue as Redis Streams
    participant Worker as Processing Worker
    participant Emb as Embedding Provider
    participant Qdrant as Qdrant Index

    Client->>API: POST /api/v1/collections/{id}/documents (multipart + Idempotency-Key)
    API->>Auth: Validate token/API key & permissions
    Auth-->>API: AuthContext (tenant_id, principal_id, roles)
    API->>API: Validate MIME, magic bytes, size & compute SHA-256
    API->>PG: Check idempotency & duplicate fingerprint (RLS scoped)
    API->>S3: Stream raw file to tenant/doc/version key
    API->>PG: Tx: Insert Document, DocumentVersion(pending), IngestionJob(queued)
    API->>Queue: XADD groundline:ingest (job_id, tenant_id, traceparent)
    API-->>Client: 202 Accepted (document_id, version_id, job_id)

    Worker->>Queue: XREADGROUP (consume job)
    Worker->>PG: Claim job & create ProcessingRun(running)
    Worker->>S3: Fetch raw file stream
    Worker->>Worker: Parse, normalize & chunk per IndexConfiguration
    Worker->>PG: Persist Chunk rows + source locations
    Worker->>Emb: Batch embed chunks (validate model + dimensions)
    Emb-->>Worker: Dense vectors (+ token/latency telemetry)
    Worker->>Worker: Compute sparse lexical vectors (BM25/IDF tokens)
    Worker->>Qdrant: Upsert points (dense + sparse + tenant/ACL payload)
    Worker->>PG: Tx: Mark ProcessingRun(succeeded), Version(indexed), update current_version
    Worker->>Qdrant: Deactivate/delete superseded DocumentVersion points
    Worker->>Queue: XACK job_id
```

### 6.2 Retrieval & Reranking Pipeline (FR-04, FR-05)

1. **Authorization & Filter Construction:** `AuthContext` resolves `tenant_id`, `roles`, and `principals`. `RetrievalFilterBuilder` constructs an immutable server-side filter requiring `tenant_id == auth.tenant_id`, `status == "active"`, `collection_id` within authorized collections, `CollectionGate` (`collection_visibility == "tenant"` OR `collection_acl_principals IN auth.principals`), and `DocumentGate` (`visibility == "tenant"` OR `acl_principals IN auth.principals`). User-supplied `filters.metadata` are isolated under `metadata.*`, `AND`-combined inside a nested clause, and **cannot** override security predicates.
2. **Candidate Retrieval (Dense / Sparse / Hybrid):**
   - **Dense mode:** Query embedded via `IndexConfiguration.embedding_model` -> Qdrant vector query with pre-filter (`top_n` candidates).
   - **Sparse mode:** Query tokenized into sparse BM25/IDF vector -> Qdrant sparse query (with tenant-scoped IDF where configured) and pre-filter (`top_n` candidates).
   - **Hybrid mode:** Qdrant `query_points` executes dense and sparse `prefetch` sub-requests—each carrying the **exact same mandatory tenant/ACL pre-filter**—and fuses ranks via Reciprocal Rank Fusion (`RRF`, configurable `k` parameter) or configurable weighted fusion.
3. **Hydration, Consistency Guard & Reranking:**
   - Canonical passage text and authoritative metadata (`document_id`, `document_version_id`, `chunk_id`, `source_location`) are hydrated from PostgreSQL by `chunk_id`. During hydration, `ChunkAuthorizationRevalidator` checks authoritative PostgreSQL state: `Document.lifecycle_status == 'active'`, `chunk.document_version_id == Document.current_version_id`, and `ctx.principals` satisfies the current `Document`/`Collection` ACL. Any stale, superseded, deleted, or revoked passage returned due to Qdrant async lag is dropped **before** reranking or LLM prompt assembly and flagged for index reconciliation.
   - If reranking is enabled in `RetrievalConfiguration`, `RerankingPipeline` sends `(query, candidate_passages)` to the configured `RerankerPort` adapter (`top_n` -> `top_k`), recording `RerankingRun` scores, model version, and latency. If the reranker fails or times out, policy governs either **graceful fallback** to fused retrieval scores (`degraded=true`) or error return.
4. **Diagnostics Persistence:** `RetrievalRun` and ordered `RetrievedPassage` records (dense rank/score, sparse rank/score, fused score, rerank score, latency breakdown) are stored in PostgreSQL for observability (FR-10) and downstream citation verification (FR-07).

```mermaid
sequenceDiagram
    autonumber
    actor Client
    participant API as FastAPI API
    participant Auth as Auth & RBAC
    participant Ret as Retrieval Engine
    participant Cache as Redis (Safe Cache)
    participant Emb as Embedding Provider
    participant Qdrant as Qdrant (Hybrid + RRF)
    participant PG as PostgreSQL (SoR)
    participant Rrk as Reranker Provider

    Client->>API: POST /api/v1/retrieve (query, mode=hybrid, filters, top_k)
    API->>Auth: Verify AuthContext & collection read permission
    Auth-->>API: AuthContext (tenant_id, principals)
    API->>Ret: Execute RetrievalRequest(auth_ctx, config_id)
    Ret->>Ret: Build mandatory tenant + ACL pre-filter (fail-closed)
    Ret->>Cache: Lookup tenant-scoped query embedding (optional)
    alt Cache Miss
        Ret->>Emb: Embed query using IndexConfiguration model
        Emb-->>Ret: Query dense vector
        Ret->>Cache: Store embedding with short TTL
    end
    Ret->>Ret: Tokenize query for sparse BM25 vector
    Ret->>Qdrant: query_points(prefetch=[dense+filter, sparse+filter], query=RRF)
    Qdrant-->>Ret: Top-N fused candidate chunk_ids + scores
    Ret->>PG: Hydrate Chunks & verify active status/ACL (RLS scoped)
    alt Reranking Enabled
        Ret->>Rrk: Score Top-N candidates -> Top-K
        alt Reranker Succeeds
            Rrk-->>Ret: Reranked scores + model latency
        else Reranker Timeout / Error
            Ret->>Ret: Apply fallback policy (keep fused order, mark degraded=true)
        end
    end
    Ret->>PG: Persist RetrievalRun, RetrievedPassages & RerankingRun
    Ret-->>API: Ranked passages + diagnostics (run_id)
    API-->>Client: 200 OK (passages, scores, retrieval_run_id)
```

### 6.3 Grounded Answer Generation & Citation Verification Pipeline (FR-06, FR-07)

1. **Retrieval Execution:** Executes Section 6.2 to produce authorized, ranked `RetrievedPassage` objects linked to a `RetrievalRun`.
2. **Insufficient Evidence Gate:** If zero passages pass the configured minimum relevance/similarity threshold or candidate pool is empty, `GenerationService` applies the tenant/pipeline's configured `insufficient_evidence_policy` (`abstain_explicitly` default, `return_partial_with_disclaimer`, or `http_422_insufficient_context`) without invoking hallucination-prone unconstrained generation.
3. **Context Assembly & Prompt Boundaries:** `ContextAssembler` packs passages in rank order up to the model's context budget (`max_context_tokens`), wrapping each passage in explicit structural delimiters with `[cite:<chunk_id>]` tags and system instructions separating trusted prompt rules from untrusted retrieved document text (prompt-injection mitigation).
4. **LLM Generation:** `LLMProviderPort` invokes the configured LLM provider with timeout, bounded retry, and token/latency capture.
5. **Citation Attribution & Verification (`FR-07`):**
   - `CitationExtractor` parses citation markers from the model output.
   - `CitationVerifier` validates every citation strictly against the `RetrievalRun`'s `RetrievedPassage` set and PostgreSQL `Chunk` records:
     - Checks for unknown `chunk_id` / `document_id`.
     - Rejects references to non-retrieved passages (even if they exist in the database!).
     - Validates `document_version_id` and `source_location` bounds.
     - Detects missing citations on factual response modes (configurable `strict_citation_mode`: reject/strip/flag unverified statements).
   - Persists `Query`, `Answer`, and verified `Citation` rows (with validation status) to PostgreSQL.
   - Note per PRD FR-07: Structural/evidence citation resolution is enforced at query time; semantic claim-level entailment scoring is evaluated asynchronously or on-demand via the Evaluation Framework (FR-09).

```mermaid
sequenceDiagram
    autonumber
    actor Client
    participant API as FastAPI API
    participant Ret as Retrieval & Rerank
    participant Ctx as Context Assembler
    participant LLM as LLM Provider
    participant Ver as Citation Verifier
    participant PG as PostgreSQL (SoR)

    Client->>API: POST /api/v1/qa (query, retrieval_cfg, generation_cfg)
    API->>Ret: Retrieve & rerank authorized passages
    Ret-->>API: RetrievalRun (passages[], run_id)

    alt Insufficient Evidence (no passages >= threshold)
        API->>PG: Persist Query + Abstention Answer (evidence_status=insufficient)
        API-->>Client: 200 OK (abstention message, citations=[], status=insufficient_evidence)
    else Sufficient Evidence
        API->>Ctx: Pack passages within token budget + untrusted-data boundaries
        Ctx-->>API: Assembled prompt + allowed citation map
        API->>LLM: Generate grounded response (with timeout & retry)
        LLM-->>API: Raw answer text + token usage + latency
        API->>Ver: Verify all citations against RetrievalRun passages
        Ver->>Ver: Check known chunk_id, retrieved-set membership, version & source location
        alt Strict Mode & Unresolvable Citation Found
            API->>PG: Persist Query + failed/remediated Answer + Citation audit
            API-->>Client: 200 OK (remediated/abstained answer + verification warnings) or 502/422 per policy
        else Citations Validated
            API->>PG: Persist Query, Answer, and verified Citation rows
            API-->>Client: 200 OK (answer, citations[], retrieval_run_id, usage)
        end
    end
```

### 6.4 Evaluation Pipeline (FR-09)

Evaluation runs reproducibly against an immutable, checksummed `EvaluationDataset` version containing `EvaluationCase` items (query, expected relevant `document_id`/`chunk_id` ground truth, optional graded relevance scores `0..3`, `expects_abstention` flag, and optional reference answer):

1. **Reproducible Run Pinning:** Triggered via `POST /api/v1/evaluations/runs`, pinning `(dataset_id, dataset_version, dataset_checksum, index_config_id, retrieval_config_id, generation_config, judge_config, baseline_run_id | None)`.
2. **Deterministic vs. Judge-Based Metric Separation:** `worker-eval` executes each case through `RetrievalEngine` (and optionally `GenerationService`), strictly separating:
   - **Deterministic Retrieval Metrics:** `Recall@K`, `Precision@K`, `MRR`, `nDCG@K` (computed purely from retrieved chunk/doc IDs vs. ground-truth judgments).
   - **Deterministic Citation & Operational Metrics:** `Citation Validity Rate`, `Retrieval/Reranking/Generation P50/P95 Latency`, `Token Consumption`, error counts.
   - **Model-Evaluated Generation Metrics:** `Faithfulness`, `Answer Relevance`, `Context Relevance`, `Unsupported-Claim Rate`.
3. **LLM-as-Judge Isolation & Opt-In Policy:** External LLM-as-judge providers are strictly **opt-in** (`external_judge_opt_in = false` default). By default, evaluation runs execute deterministic retrieval/citation metrics or local/self-hosted judge models (`Ollama`/local NLI) with zero external tenant data egress. Invoking an external judge without explicit opt-in and tenant provider approval fails closed (`403`/`422`).
4. **Baseline Comparison, Regression Detection & Human Review:** `EvaluationRun` outputs can be compared against a `baseline_run_id` using configurable `RegressionThresholds` (e.g., max allowed delta on `nDCG@10` or `citation_validity_rate`) to flag CI/release regressions. `evaluation_case_results` also support optional human review annotations (`reviewer_id`, `verdict`, `notes`, `calibrated_score`) for judge calibration and failure triage.

```mermaid
flowchart LR
    Trigger["POST /api/v1/evaluations/runs"] --> CreateRun["Persist EvaluationRun (queued, pinned dataset & config versions)"]
    CreateRun --> Stream["Redis Stream: groundline:eval"]
    Stream --> EvalWorker["Evaluation Worker"]
    EvalWorker --> LoadCases["Load EvaluationCases (Postgres)"]
    LoadCases --> RunRet["Execute Retrieval Pipeline (per case)"]
    RunRet --> IRMetrics["Compute Recall@K, Precision@K, MRR, nDCG@K"]
    RunRet --> OptGen{"Generation Eval Enabled?"}
    OptGen -->|No| Agg["Aggregate Metrics & Latency"]
    OptGen -->|Yes| RunGen["Execute Generation + Citation Verifier"]
    RunGen --> CitMetrics["Compute Citation Validity"]
    RunGen --> Judge["LLM/NLI Judge: Faithfulness, Relevance, Unsupported Claims"]
    CitMetrics --> Agg
    Judge --> Agg
    IRMetrics --> Agg
    Agg --> Persist["Persist EvaluationCaseResults + Run Summary (Postgres)"]
```

---

## 7. Multi-Tenancy & Authorization Flow (FR-08, NFR-03)

Groundline enforces **fail-closed defense-in-depth** across four layers, with **document-level authorization security primitives active from Release 1** (distinguished from the administrative web dashboard UI scheduled in Release 5):

1. **Identity & Credential Verification (`AuthMiddleware`):** Accepts OIDC/JWT Bearer tokens (`User`) or scoped hashed `APIKey` (`X-API-Key` / `Authorization: Bearer glk_...`). Missing, expired, revoked, or malformed credentials terminate immediately with `401 Unauthorized`.
2. **Tenant, Principal & ACL Inheritance Context (`AuthContext`):** Resolves `tenant_id`, `organization_id`, `roles`, and `principals` (`user:<uuid>`, `role:<name>`, `api_key:<uuid>`, `tenant:<uuid>`). If `X-Tenant-ID` header is provided and conflicts with the credential's bound tenant, the request fails closed (`403 Forbidden`). Collections and Documents support `visibility` (`tenant` | `restricted`), `inherit_collection_acl`, `acl_principals`, and `acl_version`.
3. **Database Enforcement (PostgreSQL RLS):** Every DB session acquired for a tenant request executes `SET LOCAL app.current_tenant_id = '<uuid>'` inside an explicit transaction using the non-privileged `groundline_app` role (`NOSUPERUSER NOBYPASSRLS`, separate from `groundline_migrator`). `FORCE ROW LEVEL SECURITY` guarantees zero cross-tenant reads/writes even across pooled connections.
4. **Search Engine Enforcement + Postgres Hydration Revalidation:** `RetrievalFilterBuilder` unconditionally injects `tenant_id` and `acl_principals` conditions into every Qdrant query and every hybrid `prefetch` block before scoring; PostgreSQL hydration revalidates current ACLs and `current_version_id` before any passage reaches reranking or LLM generation.

```mermaid
flowchart TD
    Req["Incoming Request"] --> Cred{"Valid JWT or API Key?"}
    Cred -->|No / Missing / Revoked| R401["401 Unauthorized (Fail Closed)"]
    Cred -->|Yes| TenantCheck{"Tenant Active & Matches Scope?"}
    TenantCheck -->|No / Mismatch| R403["403 Forbidden (Audit Event)"]
    TenantCheck -->|Yes| RBAC{"Role Permits Action?"}
    RBAC -->|No| R403
    RBAC -->|Yes| Ctx["Create Immutable AuthContext"]
    Ctx --> DB["Postgres Tx: SET LOCAL app.current_tenant_id + RLS"]
    Ctx --> Vec["Qdrant: Mandatory Pre-Filter (tenant_id + acl_principals)"]
    DB --> Exec["Execute Pipeline"]
    Vec --> Exec
```

---

## 8. Reliability, Failure Handling & Recovery Strategy (NFR-02, Section 13)

Every failure scenario from PRD Section 13 has a deterministic, observable handling path:

| Failure Scenario | Mitigation & Recovery Strategy |
|---|---|
| **Corrupted / unsupported document** | `UploadValidator` rejects bad MIME/magic bytes synchronously (`400`/`415`). Parser failures transition `DocumentVersion` to `failed` with structured `error_code` + `error_detail` (no silent failures) and skip retry on permanent format errors. |
| **Duplicate uploads** | SHA-256 + `(tenant_id, collection_id, source_key)` uniqueness + `Idempotency-Key` header prevents duplicate processing runs. |
| **Partial ingestion failures** | Chunk persistence and Qdrant upserts are idempotent (`chunk_id` deterministic per `(version_id, chunk_index)`). Retries re-upsert cleanly without duplicating vectors. |
| **Embedding / LLM / Reranker outages & timeouts** | Bounded retries (`max_attempts`, exponential backoff + jitter) on transient 429/5xx/timeouts + per-provider circuit breakers. Reranker supports configurable fallback to fused scores (`degraded=true`). Ingestion jobs hit DLQ after max retries for operator replay. |
| **Vector / Sparse index unavailability** | Health probes report `degraded`/`unhealthy`. Retrieval fails explicitly with `503 Service Unavailable` (`Retry-After`); ingestion jobs remain queued or retry via `XAUTOCLAIM` without losing source bytes in S3 or metadata in Postgres. |
| **Redis unavailability** | Auth/metadata cache bypasses gracefully to PostgreSQL. Rate limiter falls back to fail-open/local-burst or strict mode per security config. New async job dispatches fall back to Postgres `outbox_events` polling sweeper so no `202 Accepted` job is lost! |
| **Worker crash mid-processing** | Redis Streams Pending Entries List (PEL) retains un-`XACK`ed messages; healthy workers periodically run `XAUTOCLAIM` (after idle timeout) to reclaim and resume idempotently. |
| **Concurrent document updates** | PostgreSQL row locking / optimistic `version_number` increments serialize version creation; vector index points carry `document_version_id` so new versions index cleanly before old version points are deactivated. |
| **Reindexing failures** | Reindexing targets a new `IndexConfiguration` namespace/alias (`shadow` state); live traffic stays on the active `IndexConfiguration` until 100% of active documents succeed and cutover occurs atomically. |

```mermaid
flowchart TD
    Job["Job Enqueued (Postgres Outbox + Redis Stream)"] --> Consume["Worker XREADGROUP"]
    Consume --> Run["Execute Idempotent Step"]
    Run -->|Success| Commit["Commit State in Postgres + XACK"]
    Run -->|Permanent Error: Corrupt File / Bad Config| FailPerm["Mark Job/Version Failed + Error Code + XACK + Audit"]
    Run -->|Transient Error: 429 / Timeout / Provider Down| RetryCheck{"Attempts < Max?"}
    RetryCheck -->|Yes| Backoff["Schedule Exponential Backoff + Jitter"]
    Backoff --> Consume
    RetryCheck -->|No| DLQ["Route to Dead-Letter Stream (groundline:dlq) + Mark Failed + Alert"]
    Consume -->|Worker Crash Before XACK| Stale["Idle > Visibility Timeout in PEL"]
    Stale --> Reclaim["Healthy Worker XAUTOCLAIM Reclaims Job"]
    Reclaim --> Run
```

### 8.1 PostgreSQL–Qdrant Consistency Model & Failure Sequences

PostgreSQL is the authoritative System of Record (SoR); Qdrant is an eventually consistent derived search index. Groundline prevents stale, deleted, superseded, or unauthorized passages from ever reaching reranking or LLM context assembly via a **Synchronous SoR Gate + Asynchronous Convergence + Periodic Reconciliation** model:

| Mutation / Failure | PostgreSQL (SoR) Action | Qdrant (Derived Index) Action | Read-Path Guard (Prevents Leakage) |
|---|---|---|---|
| **Document Deletion** | Atomic `lifecycle_status = deleting` + `deleted_at` | Best-effort sync hide (`status=deleting`) + async point delete | Hydration drops any chunk whose document is `deleting`/`deleted` |
| **Document Update** | New `DocumentVersion` stays `processing`; `current_version_id` updates only after 100% of chunks upsert | New points carry new `document_version_id`; old version points deleted asynchronously after cutover | Hydration requires `chunk.document_version_id == document.current_version_id` |
| **ACL Change / Revocation** | Sync update of `acl_principals` + `acl_version + 1` | Sync best-effort `set_payload` + async `acl_sync` retry job | Hydration revalidates `ctx.principals` against authoritative Postgres ACLs |
| **Indexing Failure / Partial Write** | `ProcessingRun = failed`; `DocumentVersion` never promoted to `current_version_id` | Partial points share unpromoted `document_version_id` | Unpromoted versions are invisible to hydration and cleaned by reconciliation |
| **Reindexing** | New `IndexConfiguration` builds shadow run; `Collection.active_index_config_id` swaps atomically | Shadow `vector_namespace` populated before cutover | Live traffic queries old namespace until atomic swap succeeds |
| **Index Reconciliation** | Periodic `worker-ingestion` reconciliation task scans active vs. deleted/superseded metadata | Deletes orphaned points and repairs `acl_version` mismatches | Guarantees bounded convergence even after transient Qdrant outages |

```mermaid
sequenceDiagram
    autonumber
    actor Admin
    actor User
    participant API as FastAPI API
    participant PG as PostgreSQL (SoR)
    participant Qdrant as Qdrant Index
    participant Queue as Redis Streams
    participant LLM as Rerank / LLM

    Admin->>API: PATCH /documents/{id}/permissions (revoke User access)
    API->>PG: Tx: Update acl_principals & increment acl_version
    API->>Qdrant: Best-effort set_payload(acl_principals, acl_version)
    Note over API,Qdrant: Suppose Qdrant update times out transiently
    API->>Queue: Enqueue acl_sync fallback job
    API-->>Admin: 200 OK (revocation active immediately in SoR)

    User->>API: POST /api/v1/qa (query matching document)
    API->>Qdrant: query_points (stale Qdrant payload still permits User)
    Qdrant-->>API: Returns candidate chunk_id (stale ACL)
    API->>PG: Hydrate chunk & revalidate Document/Collection ACL (RLS scoped)
    PG-->>API: Access denied for User -> drop candidate passage
    API->>LLM: Context contains zero revoked passages (abstains if empty)
    API-->>User: 200 OK (no unauthorized content leaked)
```

```mermaid
sequenceDiagram
    autonumber
    participant Worker as Processing Worker
    participant PG as PostgreSQL (SoR)
    participant Qdrant as Qdrant Index
    participant Queue as Redis Streams
    participant Reconcile as Reconciliation Worker

    Worker->>PG: Persist Chunks for DocumentVersion v2 (status=processing)
    Worker->>Qdrant: Upsert batch 1 of 3 (document_version_id=v2)
    Qdrant-->>Worker: OK
    Worker->>Qdrant: Upsert batch 2 of 3 (timeout / partial write failure)
    Qdrant-->>Worker: Error 504 Timeout
    Worker->>PG: Document.current_version_id remains v1 (v2 not promoted)
    Note over PG,Qdrant: Concurrent queries continue serving v1; partial v2 chunks ignored by hydration
    Worker->>Queue: Retry with backoff (no XACK until all batches + Postgres commit)
    alt Max Retries Exceeded
        Worker->>PG: Mark ProcessingRun=failed, DocumentVersion=failed
        Worker->>Queue: Route to groundline:dlq + XACK
        Reconcile->>Qdrant: Sweep unpromoted failed v2 points
    end
```

### 8.2 Approved NFR-01 Performance & Retrieval Benchmark Profile (Targets Only — Not Yet Measured)

All figures below are **Project Owner-Approved Engineering Targets** for post-implementation verification (zero results invented):

- **Reference Corpus & Tenant Skew:** `25,000` documents (`40%` PDF, `25%` DOCX, `20%` MD, `10%` HTML, `5%` TXT) -> `500,000` chunks (`~400` tokens average, `1536`-dim dense + sparse BM25/IDF vectors) across `10` tenants with deliberate skew (`1` heavy tenant holding `40%` / `200,000` chunks; `9` tenants sharing `300,000` chunks) and three ACL selectivity bands (`1%`, `10%`, `100%`).
- **Dataset Generation & Reproducibility:** Deterministic seeded synthetic corpus generator + pinned `dataset_checksum`, `IndexConfiguration`, `RetrievalConfiguration`, git SHA, and container resource limits (`8 vCPU / 32 GB RAM` single-node reference host).
- **Run Protocol & Pass Rule:** `3 min` warm-up followed by `10 min` steady-state measurement per concurrency tier (`25 QPS`, `50 QPS`), executed across **`3` independent runs** on reset snapshots. **Every one of the `3` runs must individually pass** all latency and error-rate gates (no pass-by-average).
- **Workload & Metric Separation:**
  - *Retrieval-Only Latency:* Measures API auth/RBAC/RLS + Qdrant search/RRF + Postgres hydration/ACL revalidation (`P95 < 100 ms` API overhead; `P95 < 500 ms` hybrid retrieval).
  - *Embedding Provider Latency:* Measured and reported separately (`embedding_provider_latency_ms` P50/P95/P99) using both a deterministic local/cached baseline and a live provider profile.
  - *End-to-End QA / Rerank Latency:* Measures full pipeline including `RerankerPort` and `LLMProviderPort` spans separately.
  - *Concurrent Ingestion + Query:* Runs `25 QPS` / `50 QPS` retrieval concurrently with `5 docs/sec` streaming uploads + `worker-ingestion` indexing to verify non-blocking NFR-01 behavior.
- **5-System Retrieval Benchmark (`ADR-004`):** Evaluates Dense-only, Sparse-only, Hybrid (RRF), Hybrid+Reranking, and OpenSearch BM25 on the **identical corpus and relevance judgments** using aggregate improvement targets (`Hybrid >= max(Dense, Sparse)` on `nDCG@10`/`Recall@20`) and per-category non-regression thresholds (`<= 3%` `nDCG@10` tolerance vs. best single-mode baseline; Hybrid is not required to win every individual category).

---

## 9. Deployment Topology & Scalability Strategy (NFR-04, NFR-06)

- **Local / Development (`Docker Compose`):** Single `docker-compose.yml` with explicit profiles:
  - `core`: `api`, `worker-ingestion`, `worker-eval`, `postgres`, `qdrant`, `redis`, `minio` (+ `minio-init` bucket setup).
  - `observability`: `otel-collector`, `prometheus`, `grafana`.
  - `local-models` (optional): `ollama`, `reranker-sidecar`.
  - `opensearch` (optional): `opensearch` lexical search node.
- **Production (`Kubernetes`):** Stateless `api` Deployment (HPA on CPU/RPS/latency), specialized worker Deployments (`worker-ingestion`, `worker-eval` with KEDA/HPA on Redis Stream lag), managed or stateful PostgreSQL (Primary + Read Replica), distributed Qdrant cluster (sharded collections + replication), Redis Sentinel/Cluster, S3/Cloud Object Storage, and optional GPU node pool for self-hosted reranker/embedding inference.

```mermaid
flowchart TB
    subgraph Edge["Ingress / Edge"]
        LB["Load Balancer / Ingress Controller (TLS)"]
    end

    subgraph Compute["Stateless & Worker Compute (Independent Scaling)"]
        API["API Pods: apps/api (FastAPI, HPA)"]
        WIng["Ingestion Workers (HPA / Stream Lag)"]
        WEval["Evaluation Workers (HPA / Stream Lag)"]
        RrkSvc["Optional Reranker Inference Pods (CPU/GPU)"]
    end

    subgraph Storage["Stateful Data & Messaging Tier"]
        PG["PostgreSQL (Primary + Standby)"]
        Qdrant["Qdrant Cluster (Dense + Sparse + RRF)"]
        Redis["Redis (Streams + Cache + Rate Limit)"]
        S3["S3-Compatible Object Storage"]
    end

    subgraph Observability["Telemetry & Monitoring"]
        OTel["OTel Collector"]
        Prom["Prometheus"]
        Graf["Grafana"]
    end

    LB --> API
    API --> PG
    API --> Qdrant
    API --> Redis
    API --> S3
    API -.-> RrkSvc

    WIng --> Redis
    WIng --> PG
    WIng --> S3
    WIng --> Qdrant
    WEval --> Redis
    WEval --> PG
    WEval --> Qdrant

    API --> OTel
    WIng --> OTel
    WEval --> OTel
    OTel --> Prom --> Graf
```

---

## 10. Observability Architecture (FR-10)

1. **Correlation & Distributed Tracing:** Every HTTP request receives/propagates `X-Request-ID` and W3C `traceparent` via OpenTelemetry FastAPI instrumentation. Async jobs carry `traceparent` inside Redis Stream message headers so a single distributed trace spans `POST /documents` -> `Redis Stream` -> `ProcessingWorker` -> `BatchEmbedder` -> `Qdrant upsert`.
2. **Structured Logging:** JSON logs (`structlog` / Python `logging` JSON formatter) include `timestamp`, `level`, `service`, `trace_id`, `span_id`, `request_id`, `tenant_id` (never PII/secrets), `operation`, `duration_ms`, and `error_category`.
3. **Metrics (Prometheus via OTel Collector):**
   - API HTTP latency histograms (overhead excluding provider calls vs. total), status codes.
   - Retrieval/reranking/generation latency histograms, token usage counters (`prompt_tokens`, `completion_tokens`), provider error rates by category (`timeout`, `rate_limit`, `auth`, `unavailable`).
   - Ingestion throughput, queue depth (`XLEN` / pending PEL count), job failure & DLQ counts.
4. **Domain Diagnostics (PostgreSQL):** Every `RetrievalRun`, `RerankingRun`, `Answer`, and `Citation` persists exact pipeline inputs, config version IDs, candidate scores, and citation verification outcomes so operators can audit *why* an answer was produced without relying on ephemeral logs.

---

## 11. Security Architecture Overview

Detailed in `docs/architecture/RAG-SEC-001.md`. Core architectural guarantees:
- **Fail-closed auth:** No anonymous tenant/collection access; OIDC/JWT + hashed prefix-indexed API keys (`glk_...`).
- **Two-tier tenant isolation:** PostgreSQL RLS + mandatory Qdrant server-side pre-filtering.
- **Upload safety:** Strict MIME/magic-byte validation, size quotas, randomized/scoped object keys, never executing uploaded files.
- **Prompt injection defense-in-depth:** Structural data/instruction delimiting in `ContextAssembler`, strict citation verification against retrieved passage IDs, and no privileged tool execution from retrieved document content.
- **Immutable audit trail:** `AuditEvent` log for auth failures, key lifecycle, document/collection CRUD, permission changes, and deletion operations.

---

## 12. Architectural Risks & Mitigations

| Risk | Impact | Likelihood | Mitigation |
|---|---|---|---|
| **Dual-store state drift (PostgreSQL vs. Qdrant)** | Deleted or superseded chunks appear in search, or indexed chunks missing from Postgres | Medium | Postgres is strict SoR; hydration verifies active Postgres `Chunk`/`DocumentVersion` status; soft-delete filter flipped synchronously on delete API; periodic reconciliation script/worker sweeps orphaned Qdrant points. |
| **Qdrant sparse BM25/IDF limitations vs. full Lucene** | Tenants needing fuzzy/proximity/stemming DSL may find sparse vectors insufficient | Medium | `SparseRetrieverPort` isolates retrieval behind an interface so OpenSearch can be enabled per deployment without changing domain or API contracts (ADR-004). |
| **Semantic chunking cost & latency spike** | Unbounded embedding calls during ingestion of large PDFs | Medium | Fixed/recursive/structure-aware chunkers are default; semantic chunking is opt-in with per-job token/chunk caps and rate limiting. |
| **Cross-tenant leakage via Redis cache or misconfigured filter** | Severe security incident | Low (if enforced) | No caching of passages/answers; all Redis keys tenant-prefixed; centralized `RetrievalFilterBuilder` unit/integration/security isolation tests mandatory before release. |
| **Embedding model migration downtime** | Search breaks during reindexing | Medium | Versioned `IndexConfiguration` allows parallel shadow indexing into a separate vector namespace/named vector before atomic cutover (FR-03). |
| **Citation hallucination / false-positive entailment** | Users trust unsupported claims | Medium | `CitationVerifier` guarantees every citation resolves to a retrieved passage in the current `RetrievalRun`; `RAG-PRD-001` FR-07 explicitly scopes claim-level entailment to `EvaluationFramework` (FR-09) and clear response disclaimers. |

---

## 13. Resolved Architecture Decisions (Project Owner Approved — 2026-12-25)

The following eight questions identified during `RAG-PRD-001` analysis were resolved and **Approved by the Project Owner (`2026-12-25`)**:

1. **Organization vs. Tenant Hierarchy (`Approved Decision`):** `Organization` has a **one-to-many (`1:N`)** relationship with `Tenant`, enabling an enterprise organization to isolate multiple environments or business units cleanly.
2. **Document-Level Authorization Phasing (`Approved Decision`):** **Document-level authorization security primitives exist from Release 1** (principals, collection/document ACL inheritance, Qdrant pre-filtering, Postgres hydration revalidation, fail-closed worker propagation), while the **administrative web dashboard UI** remains in Release 5.
3. **Reference Benchmark Profile (`Approved Decision`):** The **NFR-01 Performance Reference Profile** (§8.2) is approved prior to implementation.
4. **Hard Deletion vs. Audit Retention (`Approved Decision`):** Deleted document content (raw S3 objects, Qdrant points, `chunks` text, and cached passage/citation text snippets) is **purged from active storage**, retaining only permitted **non-content audit metadata** (`audit_events`: actor, timestamp, document ID, action) for a configurable `365-day` default retention window (`90–2555` days).
5. **Default Sparse Engine for Release 2 (`Approved Decision`):** **Qdrant native sparse vectors + RRF** is the approved initial sparse retrieval candidate for Release 2; **OpenSearch remains an optional pluggable adapter** behind `SparseRetrieverPort` subject to Release 2 benchmark validation (ADR-004).
6. **Evaluation LLM-as-Judge Policy (`Approved Decision`):** **External LLM-as-judge providers are strictly opt-in** per tenant/evaluation run; local/self-hosted judges and deterministic retrieval/citation metrics are supported with zero external egress by default.
7. **Open-Source License Selection (`Approved Decision`):** **Apache License 2.0** is the approved repository license for `groundline`.
8. **MCP Server Architecture (`Approved Decision`):** The future **MCP server** (Release 6) will run as a **separate thin adapter over Groundline's versioned REST APIs (`/api/v1/*`)**, reusing API auth, RBAC, rate limits, and audit logging identically.

---

## 14. Research References

- FastAPI Lifespan & OpenTelemetry Official Docs: `https://fastapi.tiangolo.com/advanced/events/` and `https://fastapi.tiangolo.com/`
- Qdrant Hybrid Search, Sparse Vectors, RRF, Single-Stage Filtering & Payload Multitenancy: `https://qdrant.tech/documentation/concepts/hybrid-queries/`, `https://qdrant.tech/documentation/guides/multitenancy/`, `https://qdrant.tech/documentation/concepts/filtering/`
- PostgreSQL Row Security Policies (Section 5.10) & Full Text Search (Chapter 12): `https://www.postgresql.org/docs/current/ddl-rowsecurity.html`, `https://www.postgresql.org/docs/current/textsearch.html`
- pgvector Iterative Index Scans (v0.8.0+): `https://github.com/pgvector/pgvector`
- OpenSearch Hybrid Search, Pre-Filtering & Document-Level Security: `https://opensearch.org/docs/latest/`
- Redis Streams (`XREADGROUP`, `XACK`, `XAUTOCLAIM`): `https://redis.io/docs/latest/develop/data-types/streams/`
- Apache Kafka Delivery Semantics & KRaft: `https://kafka.apache.org/documentation/`
- OpenTelemetry Python SDK & OTLP/Prometheus Exporters: `https://opentelemetry.io/docs/languages/python/`
