# ADR-001: Application Architecture and Service Boundaries

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `RAG-COMP-001`
- **Infrastructure Classification:** Required (`apps/api`, `workers/`)

---

## Context

Groundline (`RAG-PRD-001`) must deliver an API-first enterprise RAG platform spanning document ingestion, multi-format parsing, chunking, embedding generation, hybrid retrieval, reranking, grounded LLM generation, citation verification, multi-tenancy, and evaluation. It must support independent workload scaling (NFR-04), strict domain modularity (NFR-05), low API platform overhead (NFR-01: P95 < 100 ms excluding provider execution), and reproducible local Docker execution (NFR-06).

## Problem Statement

How should Groundline organize its Python backend runtime processes and internal code boundaries to balance development velocity, local operability, low query latency, and independent workload scaling without premature distributed systems complexity?

## Decision Drivers

- **NFR-01:** Low API platform overhead (< 100 ms P95) and non-blocking batch ingestion.
- **NFR-04:** Independent scaling of API, document processing workers, embedding workloads, retrieval, and reranking.
- **NFR-05:** Typed Python code, modular domain boundaries, explicit interfaces, dependency injection.
- **NFR-06:** Reproducible local development via Docker Compose.
- **Section 5 Guidance:** Evaluate a modular monolith before introducing microservices.

## Alternatives Considered

### Option A: Modular Monolith API (`apps/api`) + Dedicated Async Workers (`workers/`) [PROPOSED]
- FastAPI application hosting REST endpoints (`/api/v1/*`) and orchestrating domain packages (`packages/core`, `ingestion`, `processing`, `embeddings`, `retrieval`, `reranking`, `generation`, `evaluation`) through explicit `Protocol` ports and dependency injection.
- Separate worker runtime (`workers/`) importing the same domain packages to execute async ingestion, chunking, embedding, indexing, reindexing, and evaluation workloads.

### Option B: Fine-Grained Microservices from Day One
- Separate HTTP/gRPC services for Tenants, Ingestion, Processing, Embeddings, Retrieval, Reranking, Generation, and Evaluation, each with its own codebase/database schema.

### Option C: Single Monolithic API Process with In-Process Background Tasks
- FastAPI `BackgroundTasks` executing document parsing and embedding inside API server memory.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: Modular Monolith + Workers** | Zero internal network hops on retrieval/QA; single transactional DB boundary; clean Python package isolation; workers scale independently; easy Docker Compose startup | Discipline required to prevent cross-package direct DB imports; shares Python runtime version across monolith packages |
| **B: Microservices** | Independent language/deployment lifecycles per service | High operational overhead (service discovery, distributed tracing, contract versioning, distributed transactions/outbox across 8 services); extra serialization latency hurts NFR-01 |
| **C: Monolith Only (`BackgroundTasks`)** | Minimal deployment topology | Heavy PDF/DOCX parsing and batch embeddings starve API event loop and lose jobs on pod restart (violates NFR-01, NFR-02, NFR-04) |

## Operational Implications

- Local development runs two Python containers (`api` and `worker`) sharing the same domain codebase, dramatically simplifying debugging, migrations, and integration tests.
- In Kubernetes, `api` and `worker-*` deployments scale via independent HPAs (CPU/RPS for API; Redis Stream queue depth for workers).
- Boundary enforcement (via import-linter / architectural tests in CI) prevents `packages/retrieval` from importing `packages/ingestion` internals.

## Security Implications

- Centralized `AuthMiddleware` and `AuthContext` injection at the single API edge eliminate inconsistent auth verification across multiple internal microservices.
- Workers never accept external HTTP traffic; they consume validated job payloads referencing PostgreSQL records and verify `tenant_id` scoping on every operation.

## Cost Implications

- Significantly lower baseline compute, memory, and CI/CD cost compared to 6–8 microservice containers and network meshes.
- Independent worker scaling ensures CPU/memory-heavy ingestion workers scale down to zero or minimum replicas when idle without starving API pods.

## Proposed Decision

Adopt a **FastAPI Modular Monolith (`apps/api`) paired with Dedicated Asynchronous Worker Processes (`workers/`)**, backed by strictly bounded domain packages under `packages/`.

- **Why it fits:** Satisfies NFR-01 (no internal RPC hop on retrieval/QA), NFR-04 (async ingestion/eval workers scale independently), NFR-05 (typed ports/DI), and NFR-06 (lean Docker Compose).
- **Why alternatives were rejected/deferred:** Microservices add premature operational and latency tax; in-process `BackgroundTasks` violates durability (NFR-02) and scaling isolation (NFR-04).
- **Lock-in & Migration Path:** Domain logic lives in `packages/*` behind `Protocol` interfaces. When a specific workload (e.g., `reranking` GPU inference or `evaluation` runner) requires an isolated deployment or non-Python runtime, an adapter implementing its port (`RerankerPort`, `EvaluatorPort`) can route over HTTP/gRPC to an extracted service without altering callers.

## Consequences

- Must enforce package dependency rules in CI (e.g., `core` <- domain packages <- `apps/api` / `workers/`).
- Synchronous ingestion calls must strictly stop at validating, storing raw bytes, persisting job state, and enqueueing to Redis Streams.
- Future services (e.g., `apps/dashboard` or `MCP server`) integrate cleanly as clients of `/api/v1/*` or thin wrappers over domain ports.
