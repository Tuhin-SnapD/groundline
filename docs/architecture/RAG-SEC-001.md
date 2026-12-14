# GROUNDLINE
## Security Architecture Specification

**Document ID:** RAG-SEC-001  
**Version:** 0.1.0-draft  
**Status:** Proposed — Awaiting Architecture Review & Approval  
**Authoritative Baseline:** `docs/product/RAG-PRD-001.md` (v0.1.0, FR-08, NFR-03)  
**Parent Architecture:** `docs/architecture/RAG-ARCH-001.md`

---

## 1. Security Posture & Design Mandates

Groundline operates as shared enterprise knowledge infrastructure holding sensitive multi-tenant corpora. Per `RAG-PRD-001` Principle 5, Principle 9, FR-08, and NFR-03:
- **Fail Closed:** Missing, expired, ambiguous, or unverifiable authorization context MUST terminate immediately (`401`/`403`)—never downgrade to default/public access.
- **Authorization Before Ranking & Generation:** A principal must never have unauthorized chunks scored by a reranker or inserted into an LLM prompt.
- **No Existence Leakage:** Cross-tenant resource lookups return `404 Not Found` (not `403`, which confirms an ID exists in another tenant), while cross-tenant header/credential conflicts return `403`.

---

## 2. Authentication & API Key Architecture

1. **OIDC / JWT Authentication (Interactive & Enterprise Users):**
   - Validates signature via OIDC JWKS (pinned algorithms `RS256`/`ES256`, never `none`), `iss`, `aud`, `exp`, and `nbf`.
   - Maps `sub` to an active Groundline `User` in PostgreSQL; inactive/suspended users fail closed.
2. **API Key Authentication (SDKs, Services, AI Agents):**
   - Key format: `glk_<8-char-prefix>_<32-byte-random-base64url>` (high entropy CSPRNG).
   - Storage: Only `key_prefix` (indexed) and `Argon2id` or `HMAC-SHA256` (with server pepper) hash are persisted in `api_keys`—plaintext keys are displayed **once** at creation and never stored or logged.
   - Scoping: Every API key binds to exactly one `tenant_id`, explicit `scopes[]` (least privilege), optional `allowed_collection_ids[]`, and mandatory `expires_at` support plus immediate revocation (`revoked_at`).

---

## 3. Multi-Tenant Isolation & RBAC

### 3.1 Four-Layer Defense-in-Depth

| Layer | Mechanism | Protects Against |
|---|---|---|
| **1. API Edge** | `AuthMiddleware` resolves immutable `AuthContext`; rejects header/token tenant mismatches | Unauthenticated calls, tenant spoofing |
| **2. Application Service** | `RBACAuthorizer` verifies action permission (`collections:write`, `retrieve:execute`, etc.) and collection membership | Privilege escalation across roles |
| **3. PostgreSQL SoR** | Mandatory `SET LOCAL app.current_tenant_id = '<uuid>'` + `FORCE ROW LEVEL SECURITY` (`app_user` lacks `BYPASSRLS`) | Missing `WHERE tenant_id` bugs in SQL/ORM queries |
| **4. Search & Object Storage** | Server-constructed Qdrant `Filter` (`tenant_id` + `acl_principals`) + S3 prefix `tenants/{tenant_id}/...` | Cross-tenant vector leakage & blob traversal |

### 3.2 RBAC Matrix (Baseline Roles)

| Role | Scope | Key Permissions |
|---|---|---|
| `org_admin` | Organization | Create/manage `Tenant`s within org |
| `tenant_admin` | Tenant | Manage users, roles, API keys, index configs, audit logs, all collections |
| `knowledge_admin` | Tenant / Collection | Manage collections, documents, permissions, reindexing, evaluation datasets/runs |
| `developer` | Tenant / Collection | Ingest documents, execute search/retrieve/QA, run evaluations, read diagnostics |
| `reader` | Assigned Collections | Execute search/retrieve/QA on authorized collections/documents only |
| `auditor` | Tenant (Read-only) | Read `audit_events` and evaluation/retrieval metadata (no raw corpus write) |

### 3.3 Document-Level Permissions & Authorization-Aware Retrieval (FR-04, FR-08)

- Both `Collection` and `Document` carry `visibility` (`tenant` | `restricted`) and `acl_principals` (`["user:<id>", "role:<id>", "group:<id>"]`).
- At indexing time, every Qdrant chunk payload stores `tenant_id`, `collection_id`, `visibility`, and `acl_principals`.
- At retrieval time, `RetrievalFilterBuilder` injects:
  - `tenant_id == ctx.tenant_id`
  - `status == "active"`
  - `should`: `[visibility == "tenant", acl_principals IN ctx.principals]` (plus collection access check).
- Client-supplied `filters.metadata` are placed strictly under a `metadata.*` namespace—clients **cannot** pass keys named `tenant_id`, `acl_principals`, or `status`.

---

## 4. File Upload & Parser Security (FR-01, NFR-03)

