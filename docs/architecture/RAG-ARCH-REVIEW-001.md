# GROUNDLINE
## Architecture Review Remediation Report & Final Issue Register

**Document ID:** RAG-ARCH-REVIEW-001  
**Version:** 0.2.0  
**Status:** Approved — Project Owner Approved (2026-12-25)  
**Authoritative Baseline:** `docs/product/RAG-PRD-001.md` (v0.1.0, Approved — Unmodified)  
**Scope:** Final consistency remediation and approval record across `RAG-ARCH-001`, `RAG-COMP-001`, `RAG-ERD-001`, `RAG-API-001`, `RAG-SEC-001`, and `ADR-001`–`ADR-011` (all `Status: Accepted`).

---

## 1. Remediation Summary Matrix (`REV-01` – `REV-07`)

| Finding ID | Review Area | Proposed Resolution | Impacted Documents | Status |
|---|---|---|---|---|
| **REV-01** | Document-Level Authorization & Release 1 Scope | Document-level authorization security primitives (principals, `CollectionGate AND DocumentGate` 7-case truth table, Qdrant pre-filters, Postgres hydration revalidation, worker propagation) are mandatory from **Release 1**; admin dashboard UI remains Release 5. | `RAG-ARCH-001`, `RAG-SEC-001`, `RAG-ERD-001`, `RAG-COMP-001`, `RAG-API-001`, `ADR-009` | Approved |
| **REV-02** | PostgreSQL–Qdrant Consistency Model | Synchronous Postgres SoR gate + async Qdrant convergence + periodic `worker-ingestion` reconciliation sweep, backed by 2 Mermaid failure sequence diagrams. | `RAG-ARCH-001`, `RAG-COMP-001`, `RAG-ERD-001`, `ADR-002`, `ADR-003` | Approved |
| **REV-03** | Redis Streams Reliability & Effectively-Once Semantics | Documented all 12 controls (AOF `everysec`, `outbox_events`, post-commit `XACK`, `XAUTOCLAIM`, CAS + deterministic `chunk_id`, exponential backoff, `groundline:dlq`, poison quarantine, backpressure, Redis outage recovery). | `ADR-005`, `RAG-ARCH-001` | Approved |
| **REV-04** | PostgreSQL RLS Hardening & Executable Policy Design | Corrected policy design to use `AS PERMISSIVE` tenant isolation + `AS RESTRICTIVE` non-deleted guardrails, `ENABLE` + `FORCE ROW LEVEL SECURITY`, `groundline_migrator` vs. `groundline_app` (`NOSUPERUSER NOBYPASSRLS`), `SET LOCAL` + PgBouncer transaction pooling, and 4 isolation acceptance tests. | `ADR-002`, `ADR-009`, `RAG-ERD-001`, `RAG-SEC-001` | Approved |
| **REV-05** | Retrieval Validation & 5-System Benchmark | Evaluated Qdrant sparse vs. OpenSearch across 7 enterprise dimensions (explicitly noting Qdrant's positional phrase limitation) and defined a 5-system comparison benchmark (`Dense`, `Sparse`, `Hybrid`, `Hybrid+Rerank`, `OpenSearch`) with aggregate improvement & per-category non-regression gates. | `ADR-003`, `ADR-004`, `RAG-ARCH-001` | Approved |
| **REV-06** | Evaluation Architecture & Deletion Retention | Checksummed datasets, graded relevance, deterministic vs. judge metric separation, regression thresholds, human review, opt-in external judge (`false` default), and deletion purge + non-content audit retention policy (`365d` approved configurable default, outage retry handling). | `RAG-ARCH-001`, `RAG-COMP-001`, `RAG-ERD-001`, `RAG-API-001`, `RAG-SEC-001` | Approved |
| **REV-07** | Open Questions Resolutions | All 8 open questions carry explicit Approved Decisions in `RAG-ARCH-001` §13 (Project Owner approved `2026-12-25`). | `RAG-ARCH-001`, `RAG-ERD-001`, `RAG-SEC-001` | Approved |

---

## 2. Final Issue Register

### 2.1 Resolved Cross-Document Inconsistencies

| Issue ID | Inconsistency Identified in Audit | Resolution Applied | Verified Across |
|---|---|---|---|
| **CON-01** | Qdrant payload field mismatch: `RAG-ARCH-001` §6.2 used `status == "indexed_active"` and `allowed_principals`, while §6.1/`RAG-SEC-001`/`ADR-003` used `status == "active"` and `acl_principals` (`acl_scope` in §6.1). | Standardized canonical Qdrant payload schema across all docs: `tenant_id`, `collection_id`, `document_id`, `document_version_id`, `index_config_id`, `collection_visibility`, `collection_acl_principals`, `visibility`, `acl_principals`, `acl_version`, `status` (`"active"` \| `"inactive"` \| `"deleting"`), `metadata.*`. | `RAG-ARCH-001`, `RAG-ERD-001`, `RAG-SEC-001`, `ADR-003`, `ADR-009` |
| **CON-02** | Reindex endpoint mismatch: `RAG-API-001` §2 defined `POST /api/v1/collections/{collection_id}/reindex`, while `RAG-API-001` §1.3 & `ADR-004` referenced `/indexes/reindex`. | Standardized canonical reindex endpoint to `POST /api/v1/collections/{collection_id}/reindex` everywhere. | `RAG-API-001`, `ADR-004` |
| **CON-03** | `Document.lifecycle_status == 'active'` referenced in `RAG-ARCH-001`/`RAG-COMP-001`, while `RAG-ERD-001` §4.1 only graphed `DocumentVersion.status`. | Added explicit `Document.lifecycle_status` state machine (`active` -> `deleting` -> `deleted`) alongside `DocumentVersion.status` in `RAG-ERD-001` §4.1. | `RAG-ERD-001`, `RAG-ARCH-001`, `RAG-COMP-001` |
| **CON-04** | Upload `metadata` vs. `extracted_metadata` vs. `Chunk.metadata` precedence unspecified in `RAG-ERD-001`. | Added `Document.user_metadata`, `DocumentVersion.upload_metadata`, and §4.3 precedence/merge table (`System/Reserved > upload_metadata > extracted_metadata -> Chunk.metadata`). | `RAG-ERD-001`, `RAG-COMP-001`, `RAG-ARCH-001` |
| **CON-05** | Compose profile, worker, and port naming variance (`--profile reranker` vs. `local-models`; `IngestionWorker`/`EvaluationWorker` vs. `worker-ingestion`/`worker-eval`; `EmbeddingPort`/`LLMPort` vs. `EmbeddingProviderPort`/`LLMProviderPort`). | Standardized Compose profiles (`core`, `observability`, `local-models` with `reranker-sidecar`, `opensearch`), workers (`worker-ingestion`, `worker-eval`), and ports (`EmbeddingProviderPort`, `LLMProviderPort`, `RerankerPort`, `VectorStorePort`, `SparseRetrieverPort`, `ObjectStoragePort`, `JobQueuePort`). | `RAG-ARCH-001`, `RAG-COMP-001`, `ADR-007`, `ADR-008`, `ADR-011` |
| **CON-06** | PostgreSQL RLS SQL snippet in `ADR-009` / `RAG-ERD-001` previously declared `AS RESTRICTIVE` without an `AS PERMISSIVE` policy (which denies all rows in PostgreSQL). | Updated to a complete executable pattern pairing `AS PERMISSIVE` tenant isolation with `AS RESTRICTIVE` deleted-row guardrail, `ENABLE` + `FORCE ROW LEVEL SECURITY`, and role grants. | `ADR-002`, `ADR-009`, `RAG-ERD-001` |

### 2.2 Remaining Design Risks

| Risk ID | Risk Description | Impact | Existing Mitigation | Owner / Trigger |
|---|---|---|---|---|
| **RSK-01** | Qdrant sparse vectors lack positional token indexes for exact phrase proximity/`slop` queries (`ADR-004`). | Medium | `SparseRetrieverPort` + 5-system Release 2 benchmark; escalate OpenSearch adapter if phrase slice fails non-regression gate. | Release 2 Benchmark |
| **RSK-02** | Stale or deleting Qdrant points under high mutation churn waste `top_n` candidate slots prior to Postgres hydration filtering. | Low–Medium | Synchronous best-effort Qdrant hide (`status="deleting"`), `top_n` oversampling, and periodic `worker-ingestion` reconciliation sweep. | Ingestion / Retrieval |
| **RSK-03** | Redis `appendfsync everysec` carries a ~1s crash loss window for stream entries on sudden Redis node failure. | Low | PostgreSQL `outbox_events` and `ingestion_jobs` remain durable SoR; `OutboxRelayWorker` replays undispatched jobs. | Platform Ops |
| **RSK-04** | Manual operational scripts executed with PostgreSQL superuser/`BYPASSRLS` credentials bypass `FORCE ROW LEVEL SECURITY`. | High (if misused) | Enforce `groundline_app` (`NOSUPERUSER NOBYPASSRLS`) for all runtime pools and run CI isolation tests as `groundline_app`. | Security / Platform Ops |
| **RSK-05** | Local/open-weights LLM judges (used by default when `external_judge_opt_in=false`) may diverge from human judgments. | Medium | Separate deterministic IR/citation metrics from judged metrics; support `human_review` calibration annotations. | Evaluation / Release 4 |

### 2.3 Project Owner Approval Record (2026-12-25)

| Decision Category | Items Signed Off | Current Status |
|---|---|---|
| **Architecture Decision Records** | `ADR-001` through `ADR-011` | **Accepted (2026-12-25)** |
| **Open Question Resolutions** | `OQ-1` through `OQ-8` in `RAG-ARCH-001` §13 (including Apache 2.0 license, `1:N` Org-Tenant, Release 1 doc ACL primitives, opt-in external eval judge, separate REST-backed MCP adapter) | **Approved (2026-12-25)** |
| **NFR-01 Performance Profile & Benchmark Gates** | `RAG-ARCH-001` §8.2 (`500k` skewed chunks, `3` independent passing runs, concurrent ingestion+query, `P95 < 100 ms` / `< 500 ms` targets) and `ADR-004` 5-system non-regression gates | **Approved (2026-12-25)** |
| **Deletion & Audit Retention Policy** | `365-day` configurable `audit_events` retention default (`90–2555d`), `document_id` retention / optional `HMAC-SHA256` pseudonymization (`RAG-ERD-001` §6, `RAG-SEC-001` §6) | **Approved (2026-12-25)** |
