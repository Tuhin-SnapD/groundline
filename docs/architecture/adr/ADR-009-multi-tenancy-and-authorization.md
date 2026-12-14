# ADR-009: Multi-Tenancy and Authorization

- **Status:** Proposed
- **Date:** 2026-12-15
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
  - Services / SDKs / AI Agents authenticate via scoped API Keys (`glk_<prefix>_<secret>`), stored as SHA-256/Argon2id hashes with prefix lookup and per-key RBAC scopes + optional `allowed_collection_ids`.
- **RBAC Model:** Built-in roles (`org_admin`, `tenant_admin`, `knowledge_admin`, `developer`, `reader`, `auditor`) plus scoped permissions (`collections:read/write`, `documents:read/write/delete`, `retrieve:execute`, `qa:execute`, `eval:read/write`, `admin:keys`, `audit:read`).
- **Document/Collection ACLs:** Collections and documents carry `visibility` (`tenant`, `restricted`) and `acl_principals` (role/user/group identifiers). Chunk payloads in Qdrant mirror `acl_principals` so authorization is evaluated *inside* the vector/sparse query, never post-LLM.

## Security Implications

- **Fail-Closed Guarantee:** Database RLS policy evaluates `tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid` — when unset, `NULLIF` returns `NULL`, and `tenant_id = NULL` evaluates to `UNKNOWN`/false, returning **zero rows**! (Never default to a wildcard or admin bypass in app pools.)
- Explicit `AuditEvent` records are emitted for auth failures, cross-tenant rejection attempts, key creation/revocation, permission edits, and document deletions.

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