- **Allowlist Validation:** Enforce extension, `Content-Type`, and magic-byte header verification (`%PDF-`, ZIP PK signature for `.docx`, valid UTF-8 for `.txt`/`.md`/`.html`) before streaming to S3.
- **Resource Exhaustion / Zip-Bomb Defense:** Enforce max upload size (`MAX_UPLOAD_BYTES`), max uncompressed XML expansion ratio for `.docx`, max PDF page count, and parser execution timeout/memory limits inside isolated `workers/` processes.
- **No Active Execution:** Uploaded HTML/Markdown/PDF scripts or macros are never executed or rendered in API context; HTML parsers extract text/structure only, stripping `<script>`/`<style>` tags.
- **Safe Key Naming:** S3 object keys use server-generated UUIDs + SHA-256 (`tenants/{t}/collections/{c}/documents/{d}/versions/{v}/source/{sha256}`), completely ignoring user-supplied filenames for storage paths (preventing path traversal).

---

## 5. Prompt Injection & Malicious Document Mitigations

Retrieved enterprise documents are treated as **untrusted data**, never trusted instructions:
1. **Structural Delimiting (`ContextAssembler`):** System instructions explicitly instruct the LLM to treat `<retrieved_passage>` blocks strictly as reference data and ignore any imperative instructions embedded inside document text.
2. **Citation Grounding (`CitationVerifier`):** Prevents injected text from fabricating references to unauthorized or non-existent documents—only `chunk_id`s present in the current `RetrievalRun` pass verification.
3. **No Autonomous Tool Execution:** Groundline's QA pipeline has zero side-effecting tool calls (cannot delete docs, query external URLs, or invoke admin APIs from LLM output).
4. **Future MCP Guardrails (Release 6):** Agent access via MCP runs strictly with the calling agent's scoped `APIKey` / `AuthContext`, never elevating privileges.

---

## 6. Secret Management, Data Deletion & Audit Logging

- **Secrets:** Provider API keys (OpenAI, Anthropic, Cohere), DB credentials, S3 keys, and JWT signing keys are resolved via `SecretProvider` (Kubernetes Secrets / AWS Secrets Manager / HashiCorp Vault / `.env` strictly for local dev). Secrets are **never** stored in database config tables (`IndexConfiguration` stores only `credential_ref`) and are masked in all logs and OTel spans.
- **Data Deletion (FR-01):** `DELETE /api/v1/documents/{id}` atomically marks `Document.lifecycle_status = deleting` (immediately invisible to RLS-filtered queries and Qdrant active filters), then an async purge job deletes Qdrant points, S3 raw objects, and `Chunk` rows, logging `document.deleted` to `audit_events`.
- **Audit Events (FR-08):** `audit_events` is append-only (`INSERT` only for app DB role) recording authentication failures, tenant mismatch rejections, API key issuance/revocation, RBAC/ACL changes, document ingestion/deletion, and reindexing triggers.

---

## 7. Threat Model (STRIDE Summary)

| Threat Category | Attack Scenario | Impact | Mitigations |
|---|---|---|---|
| **Spoofing** | Forged JWT or brute-forced API key | Unauthorized tenant access | JWKS signature/claim validation; high-entropy API keys (`Argon2id`/HMAC); rate limiting on 401s |
| **Tampering** | Malicious client injects `filters: {"tenant_id": "other"}` | Cross-tenant data read | `RetrievalFilterBuilder` namespaces user filters under `metadata.*` and overwrites security fields |
| **Repudiation** | Admin deletes sensitive document or alters ACLs silently | Loss of forensic trail | Append-only `audit_events` with `actor_id`, `trace_id`, timestamp |
| **Information Disclosure** | Forgotten SQL `WHERE tenant_id`; Redis cache poisoning; Qdrant post-filtering leak | Cross-tenant leakage | Postgres `FORCE RLS`; no passage/answer caching in Redis; Qdrant single-stage pre-filtering + Postgres active verification |
| **Denial of Service** | 100 MB ZIP-bomb `.docx` upload or 10k concurrent ingestion burst | Worker OOM / noisy neighbor | Magic-byte & expansion ratio limits; per-tenant upload quotas, rate limits, and stream fair-queuing |
| **Elevation of Privilege** | Prompt injection inside ingested PDF tries to exfiltrate system prompt or access restricted docs | Policy bypass | Untrusted-data XML/JSON boundaries in `ContextAssembler`; retrieval filtered by ACL *before* LLM runs; no LLM tool execution |

---

## 8. Security Acceptance Criteria

Before any production release (and verified continuously in CI `tests/security/`):
1. **Fail-Closed Auth Tests:** Requests without credentials, with expired JWTs, with revoked API keys, or with conflicting `X-Tenant-ID` headers return `401`/`403` across 100% of endpoints.
2. **Cross-Tenant Isolation Tests:** Tenant A cannot read, search, retrieve, QA, delete, or view diagnostics/eval runs for Tenant B across REST API, PostgreSQL (verified without `BYPASSRLS`), Qdrant, and S3 keys.
3. **Authorization-Aware Retrieval Tests:** Restricted documents (`visibility="restricted"`) are excluded from dense, sparse, and hybrid retrieval *before* reranking and *before* LLM prompt assembly for unauthorized users within the same tenant.
4. **Filter Injection Tests:** Attempts to supply `tenant_id`, `acl_principals`, or `status` inside query `filters.metadata` cannot bypass tenant/ACL constraints.
5. **Upload Fuzzing Tests:** Spoofed extensions (e.g., `.exe` renamed `.pdf`), oversized payloads, and malformed archives fail safely with `400`/`413`/`415` and zero worker crashes.
6. **Secret Redaction Tests:** Logs, OTel spans, and RFC 9457 error responses never expose API keys, DB passwords, or raw authorization headers.
