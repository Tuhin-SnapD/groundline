# GROUNDLINE
## API Architecture & Contract Specification

**Document ID:** RAG-API-001  
**Version:** 0.1.0  
**Status:** Approved — Project Owner Approved (2026-12-25)  
**Authoritative Baseline:** `docs/product/RAG-PRD-001.md` (v0.1.0, FR-11, FR-12)  
**Parent Architecture:** `docs/architecture/RAG-ARCH-001.md`

> **Note:** This specification defines proposed API contracts only. No API routes or implementations are created in Milestone 1.

---

## 1. API Design Conventions

### 1.1 Base Path & Versioning
- All business endpoints are versioned under URI prefix `/api/v1`.
- Operational probes reside at `/health/live`, `/health/ready`, and `/metrics` (internal network only).
- Breaking contract changes require `/api/v2`; additive optional fields remain backward-compatible within `/api/v1`.

### 1.2 Authentication & Tenant Context Headers
Every `/api/v1/*` request requires authentication (fail-closed):
- **OIDC / JWT Bearer:** `Authorization: Bearer <jwt>` (contains `sub`, `tenant_id` or org membership, `roles`).
- **Scoped API Key:** `X-API-Key: glk_<prefix>_<secret>` (or `Authorization: Bearer glk_...`), bound strictly to one `tenant_id` and explicit RBAC scopes.
- **Tenant Header (`X-Tenant-ID`):** Optional explicit tenant selector for multi-tenant OIDC principals; if provided alongside an API key or scoped token whose `tenant_id` differs, the API **fails closed (`403 Forbidden`)**.
- **Correlation Header (`X-Request-ID`):** Client-supplied UUID or server-generated UUIDv4 echoed in response headers and OTel traces.

### 1.3 Idempotency (`Idempotency-Key`)
- Mutating ingestion and job-trigger endpoints (`POST /api/v1/collections/{collection_id}/documents`, `POST /api/v1/collections/{collection_id}/reindex`, `POST /api/v1/evaluations/runs`) support `Idempotency-Key: <uuid_or_token>`.
- Keys are scoped per `(tenant_id, endpoint, idempotency_key)` with a 24-hour TTL and payload hash check:
  - Identical payload replay returns the original response (`202`/`201`) with `Idempotency-Replayed: true`.
  - Conflicting payload with the same key returns `409 Conflict`.

### 1.4 Pagination & Filtering
List endpoints use cursor-based pagination (safe under concurrent ingestion):
- Query params: `limit` (default `20`, max `100`), `cursor` (opaque base64 token).
- Response envelope:
```json
{
  "items": [],
  "page": {
    "next_cursor": "eyJjcmVhdGVkX2F0IjoiMjAyNi0xMi0xNVQwMDowMDowMFoifQ==",
    "has_more": true,
    "limit": 20
  }
}
```

### 1.5 Error Contract (RFC 9457 Problem Details)
All `4xx`/`5xx` errors return `application/problem+json` with deterministic `error_code`, `request_id`, and `trace_id`:

```json
{
  "type": "https://groundline.dev/errors/insufficient-permissions",
  "title": "Forbidden",
  "status": 403,
  "detail": "Principal lacks permission 'documents:write' on target collection.",
  "instance": "/api/v1/collections/col_01J.../documents",
  "error_code": "AUTHZ_FORBIDDEN",
  "request_id": "req_9b72c1a0",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736"
}
```

| HTTP Status | `error_code` Examples | Meaning |
|---|---|---|
| `400` | `VALIDATION_ERROR`, `UNSUPPORTED_FILE_FORMAT`, `DIMENSION_MISMATCH` | Malformed input or invalid file signature |
| `401` | `AUTH_MISSING`, `AUTH_INVALID_CREDENTIAL`, `AUTH_EXPIRED` | Missing or invalid JWT / API Key (fail closed) |
| `403` | `AUTHZ_FORBIDDEN`, `TENANT_MISMATCH` | Authenticated principal lacks RBAC scope or tenant access |
| `404` | `RESOURCE_NOT_FOUND` | Returned for both missing resources and cross-tenant IDs (no existence leak) |
| `409` | `IDEMPOTENCY_CONFLICT`, `DUPLICATE_COLLECTION` | Conflicting state or idempotency payload mismatch |
| `413` | `PAYLOAD_TOO_LARGE` | File exceeds tenant upload limit |
| `415` | `UNSUPPORTED_MEDIA_TYPE` | Disallowed MIME type / magic bytes |
| `422` | `INSUFFICIENT_EVIDENCE` (when policy=strict), `INVALID_CONFIG` | Semantic validation failure |
| `429` | `RATE_LIMIT_EXCEEDED` | Tenant/API key quota exceeded (`Retry-After` header set) |
| `502` / `504` | `EMBEDDING_PROVIDER_ERROR`, `LLM_TIMEOUT` | Upstream model provider failure/timeout |
| `503` | `VECTOR_STORE_UNAVAILABLE`, `SERVICE_UNAVAILABLE` | Core dependency unavailable |

