# ADR-009: Multi-Tenancy and Authorization

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `RAG-SEC-001`, `RAG-ERD-001`
- **Infrastructure Classification:** Required (Logical Isolation + Postgres RLS + Qdrant Pre-Filtering)

---

## Context

`RAG-PRD-001` Principle 5 ("no cross-tenant information leakage"), FR-04 (`Authorization scope` retrieval filter), FR-08 (Multi-Tenancy: tenant-scoped resources/collections/indexing, authorization-aware retrieval, API auth, RBAC, audit events, isolation tests, **fail closed when authorization context is missing or invalid**), and NFR-03 require rigorous multi-tenant isolation and permission enforcement throughout ingestion and retrieval.

## Problem Statement

How should Groundline isolate tenant data across PostgreSQL, Qdrant, Object Storage, and Redis, and how should authentication, RBAC, and document/collection authorization be enforced without creating operational unscalability?

## Decision Drivers

- **FR-08:** Fail closed whenever authorization context is missing, invalid, or mismatched.
- **Principle 5 & 9:** Zero cross-tenant leakage; permissions enforced *before* generation sees retrieved chunks.
- **NFR-04 / Cost:** Support hundreds to thousands of tenants efficiently without spinning up per-tenant databases/clusters by default.
- **Verification:** Must support automated tenant-isolation test suites.

## Alternatives Considered

### Option A: Shared Infrastructure with Defense-in-Depth Logical Isolation (App `AuthContext` + Postgres RLS + Mandatory Qdrant Payload Pre-Filters + Tenant S3 Prefixes) [PROPOSED]
- Single multi-tenant PostgreSQL schema protected by Row-Level Security (`SET LOCAL app.current_tenant_id`).
- Qdrant shared collections with `tenant_id` (`is_tenant=true`) + `acl_principals` mandatory pre-filters injected server-side from verified `AuthContext`.
- Optional future physical isolation tier (dedicated Qdrant collection / dedicated DB schema) routed via `TenantStorageRouter` for regulated enterprise tenants.

### Option B: Database-per-Tenant & Qdrant-Collection-per-Tenant for All Tenants
- Provision an isolated PostgreSQL database/schema and dedicated Qdrant collection for every tenant on onboarding.

### Option C: Application-Layer `WHERE tenant_id = ?` Filtering Only
- Rely solely on ORM `WHERE` clauses and optional search filters without DB RLS.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: Shared Infra + Defense-in-Depth (RLS + Pre-Filter)** | Scales smoothly to thousands of tenants; fast tenant onboarding (milliseconds); RLS protects against missing ORM `WHERE` bugs; Qdrant pre-filters run during HNSW traversal; leaves physical tier open for enterprise | Requires strict session-context discipline (`SET LOCAL` inside every DB transaction) and centralized filter builder enforcement |
| **B: DB-per-Tenant + Collection-per-Tenant** | Strong physical blast-radius separation | Migration fan-out nightmare across 1,000+ schemas; connection pool exhaustion in Postgres; HNSW memory fragmentation in Qdrant |
| **C: App-Only Filtering** | Simplest initial code | Single forgotten `WHERE` clause or filter bug causes catastrophic cross-tenant leakage |

## Operational Implications

- **Dual Authentication:**
  - Interactive / Enterprise SSO users authenticate via OIDC/JWT (`Authorization: Bearer <jwt>`).
  - Services / SDKs / AI Agents authenticate via scoped API Keys (`glk_<prefix>_<secret>`), stored as Argon2id/HMAC hashes with prefix lookup and per-key RBAC scopes + optional `allowed_collection_ids`.
- **RBAC Model:** Built-in roles (`org_admin`, `tenant_admin`, `knowledge_admin`, `developer`, `reader`, `auditor`) plus scoped permissions (`collections:read/write`, `documents:read/write/delete/admin`, `retrieve:execute`, `qa:execute`, `eval:read/write`, `api_keys:write`, `audit:read`).
- **Release 1 Minimum Viable Document-Level Authorization Primitives (FR-08 Reconciliation):**
  - Security primitives exist from **Release 1** (distinguished from the administrative web dashboard in Release 5):
    1. **Authorization Principals:** `AuthContext` resolves `principals: frozenset[str]` (`user:<uuid>`, `role:<name>`, `api_key:<uuid>`, `tenant:<uuid>`).
    2. **Collection & Document ACLs + Inheritance (`CollectionGate AND DocumentGate`):** Both `Collection` and `Document` carry `visibility` (`tenant` | `restricted`), `acl_principals` (`text[]`/`jsonb`), and `acl_version` (`int`). By default (`inherit_collection_acl = true`), a document inherits its parent `Collection`'s ACLs; setting `inherit_collection_acl = false` applies explicit document ACLs, while retrieval always enforces `CollectionGate AND DocumentGate` so a document inside a restricted collection can never escalate visibility beyond the collection (see `RAG-SEC-001` §3.3 for the full 7-case authorization truth table).
    3. **Qdrant Payload Filtering & Postgres Revalidation:** Indexed chunks carry `tenant_id`, `collection_id`, `collection_visibility`, `collection_acl_principals`, `visibility`, `acl_principals`, `acl_version`, and `status`. Retrieval injects mandatory Qdrant pre-filters (`CollectionGate AND DocumentGate`), and PostgreSQL hydration revalidates authoritative `Document`/`Collection` ACLs *before* reranking or LLM generation.
    4. **Permission Revocation & Worker Propagation:** Revoking a role/API key invalidates its short-TTL Redis auth cache entry immediately; revoking collection/document ACLs increments `acl_version` in PostgreSQL (taking effect immediately at hydration) and propagates to Qdrant asynchronously. Background workers propagate `tenant_id` via `SET LOCAL` and `collection_acl_principals`/`acl_principals`/`acl_version` into Qdrant payloads.

