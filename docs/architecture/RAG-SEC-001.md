# GROUNDLINE
## Security Architecture Specification

**Document ID:** RAG-SEC-001  
**Version:** 0.1.0  
**Status:** Approved — Project Owner Approved (2026-12-25)  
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
| **3. PostgreSQL SoR** | Mandatory `SET LOCAL app.current_tenant_id = '<uuid>'` inside transaction + `FORCE ROW LEVEL SECURITY` (`groundline_app` role has `NOSUPERUSER NOBYPASSRLS`, separate from `groundline_migrator`) | Missing `WHERE tenant_id` bugs, connection pool bleed, superuser/owner bypass |
| **4. Search & Object Storage** | Server-constructed Qdrant `Filter` (`tenant_id` + `acl_principals`) + Postgres hydration ACL revalidation + S3 prefix `tenants/{tenant_id}/...` | Cross-tenant vector leakage, stale ACLs, blob traversal |

### 3.2 RBAC Matrix (Baseline Roles)

| Role | Scope | Key Permissions |
|---|---|---|
| `org_admin` | Organization | Create/manage `Tenant`s within org |
| `tenant_admin` | Tenant | Manage users, roles, API keys, index configs, audit logs, all collections |
| `knowledge_admin` | Tenant / Collection | Manage collections, documents, permissions, reindexing, evaluation datasets/runs |
| `developer` | Tenant / Collection | Ingest documents, execute search/retrieve/QA, run evaluations, read diagnostics |
| `reader` | Assigned Collections | Execute search/retrieve/QA on authorized collections/documents only |
| `auditor` | Tenant (Read-only) | Read `audit_events` and evaluation/retrieval metadata (no raw corpus write) |

### 3.3 Document-Level Authorization Primitives (Release 1 Foundation vs. Release 5 Admin UI)