---

## 2. Endpoint Inventory (FR-11)

| Domain | Method & Path | Purpose | Required Permission |
|---|---|---|---|
| **Tenants & Auth** | `POST /api/v1/tenants` | Create tenant workspace (org admin) | `tenants:write` |
| | `GET /api/v1/tenants/current` | Get current `AuthContext` tenant metadata | `tenants:read` |
| | `POST /api/v1/api-keys` | Issue scoped API key | `api_keys:write` |
| | `DELETE /api/v1/api-keys/{key_id}` | Revoke API key | `api_keys:write` |
| | `GET /api/v1/audit-events` | Query tenant audit log | `audit:read` |
| **Collections** | `POST /api/v1/collections` | Create collection bound to `index_config_id` | `collections:write` |
| | `GET /api/v1/collections` | List tenant-accessible collections | `collections:read` |
| | `GET /api/v1/collections/{collection_id}` | Get collection details & stats | `collections:read` |
| | `PATCH /api/v1/collections/{collection_id}` | Update ACLs / metadata / active index config | `collections:write` |
| | `DELETE /api/v1/collections/{collection_id}` | Delete collection and cascade documents | `collections:delete` |
| **Ingestion & Lifecycle** | `POST /api/v1/collections/{collection_id}/documents` | Upload document (`multipart/form-data`) -> `202 Accepted` | `documents:write` |
| | `GET /api/v1/ingestion-jobs/{job_id}` | Poll async ingestion/processing status | `documents:read` |
| | `GET /api/v1/collections/{collection_id}/documents` | List documents in collection | `documents:read` |
| | `GET /api/v1/documents/{document_id}` | Get document metadata + active version | `documents:read` |
| | `GET /api/v1/documents/{document_id}/versions` | List version history | `documents:read` |
| | `PATCH /api/v1/documents/{document_id}/permissions` | Update document-level `visibility`, `inherit_collection_acl`, `acl_principals` (Release 1 security primitive) | `documents:admin` |
| | `DELETE /api/v1/documents/{document_id}` | Delete document (sync hide + async purge of content; retains non-content audit metadata) | `documents:delete` |
| **Index Management** | `POST /api/v1/index-configurations` | Create immutable `IndexConfiguration` version | `indexes:write` |
| | `GET /api/v1/index-configurations` | List index configurations | `indexes:read` |
| | `POST /api/v1/collections/{collection_id}/reindex` | Trigger async reindex to new `IndexConfiguration` | `indexes:write` |
| **Search & Retrieval** | `POST /api/v1/search` | Direct dense/sparse/hybrid search (no rerank by default) | `retrieve:execute` |
| | `POST /api/v1/retrieve` | Full configurable retrieval + reranking + diagnostics | `retrieve:execute` |
| | `GET /api/v1/retrieval-runs/{run_id}` | Inspect retrieval candidates, scores, filters, latency | `diagnostics:read` |
| **Question Answering** | `POST /api/v1/qa` | Grounded answer generation + citation verification | `qa:execute` |
| | `GET /api/v1/answers/{answer_id}` | Inspect persisted answer & citation verification | `diagnostics:read` |
| **Evaluation** | `POST /api/v1/evaluations/datasets` | Create versioned evaluation dataset | `eval:write` |
| | `POST /api/v1/evaluations/datasets/{id}/cases` | Bulk upload ground-truth evaluation cases (graded relevance, expected chunks/docs) | `eval:write` |
| | `POST /api/v1/evaluations/runs` | Start async `EvaluationRun` -> `202 Accepted` (external judge requires `external_judge_opt_in=true`) | `eval:write` |
| | `GET /api/v1/evaluations/runs/{run_id}` | Get evaluation metrics & status | `eval:read` |
| | `POST /api/v1/evaluations/runs/{run_id}/cases/{case_id}/review` | Submit human review annotation for an evaluation case result | `eval:write` |
| | `GET /api/v1/evaluations/compare` | Diff two `EvaluationRun` IDs & evaluate regression thresholds | `eval:read` |
| **Health & Ops** | `GET /health/live` | Process liveness probe | Public (or internal) |
| | `GET /health/ready` | Readiness check (PostgreSQL, Qdrant, Redis, S3) | Internal / Ops |

---

## 3. Contract Examples

### 3.1 Document Ingestion (`POST /api/v1/collections/{collection_id}/documents`)

**Request:** `multipart/form-data` with header `Idempotency-Key: 7c2e1f90-4a8e-4e92-b10f-9a1e3c4d5e6f`
- `file`: binary PDF/DOCX/TXT/MD/HTML
- `metadata` (JSON string): `{"department": "engineering", "region": "eu"}`
- `source_key` (optional string): `"confluence:eng-runbook-42"`
- `visibility` (optional): `"tenant"` | `"restricted"`
- `acl_principals` (optional JSON array): `["role:eng_lead", "user:u_123"]`