## Security Implications & PostgreSQL RLS Specification

- **Transaction-Scoped `SET LOCAL` & Connection Pool Isolation:**
  - Every tenant-scoped DB operation runs inside an explicit transaction executing `SET LOCAL app.current_tenant_id = '<uuid>';`. `SET LOCAL` automatically resets at transaction end (`COMMIT`/`ROLLBACK`), eliminating cross-tenant bleed across pooled `asyncpg` connections and enabling PgBouncer `transaction` pooling.
  - Pool configuration enforces `pool_reset_on_return='rollback'` as an extra safeguard.
- **Role Separation & Superuser Limitations:**
  - `groundline_migrator` owns tables and runs Alembic DDL migrations.
  - `groundline_app` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`) executes all API and worker runtime queries.
  - Because PostgreSQL superusers and `BYPASSRLS` roles ignore `FORCE ROW LEVEL SECURITY`, runtime services MUST NEVER connect with superuser or `BYPASSRLS` credentials.
- **Background Worker Context Propagation:**
  - Every `JobEnvelope` carries `tenant_id`. Workers open a `UnitOfWork` that verifies the job's `tenant_id`, executes `SET LOCAL app.current_tenant_id = :tenant_id`, and validates the target `DocumentVersion`/`IngestionJob` under RLS before touching S3 or Qdrant.
- **Complete Executable SQL Policy Design (Documentation Only):**

```sql
-- 1. Role separation (DDL migrator vs. non-privileged runtime role)
-- CREATE ROLE groundline_migrator NOINHERIT LOGIN PASSWORD '...';
-- CREATE ROLE groundline_app NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT LOGIN PASSWORD '...';

GRANT USAGE ON SCHEMA public TO groundline_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO groundline_app;
REVOKE UPDATE, DELETE ON audit_events FROM groundline_app;
GRANT SELECT, INSERT ON audit_events TO groundline_app;

-- 2. Enable + Force RLS on every tenant-scoped table (example: documents)
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;

-- 3. Permissive tenant-isolation policy (required so matching tenant rows are visible)
CREATE POLICY documents_tenant_permissive ON documents
    AS PERMISSIVE
    FOR ALL
    TO groundline_app
    USING (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    )
    WITH CHECK (
        tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    );

-- 4. Restrictive security policy (AND-combined with permissive policy; hides deleted rows)
CREATE POLICY documents_exclude_deleted_restrictive ON documents
    AS RESTRICTIVE
    FOR SELECT
    TO groundline_app
    USING (
        lifecycle_status <> 'deleted'
        OR NULLIF(current_setting('app.include_deleted', true), '')::boolean IS TRUE
    );
```

- **Why Both `PERMISSIVE` and `RESTRICTIVE` Policies Are Required:** PostgreSQL computes `(OR of PERMISSIVE policies) AND (AND of RESTRICTIVE policies)`. Without a `PERMISSIVE` policy, `RESTRICTIVE` alone evaluates `FALSE AND ... = FALSE` and blocks all rows even for the owning tenant.
- **Fail-Closed Guarantee:** When `app.current_tenant_id` is unset or empty, `NULLIF(..., '')` returns `NULL`, causing `tenant_id = NULL` to evaluate `UNKNOWN` (false)—zero rows read, zero rows written.
- **Automated Isolation Acceptance Tests (Mandatory CI Gate):**
  1. Connect as `groundline_app` without `SET LOCAL app.current_tenant_id` -> `SELECT` returns 0 rows; `INSERT`/`UPDATE`/`DELETE` fails with RLS violation.
  2. Insert Tenant A and Tenant B rows; execute `SELECT`, `UPDATE`, and `DELETE` under Tenant A context targeting Tenant B UUIDs -> 0 rows affected/returned.
  3. Reuse the exact same pooled connection sequentially from Tenant A transaction to Tenant B transaction -> verify zero stale `app.current_tenant_id` bleed.
  4. Verify worker job execution with mismatched `tenant_id` fails closed and emits an `AuditEvent`.

## Cost Implications

- Shared multi-tenant storage maximizes infrastructure utilization while preserving zero-cost tenant onboarding.

## Proposed Decision

Adopt **Defense-in-Depth Logical Multi-Tenancy** combining mandatory server-side `AuthContext` resolution, **PostgreSQL Row-Level Security**, **Qdrant mandatory `tenant_id` + `acl_principals` pre-filters**, and **tenant-prefixed S3/Redis keys**, with an abstraction (`TenantStorageRouter`) for optional enterprise physical isolation.

- **Why it fits:** Satisfies FR-08 fail-closed isolation, NFR-03 security, and NFR-04 scalability simultaneously.
- **Why alternatives were rejected/deferred:** App-only filtering lacks a safety net; DB-per-tenant creates severe connection/migration/HNSW overhead at scale.
- **Lock-in & Migration Path:** Pure PostgreSQL standard RLS + Qdrant payload filters; enterprise tenants needing dedicated physical storage can be migrated via `TenantStorageRouter` without API changes.

## Consequences

- Every DB repository test and integration test must exercise non-privileged DB roles (without `BYPASSRLS`) and include cross-tenant isolation negative tests (FR-08).
- Document ACL updates must asynchronously (and promptly) propagate updated `acl_principals` payloads to Qdrant points for that document.
