# GROUNDLINE
## Data Architecture & Entity Relationship Specification

**Document ID:** RAG-ERD-001  
**Version:** 0.1.0  
**Status:** Approved — Project Owner Approved (2026-12-25)  
**Authoritative Baseline:** `docs/product/RAG-PRD-001.md` (v0.1.0, Section 10 Domain Entities)  
**Parent Architecture:** `docs/architecture/RAG-ARCH-001.md`

---

## 1. Data Ownership & Persistence Boundaries

| Store | Role | Authoritative For |
|---|---|---|
| **PostgreSQL 16+** | System of Record (SoR) | All 25 PRD domain entities + supporting relational tables (`user_roles`, `outbox_events`, `evaluation_case_results`), canonical `Chunk` text & source locations, versioned configs, pipeline diagnostics, and `AuditEvent`s. Protected by Row-Level Security (RLS). |
| **Qdrant** | Derived Search Index | Dense vector embeddings, sparse BM25/IDF token vectors, and minimal filterable payload (`tenant_id`, `collection_id`, `document_id`, `document_version_id`, `index_config_id`, `collection_visibility`, `collection_acl_principals`, `visibility`, `acl_principals`, `acl_version`, `status`, and `metadata.*`). Keyed 1:1 by `Chunk.id`. **100% rebuildable** from PostgreSQL + Object Storage. |
| **S3 / MinIO** | Immutable Binary Blob Store | Raw uploaded files (`PDF`, `DOCX`, `TXT`, `MD`, `HTML`) scoped by `tenants/{tenant_id}/collections/{collection_id}/documents/{document_id}/versions/{version_id}/source/{sha256}` and large evaluation dataset exports. |
| **Redis 7+** | Ephemeral Queue & Cache | Redis Streams job queues (`groundline:ingest`, `groundline:reindex`, `groundline:eval`, `groundline:dlq`), rate-limit counters, short-TTL auth/config cache, tenant-scoped query embedding cache. |

---

## 2. Complete PRD Domain Entity Mapping

Every entity listed in `RAG-PRD-001` Section 10 is mapped below with ownership, tenant scope, and primary keys:

| PRD Entity | Table Name | Tenant-Scoped / RLS | Owner Package | Purpose |
|---|---|---|---|---|
| `Organization` | `organizations` | Org root | `core` | Top-level enterprise account owning 1..N `Tenant` workspaces (Open Question #1). |
| `Tenant` | `tenants` | Root isolation boundary | `core` | Strict isolation boundary; all downstream resources carry `tenant_id`. |
| `User` | `users` | Yes (`tenant_id`) | `core` | Authenticated human/service identity (OIDC subject or email). |
| `Role` | `roles` | Yes (`tenant_id` or global system roles) | `core` | Named RBAC permission bundle (`permissions: jsonb`). |
| *(Supporting)* | `user_roles` | Yes (`tenant_id`) | `core` | M:N assignment of `User` to `Role` (optionally collection-scoped). |
| `APIKey` | `api_keys` | Yes (`tenant_id`) | `core` | Hashed programmatic credential (`key_prefix`, `key_hash`, `scopes`, `expires_at`, `revoked_at`). |
| `Collection` | `collections` | Yes (`tenant_id`) | `ingestion` | Logical knowledge base binding an active `IndexConfiguration` and default ACL policy. |
| `DocumentSource` | `document_sources` | Yes (`tenant_id`) | `ingestion` | Origin connector/source descriptor (`direct_upload`, `api`, future connectors) & external `source_key`. |
| `Document` | `documents` | Yes (`tenant_id`) | `ingestion` | Logical document identity pointing to `current_version_id` and `acl_principals`. |
| `DocumentVersion` | `document_versions` | Yes (`tenant_id`) | `ingestion` | Immutable content snapshot (`version_number`, `sha256`, `object_key`, `mime_type`, `byte_size`, `status`). |
| `IngestionJob` | `ingestion_jobs` | Yes (`tenant_id`) | `ingestion` | Async ingestion workflow state (`queued`, `running`, `succeeded`, `failed`, `dead_lettered`, `attempt_count`, `idempotency_key`). |
| `ProcessingRun` | `processing_runs` | Yes (`tenant_id`) | `processing` | Specific execution of parsing + chunking + embedding for a `DocumentVersion` + `IndexConfiguration`. |
| `Chunk` | `chunks` | Yes (`tenant_id`) | `processing` | Canonical segmented text, `chunk_index`, `content_hash`, `token_count`, `source_location` (page/section/offsets). |
| `Embedding` | `embeddings` + Qdrant point | Yes (`tenant_id`) | `embeddings` / `retrieval` | Tracks indexed vector status per `(chunk_id, index_configuration_id, vector_store_point_id, model_version, dimensions)`; actual float/sparse vectors reside in Qdrant. |
| `IndexConfiguration` | `index_configurations` | Yes (`tenant_id`) | `retrieval` | Immutable versioned recipe: chunking strategy/params, embedding provider/model/version/dimensions, sparse tokenizer config, Qdrant namespace. |
| `RetrievalConfiguration` | `retrieval_configurations` | Yes (`tenant_id`) | `retrieval` | Immutable versioned query policy: mode (`dense`/`sparse`/`hybrid`), RRF `k`/weights, `top_n`, `top_k`, rerank config, fallback policy. |
| `RetrievalRun` | `retrieval_runs` | Yes (`tenant_id`) | `retrieval` | Executed retrieval diagnostic record (`query_id`, `mode`, `applied_filters`, `latency_ms`, `degraded`). |
| `RetrievedPassage` | `retrieved_passages` | Yes (`tenant_id`) | `retrieval` | Ordered candidate/final passage record (`retrieval_run_id`, `chunk_id`, `dense_score`, `sparse_score`, `fused_score`, `rerank_score`, `rank`). |
| `RerankingRun` | `reranking_runs` | Yes (`tenant_id`) | `reranking` | Reranking stage telemetry (`retrieval_run_id`, `provider`, `model`, `candidate_count`, `returned_count`, `latency_ms`, `degraded`). |
| `Query` | `queries` | Yes (`tenant_id`) | `generation` | Incoming search/QA query (`query_text`, `principal_id`, `collection_ids`, `correlation_id`). |
| `Answer` | `answers` | Yes (`tenant_id`) | `generation` | Generated answer (`query_id`, `retrieval_run_id`, `llm_provider`, `llm_model`, `evidence_status`, `prompt_tokens`, `completion_tokens`, `latency_ms`). |
| `Citation` | `citations` | Yes (`tenant_id`) | `generation` | Verified/flagged citation linking `answer_id` -> `retrieved_passage_id` -> `document_id`, `document_version_id`, `chunk_id`, `source_location`, `verification_status`. |
| `EvaluationDataset` | `evaluation_datasets` | Yes (`tenant_id`) | `evaluation` | Versioned golden dataset (`name`, `version`, `collection_id`). |
| `EvaluationCase` | `evaluation_cases` | Yes (`tenant_id`) | `evaluation` | Single evaluation prompt, expected relevant `document_id`/`chunk_id` set, optional reference answer. |
| `EvaluationRun` | `evaluation_runs` | Yes (`tenant_id`) | `evaluation` | Reproducible run pinned to `dataset_id`, `index_configuration_id`, `retrieval_configuration_id`, generation config, and aggregate metrics JSONB. |
| *(Supporting)* | `evaluation_case_results` | Yes (`tenant_id`) | `evaluation` | Per-case retrieval/generation/citation metrics and `retrieval_run_id` / `answer_id` links. |
| `AuditEvent` | `audit_events` | Yes (`tenant_id`) | `core` | Append-only security and lifecycle audit log (`actor_id`, `action`, `resource_type`, `resource_id`, `outcome`, `ip_address`, `trace_id`, `metadata`). |
| *(Supporting)* | `outbox_events` | Yes (`tenant_id`) | `core` | Transactional outbox guaranteeing no async job is lost if Redis is transiently unreachable. |

---

## 3. Mermaid Entity Relationship Diagrams

### 3.1 Tenancy, Identity & Authorization Domain

```mermaid
erDiagram
    ORGANIZATION ||--o{ TENANT : owns
    TENANT ||--o{ USER : scopes
    TENANT ||--o{ ROLE : defines
    TENANT ||--o{ API_KEY : issues
    TENANT ||--o{ AUDIT_EVENT : records
    USER ||--o{ USER_ROLE : assigned
    ROLE ||--o{ USER_ROLE : grants
    USER ||--o{ API_KEY : owns

    ORGANIZATION {
        uuid id PK
        string name
        string slug UK
        string status
        timestamptz created_at
    }
    TENANT {
        uuid id PK
        uuid organization_id FK
        string name
        string slug UK
        string isolation_tier
        string status
        timestamptz created_at
    }
    USER {
        uuid id PK
        uuid tenant_id FK
        string external_subject
        string email
        string status
        timestamptz created_at
    }
    ROLE {
        uuid id PK
        uuid tenant_id FK
        string name
        jsonb permissions
        boolean is_system
    }
    USER_ROLE {
        uuid id PK
        uuid tenant_id FK
        uuid user_id FK
        uuid role_id FK
        uuid collection_id FK
    }
    API_KEY {
        uuid id PK
        uuid tenant_id FK
        uuid user_id FK
        string key_prefix UK
        string key_hash
        jsonb scopes
        jsonb allowed_collection_ids
        timestamptz expires_at
        timestamptz revoked_at
    }
    AUDIT_EVENT {
        uuid id PK
        uuid tenant_id FK
        uuid actor_id
        string actor_type
        string action
        string resource_type
        string resource_id
        string outcome
        string trace_id
        jsonb details
        timestamptz created_at
    }
```

### 3.2 Knowledge, Ingestion, Processing & Indexing Domain

```mermaid
erDiagram
    TENANT ||--o{ COLLECTION : contains
    TENANT ||--o{ INDEX_CONFIGURATION : versions
    INDEX_CONFIGURATION ||--o{ COLLECTION : configures
    COLLECTION ||--o{ DOCUMENT_SOURCE : registers
    COLLECTION ||--o{ DOCUMENT : contains
    DOCUMENT_SOURCE ||--o{ DOCUMENT : originates
    DOCUMENT ||--o{ DOCUMENT_VERSION : tracks
    DOCUMENT_VERSION ||--o{ INGESTION_JOB : triggers
    DOCUMENT_VERSION ||--o{ PROCESSING_RUN : executes
    INDEX_CONFIGURATION ||--o{ PROCESSING_RUN : governs
    PROCESSING_RUN ||--o{ CHUNK : produces
    CHUNK ||--o{ EMBEDDING : indexes
    INDEX_CONFIGURATION ||--o{ EMBEDDING : binds

    COLLECTION {
        uuid id PK
        uuid tenant_id FK
        uuid active_index_config_id FK
        string name
        string visibility
        jsonb acl_principals
        int acl_version
        timestamptz created_at
    }
    DOCUMENT_SOURCE {
        uuid id PK
        uuid tenant_id FK
        uuid collection_id FK
        string source_type
        string external_source_key
        jsonb connector_metadata
    }
    DOCUMENT {
        uuid id PK
        uuid tenant_id FK
        uuid collection_id FK
        uuid document_source_id FK
        uuid current_version_id FK
        string title
        string visibility
        boolean inherit_collection_acl
        jsonb acl_principals
        int acl_version
        jsonb user_metadata
        string lifecycle_status
        timestamptz deleted_at
    }
    DOCUMENT_VERSION {
        uuid id PK
        uuid tenant_id FK
        uuid document_id FK
        int version_number
        string sha256
        string mime_type
        bigint byte_size
        string object_storage_key
        jsonb upload_metadata
        jsonb extracted_metadata
        string status
        timestamptz created_at
    }
    INGESTION_JOB {
        uuid id PK
        uuid tenant_id FK
        uuid document_version_id FK
        string job_type
        string idempotency_key
        string status
        int attempt_count
        string error_code
        text error_detail
        timestamptz updated_at
    }
    INDEX_CONFIGURATION {
        uuid id PK
        uuid tenant_id FK
        string name
        int version
        string chunking_strategy
        jsonb chunking_params
        string embedding_provider
        string embedding_model
        string embedding_model_version
        int embedding_dimensions
        string sparse_strategy
        string vector_namespace
        string status
    }
    PROCESSING_RUN {
        uuid id PK
        uuid tenant_id FK
        uuid document_version_id FK
        uuid index_config_id FK
        string status
        int chunk_count
        bigint embedding_tokens
        int duration_ms
        string error_code
        timestamptz completed_at
    }
    CHUNK {
        uuid id PK
        uuid tenant_id FK
        uuid processing_run_id FK
        uuid document_version_id FK
        int chunk_index
        text content
        string content_hash
        int token_count
        jsonb source_location
        jsonb metadata
    }
    EMBEDDING {
        uuid id PK
        uuid tenant_id FK
        uuid chunk_id FK
        uuid index_config_id FK
        string vector_point_id
        string model_version
        int dimensions
        string status
        timestamptz indexed_at
    }
```

### 3.3 Retrieval, Generation, Citation & Evaluation Domain

```mermaid
erDiagram
    TENANT ||--o{ RETRIEVAL_CONFIGURATION : defines
    TENANT ||--o{ QUERY : logs
    QUERY ||--o{ RETRIEVAL_RUN : executes
    RETRIEVAL_CONFIGURATION ||--o{ RETRIEVAL_RUN : parameterizes
    RETRIEVAL_RUN ||--o{ RETRIEVED_PASSAGE : records
    CHUNK ||--o{ RETRIEVED_PASSAGE : referenced_by
    RETRIEVAL_RUN ||--o| RERANKING_RUN : refines
    QUERY ||--o| ANSWER : produces
    RETRIEVAL_RUN ||--o{ ANSWER : grounds
    ANSWER ||--o{ CITATION : attributes
    RETRIEVED_PASSAGE ||--o{ CITATION : verifies

    EVALUATION_DATASET ||--o{ EVALUATION_CASE : contains
    EVALUATION_DATASET ||--o{ EVALUATION_RUN : benchmarks
    INDEX_CONFIGURATION ||--o{ EVALUATION_RUN : pinned_index
    RETRIEVAL_CONFIGURATION ||--o{ EVALUATION_RUN : pinned_retrieval
    EVALUATION_RUN ||--o{ EVALUATION_CASE_RESULT : records
    EVALUATION_CASE ||--o{ EVALUATION_CASE_RESULT : measures

    RETRIEVAL_CONFIGURATION {
        uuid id PK
        uuid tenant_id FK
        string name
        int version
        string mode
        string fusion_strategy
        int rrf_k
        int candidate_top_n
        int final_top_k
        boolean rerank_enabled
        string rerank_provider
        string rerank_model
    }
    QUERY {
        uuid id PK
        uuid tenant_id FK
        uuid principal_id
        text query_text
        jsonb collection_ids
        string correlation_id
        timestamptz created_at
    }
    RETRIEVAL_RUN {
        uuid id PK
        uuid tenant_id FK
        uuid query_id FK
        uuid retrieval_config_id FK
        string mode_used
        jsonb applied_filters
        int latency_ms
        boolean degraded
        timestamptz created_at
    }
    RETRIEVED_PASSAGE {
        uuid id PK
        uuid tenant_id FK
        uuid retrieval_run_id FK
        uuid chunk_id FK
        uuid document_version_id FK
        int dense_rank
        float dense_score
        int sparse_rank
        float sparse_score
        float fused_score
        float rerank_score
        int final_rank
    }
    RERANKING_RUN {
        uuid id PK
        uuid tenant_id FK
        uuid retrieval_run_id FK
        string provider
        string model
        int candidate_count
        int returned_count
        int latency_ms
        boolean degraded
    }
    ANSWER {
        uuid id PK
        uuid tenant_id FK
        uuid query_id FK
        uuid retrieval_run_id FK
        string llm_provider
        string llm_model
        text answer_text
        string evidence_status
        int prompt_tokens
        int completion_tokens
        int latency_ms
    }
    CITATION {
        uuid id PK
        uuid tenant_id FK
        uuid answer_id FK
        uuid retrieved_passage_id FK
        uuid document_id FK
        uuid document_version_id FK
        uuid chunk_id FK
        jsonb source_location
        string verification_status
    }
    EVALUATION_DATASET {
        uuid id PK
        uuid tenant_id FK
        string name
        int version
        string dataset_checksum
        uuid collection_id FK
    }
    EVALUATION_CASE {
        uuid id PK
        uuid tenant_id FK
        uuid dataset_id FK
        text query_text
        jsonb expected_document_ids
        jsonb expected_chunk_ids
        jsonb graded_relevance
        boolean expects_abstention
        text reference_answer
    }
    EVALUATION_RUN {
        uuid id PK
        uuid tenant_id FK
        uuid dataset_id FK
        uuid index_config_id FK
        uuid retrieval_config_id FK
        jsonb generation_config
        jsonb judge_config
        boolean external_judge_opt_in
        uuid baseline_run_id FK
        string status
        jsonb aggregate_metrics
        timestamptz completed_at
    }
    EVALUATION_CASE_RESULT {
        uuid id PK
        uuid tenant_id FK
        uuid evaluation_run_id FK
        uuid evaluation_case_id FK
        uuid retrieval_run_id FK
        uuid answer_id FK
        jsonb retrieval_metrics
        jsonb generation_metrics
        jsonb human_review
        int total_latency_ms
    }
```

---

## 4. Lifecycle State Machines & Metadata Semantics

### 4.1 Document (`lifecycle_status`) & DocumentVersion (`status`) State Machines

Groundline separates the logical `Document.lifecycle_status` (`active` | `deleting` | `deleted`) from immutable `DocumentVersion.status` (`pending` | `processing` | `indexed` | `failed` | `superseded` | `deleting` | `deleted`):

```mermaid
stateDiagram-v2
    [*] --> active : Document created on initial upload
    active --> deleting : DELETE /api/v1/documents/{id} committed
    deleting --> deleted : Qdrant points, S3 objects & Chunks purged
```

```mermaid
stateDiagram-v2
    [*] --> pending : Upload accepted + S3 stored
    pending --> processing : worker-ingestion claims IngestionJob
    processing --> indexed : Chunks persisted + Qdrant upserted
    processing --> failed : Permanent error or max retries exceeded
    failed --> pending : Manual/API retry
    indexed --> superseded : Newer DocumentVersion reaches indexed
    indexed --> deleting : Document DELETE or version purge
    superseded --> deleting : Document DELETE or version purge
    deleting --> deleted : Qdrant points + S3 objects + Chunks purged
```

**Lifecycle Invariants:**
- Newly created `Document` rows initialize with `lifecycle_status = 'active'` and `current_version_id = NULL` until the first `DocumentVersion` reaches `indexed`.
- `Document.current_version_id` updates **only** when the new `DocumentVersion` reaches `indexed`. Queries require `Document.lifecycle_status == 'active' AND chunk.document_version_id == Document.current_version_id`.
- `Document` deletion sets `lifecycle_status = 'deleting'` synchronously in PostgreSQL (immediately blocked by hydration revalidation), attempts synchronous Qdrant payload update (`status = "deleting"`), and transitions to `'deleted'` **only after** async purge of Qdrant, S3, and `chunks` completes.

### 4.2 Chunk & Index Lifecycle

- **Chunk Identity:** Every `Chunk` gets a deterministic UUID (`uuid5(NAMESPACE, f"{processing_run_id}:{chunk_index}")`) and stores `content_hash = sha256(normalized_text)` + `source_location` (`page_start`, `page_end`, `section_path`, `char_start`, `char_end`).
- **Index Configuration Immutability:** `IndexConfiguration` records are immutable once referenced by a `ProcessingRun`. Changing chunk size, chunking strategy, or embedding model creates a **new** `IndexConfiguration` (`version + 1`), triggers an async reindex into the target Qdrant `vector_namespace`, and promotes `Collection.active_index_config_id` atomically once reindexing finishes (FR-02, FR-03).

### 4.3 Metadata Ownership, Precedence, Merging & Inheritance

| Layer | Owner | Fields / Examples | Mutability & Precedence |
|---|---|---|---|
| **1. System / Reserved** | Groundline Kernel | `tenant_id`, `collection_id`, `document_id`, `document_version_id`, `index_config_id`, `source_location`, `status`, `acl_principals` | **Highest precedence**; client-supplied keys colliding with reserved names are rejected (`400`). |
| **2. Upload Metadata** | `Document` (`user_metadata`) & `DocumentVersion` (`upload_metadata`) | `department`, `region`, `classification`, custom tags | **Overrides extracted metadata**; `Document.user_metadata` inherits to new versions unless overridden by `upload_metadata` on upload. |
| **3. Extracted Metadata** | `DocumentVersion` (`extracted_metadata`) | Parser-derived `title`, `author`, `page_count`, `language`, `mime_type`, `source_created_at` | **Lowest precedence**; immutable per `DocumentVersion`. |
| **4. Materialized Chunk Metadata** | `Chunk` (`metadata`) | Deterministic merge: `extracted_metadata` <- `upload_metadata` <- system attributes | Inherited by every `Chunk` in the `ProcessingRun` and indexed in Qdrant under `metadata.*`. |

---

## 5. Multi-Tenant Row-Level Security (RLS) Design

PostgreSQL RLS requires **at least one `PERMISSIVE` policy** to allow matching rows (if only `RESTRICTIVE` policies exist, PostgreSQL evaluates the permissive set as empty/`FALSE` and denies all access). Groundline pairs a `PERMISSIVE` tenant-isolation policy with optional `RESTRICTIVE` security policies on a non-privileged runtime role (`groundline_app` with `NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`) strictly separated from the schema-owning `groundline_migrator` role:

```sql
-- Complete executable RLS pattern (documentation specification; executed by groundline_migrator)
-- CREATE ROLE groundline_migrator NOINHERIT LOGIN PASSWORD '...';
-- CREATE ROLE groundline_app NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT LOGIN PASSWORD '...';

GRANT USAGE ON SCHEMA public TO groundline_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO groundline_app;
REVOKE UPDATE, DELETE ON audit_events FROM groundline_app;
GRANT SELECT, INSERT ON audit_events TO groundline_app;

ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;

-- 1. Permissive tenant-isolation policy (fail-closed when app.current_tenant_id is unset/empty)
CREATE POLICY documents_tenant_permissive ON documents
    AS PERMISSIVE
    FOR ALL
    TO groundline_app
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

-- 2. Restrictive guardrail hiding deleted documents from normal runtime reads unless explicitly opted in for purge/audit
CREATE POLICY documents_exclude_deleted_restrictive ON documents
    AS RESTRICTIVE
    FOR SELECT
    TO groundline_app
    USING (
        lifecycle_status <> 'deleted'
        OR NULLIF(current_setting('app.include_deleted', true), '')::boolean IS TRUE
    );
```

- **Transaction-Scoped `SET LOCAL` & Pool Isolation:** All API requests and worker jobs execute `SET LOCAL app.current_tenant_id = '<uuid>';` inside an explicit transaction. It resets automatically at `COMMIT`/`ROLLBACK` and supports PgBouncer `transaction` pooling without cross-request bleed.
- **Superuser Limitation:** PostgreSQL superusers and `BYPASSRLS` roles bypass all RLS policies regardless of `FORCE ROW LEVEL SECURITY`; runtime connection strings must never use superuser or `BYPASSRLS` credentials.
- **Fail-Closed Behavior:** If `app.current_tenant_id` is unset or empty, `NULLIF(..., '')` yields `NULL`, causing `tenant_id = NULL` to evaluate `UNKNOWN` (false)—zero rows read, zero rows writable.
- **Indexing Support:** All tenant-scoped tables carry composite indexes prefixed with `tenant_id` (e.g., `(tenant_id, collection_id, lifecycle_status)`, `(tenant_id, document_version_id, chunk_index)`).

---

## 6. Retention & Deletion Policy Notes

- **Operational Runs (`RetrievalRun`, `Answer`, `Citation`):** Retain diagnostic records with configurable tenant TTL (e.g., `90 days` proposed default).
- **Document Deletion Cascade & Audit Retention (Approved Policy — 2026-12-25):**
  - **Active Content Purge:** `DELETE` purges raw S3 objects, Qdrant points, `chunks` rows, and redacts/purges cached passage text snippets and `Citation` snippet excerpts referencing deleted documents, plus purges or invalidates `EvaluationCase` references/cached outputs linked to deleted documents.
  - **Audit Metadata Retention & Access Control:** `audit_events` retains non-content deletion records (`document_id` or optional `HMAC-SHA256(tenant_salt, document_id)` pseudonymized ID, `actor_id`, `action=document.deleted`, `timestamp`, `trace_id`) for a configurable retention window (**approved default: `365 days`**, configurable `90–2555 days` per compliance tier). Access is restricted strictly via RBAC (`audit:read`: `tenant_admin`, `auditor` only) and PostgreSQL RLS.
  - **Temporary Outage Behavior:** If PostgreSQL is unavailable, `DELETE` fails closed (`503`). Once PostgreSQL commits `lifecycle_status = 'deleting'`, Postgres hydration blocks the document immediately; if Qdrant or S3 is temporarily unavailable, `worker-ingestion` retries deletion via `outbox_events` / `XAUTOCLAIM` and `IndexReconciliationWorker` sweeps orphans, transitioning `Document.lifecycle_status` to `'deleted'` **only after** both Qdrant and S3 confirm removal/404.
- **Audit Events:** Append-only (`INSERT` and `SELECT` only for `groundline_app`; `UPDATE`/`DELETE` revoked) for compliance traceability (FR-08, NFR-03).