**Response (`202 Accepted`):**
```json
{
  "document_id": "01945a21-8b10-7000-8000-000000000101",
  "version_id": "01945a21-8b14-7000-8000-000000000102",
  "version_number": 2,
  "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "job_id": "01945a21-8b19-7000-8000-000000000103",
  "status": "queued",
  "status_url": "/api/v1/ingestion-jobs/01945a21-8b19-7000-8000-000000000103"
}
```

### 3.2 Retrieval (`POST /api/v1/retrieve`)

**Request:**
```json
{
  "query": "What is our PostgreSQL failover RTO target?",
  "collection_ids": ["01945a00-0000-7000-8000-000000000010"],
  "mode": "hybrid",
  "fusion": {
    "strategy": "rrf",
    "rrf_k": 60
  },
  "candidate_top_n": 30,
  "top_k": 5,
  "rerank": {
    "enabled": true,
    "provider": "cohere",
    "model": "rerank-v3.5",
    "fallback_on_error": true
  },
  "filters": {
    "metadata": {
      "department": "engineering"
    }
  },
  "include_diagnostics": true
}
```

**Response (`200 OK`):**
```json
{
  "retrieval_run_id": "01945b00-1111-7000-8000-000000000201",
  "mode_used": "hybrid",
  "degraded": false,
  "passages": [
    {
      "retrieved_passage_id": "01945b00-1111-7000-8000-000000000202",
      "chunk_id": "01945a21-9999-7000-8000-000000000901",
      "document_id": "01945a21-8b10-7000-8000-000000000101",
      "document_version_id": "01945a21-8b14-7000-8000-000000000102",
      "collection_id": "01945a00-0000-7000-8000-000000000010",
      "content": "Primary PostgreSQL clusters maintain a target Recovery Time Objective (RTO) of 15 minutes via automated Patroni failover.",
      "source_location": {
        "page_start": 4,
        "page_end": 4,
        "section_path": ["Disaster Recovery", "Database Failover"],
        "char_start": 1240,
        "char_end": 1368
      },
      "metadata": {
        "department": "engineering",
        "title": "DR Runbook 2026"
      },
      "scores": {
        "dense_score": 0.84,
        "sparse_score": 14.21,
        "fused_score": 0.0328,
        "rerank_score": 0.96
      },
      "rank": 1
    }
  ],
  "diagnostics": {
    "total_latency_ms": 142,
    "dense_latency_ms": 28,
    "sparse_latency_ms": 19,
    "rerank_latency_ms": 68,
    "candidates_evaluated": 30
  }
}
```

### 3.3 Grounded Question Answering (`POST /api/v1/qa`)

**Request:**
```json
{
  "query": "What is our PostgreSQL failover RTO target?",
  "retrieval": {
    "collection_ids": ["01945a00-0000-7000-8000-000000000010"],
    "mode": "hybrid",
    "top_k": 5,
    "rerank": { "enabled": true }
  },
  "generation": {
    "provider": "anthropic",
    "model": "claude-sonnet-4",
    "max_output_tokens": 512,
    "temperature": 0.0,
    "insufficient_evidence_policy": "abstain_explicitly",
    "strict_citations": true
  }
}
```

**Response (`200 OK`):**
```json
{
  "query_id": "01945c00-2222-7000-8000-000000000301",
  "answer_id": "01945c00-2222-7000-8000-000000000302",
  "retrieval_run_id": "01945b00-1111-7000-8000-000000000201",
  "evidence_status": "sufficient",
  "answer_text": "The target Recovery Time Objective (RTO) for primary PostgreSQL clusters is 15 minutes using automated Patroni failover [1].",
  "citations": [
    {
      "citation_index": 1,
      "document_id": "01945a21-8b10-7000-8000-000000000101",
      "document_version_id": "01945a21-8b14-7000-8000-000000000102",
      "chunk_id": "01945a21-9999-7000-8000-000000000901",
      "retrieved_passage_id": "01945b00-1111-7000-8000-000000000202",
      "source_location": {
        "page_start": 4,
        "section_path": ["Disaster Recovery", "Database Failover"]
      },
      "attribution": "DR Runbook 2026 (v2, p. 4)",
      "verification_status": "verified"
    }
  ],
  "citation_verification": {
    "valid_count": 1,
    "invalid_count": 0,
    "all_citations_resolved": true
  },
  "usage": {
    "prompt_tokens": 640,
    "completion_tokens": 34
  },
  "latency_ms": {
    "retrieval_ms": 142,
    "generation_ms": 780,
    "total_ms": 935
  }
}
```

### 3.4 Readiness Probe (`GET /health/ready`)

**Response (`200 OK` or `503 Service Unavailable`):**
```json
{
  "status": "ready",
  "checks": {
    "postgresql": { "status": "up", "latency_ms": 3 },
    "qdrant": { "status": "up", "latency_ms": 5 },
    "redis": { "status": "up", "latency_ms": 2 },
    "object_storage": { "status": "up", "latency_ms": 8 }
  }
}
```