Document-level and collection-level authorization **security primitives are mandatory from Release 1** (reconciling FR-08 and Problem Statement #6), distinct from the Release 5 administrative web dashboard (`apps/dashboard`) UX:

- **Authorization Principals:** `AuthContext` resolves `principals: frozenset[str]` (`user:<uuid>`, `role:<name>`, `api_key:<uuid>`, `tenant:<uuid>`). If `principals` is empty or invalid, authorization **fails closed (`401`/`403`)**.
- **Effective-Principal Calculation (`CollectionGate AND DocumentGate`):**
  Every chunk/document access check evaluates two conjunctive gates identically in PostgreSQL hydration, Qdrant pre-filters, and `AuthContext`:
  1. **Collection Gate:** `Collection.visibility == "tenant"` **OR** `(ctx.principals ∩ Collection.acl_principals) != ∅`
  2. **Document Gate:** If `Document.inherit_collection_acl == true`, the document's effective ACL equals `(Collection.visibility, Collection.acl_principals)`; if `false`, it uses `(Document.visibility, Document.acl_principals)`. Access requires `effective_doc_visibility == "tenant"` **OR** `(ctx.principals ∩ effective_doc_acl_principals) != ∅`.
  - Because **both** gates must pass, a document inside a `restricted` collection can narrow access further via explicit overrides (`inherit_collection_acl = false`) **without ever escalating** visibility beyond its parent collection's authorized principals, and mixed principal types (e.g., `role:hr` on Collection + `user:alice` on Document) evaluate accurately.

#### Deterministic Authorization Truth Table

| Case | Collection State | Document State | `ctx.principals` (`P`) | Outcome |
|---|---|---|---|---|
| **1. Tenant-visible collection & doc** | `visibility="tenant"` | `visibility="tenant"` | Non-empty tenant `P` | **ALLOW** |
| **2. Restricted collection + inherited doc** | `visibility="restricted"`, `acl=C` | `inherit_collection_acl=true` | `P ∩ C != ∅` / `P ∩ C == ∅` | **ALLOW** if `P ∩ C != ∅`; else **DENY** |
| **3. Tenant collection + restricted doc** | `visibility="tenant"` | `inherit=false`, `visibility="restricted"`, `acl=D` | `P ∩ D != ∅` / `P ∩ D == ∅` | **ALLOW** if `P ∩ D != ∅`; else **DENY** |
| **4. Restricted collection + explicit doc override** | `visibility="restricted"`, `acl=C` | `inherit=false`, `visibility="restricted"`, `acl=D` | `(P ∩ C != ∅) AND (P ∩ D != ∅)` | **ALLOW** iff both match; else **DENY** (no escalation if doc sets `visibility="tenant"`) |
| **5. Empty principals** | Any | Any | `P == ∅` (or `acl == []` on restricted) | **DENY (fail closed)** |
| **6. Revoked group / role membership** | Restricted `role:eng` or doc `group:sec` | Inherited or explicit | Revoked principal removed from `P` (cache invalidated) | **DENY immediately** at Postgres hydration & next Qdrant query |
| **7. Collection ACL change on inherited docs** | `Collection.acl_principals` updated, `acl_version + 1` | `inherit_collection_acl=true` | Removed user's `P` | **DENY immediately** via Postgres hydration `CollectionGate`; async `acl_sync` updates Qdrant points |

- **Authorization-Aware Retrieval (Dual Enforcement):**
  1. At indexing time, `worker-ingestion` propagates `tenant_id`, `collection_id`, `collection_visibility`, `collection_acl_principals`, `visibility`, `acl_principals`, `acl_version`, and `status = "active"` into Qdrant chunk payloads.
  2. At retrieval time, `RetrievalFilterBuilder` injects mandatory Qdrant pre-filters enforcing `tenant_id == ctx.tenant_id`, `status == "active"`, `CollectionGate`, and `DocumentGate`. Client `filters.metadata` are isolated under `metadata.*` and cannot overwrite security keys.
  3. During chunk hydration, PostgreSQL **revalidates** authoritative `Collection` + `Document` ACLs, `Document.lifecycle_status == 'active'`, and `Document.current_version_id` *before* reranking or LLM context assembly.
- **Permission Revocation & Worker Propagation:** Revoking a role/API key purges its short-TTL Redis auth cache entry immediately; revoking collection/document ACLs increments `acl_version` in PostgreSQL (taking immediate effect at hydration) and enqueues Qdrant `acl_sync`. Workers propagate `tenant_id` via `SET LOCAL` and refuse execution on tenant mismatch.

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
- **Data Deletion & Retention Policy (FR-01 — Approved Policy — 2026-12-25):**
  - *Active Content Purge:* `DELETE /api/v1/documents/{id}` atomically marks `Document.lifecycle_status = 'deleting'` in PostgreSQL (immediately blocked by RLS and hydration revalidation), attempts synchronous Qdrant hide (`status = "deleting"`), and dispatches an async purge deleting Qdrant points, S3 raw objects, `chunks` rows, `RetrievedPassage`/`Citation` cached text snippets, and `EvaluationCase` references/cached answers tied to the deleted document.
  - *Audit Retention & Access Control:* `audit_events` retains non-content metadata (`document_id` or optional `HMAC-SHA256(tenant_salt, document_id)` pseudonymized token for strict erasure profiles, `actor_id`, `action`, `timestamp`, `trace_id`) for a configurable retention period (**approved default: `365 days`**, range `90–2555 days`). Retained audit records are restricted via RBAC (`audit:read`: `tenant_admin`, `auditor` only) and RLS.
  - *Temporary Outage Handling:* If PostgreSQL is unavailable, `DELETE` fails closed (`503`). If Qdrant or S3 is temporarily unavailable after Postgres commits `'deleting'`, the document remains hidden at hydration while `worker-ingestion` retries purge via `outbox_events`/`XAUTOCLAIM` and `IndexReconciliationWorker` sweeps orphans; `lifecycle_status` becomes `'deleted'` only after both Qdrant and S3 confirm deletion/404.
- **Evaluation Data Isolation (FR-09):** External LLM-as-judge providers are strictly **opt-in** per tenant/run (`external_judge_opt_in = false` default); local evaluation judges and deterministic retrieval/citation evaluation execute with zero outbound data egress.
- **Audit Events (FR-08):** `audit_events` is append-only (`INSERT` and `SELECT` only for `groundline_app`; `UPDATE`/`DELETE` revoked) recording authentication failures, tenant mismatch rejections, API key issuance/revocation, RBAC/ACL changes, document ingestion/deletion, and reindexing triggers.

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
2. **Cross-Tenant & Pool Isolation Tests:** Running strictly as non-privileged role `groundline_app` (`NOBYPASSRLS`), verify Tenant A cannot read, search, retrieve, QA, delete, or view diagnostics/eval runs for Tenant B across REST API, PostgreSQL RLS, Qdrant, and S3 keys, and verify pooled connection reuse from Tenant A -> Tenant B -> unset context yields zero data bleed.
3. **Authorization-Aware Retrieval Tests:** Restricted documents (`visibility="restricted"`) are excluded from dense, sparse, and hybrid retrieval *before* reranking and *before* LLM prompt assembly for unauthorized users within the same tenant.
4. **Filter Injection Tests:** Attempts to supply `tenant_id`, `acl_principals`, or `status` inside query `filters.metadata` cannot bypass tenant/ACL constraints.
5. **Upload Fuzzing Tests:** Spoofed extensions (e.g., `.exe` renamed `.pdf`), oversized payloads, and malformed archives fail safely with `400`/`413`/`415` and zero worker crashes.
6. **Secret Redaction Tests:** Logs, OTel spans, and RFC 9457 error responses never expose API keys, DB passwords, or raw authorization headers.
