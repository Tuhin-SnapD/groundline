# ADR-005: Background Processing and Messaging

- **Status:** Proposed
- **Date:** 2026-12-15
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `ADR-002`
- **Infrastructure Classification:** Required (`Redis 7+` Streams & Selective Cache); Future (`Apache Kafka` KRaft)

---

## Context

`RAG-PRD-001` requires asynchronous document ingestion (FR-01, NFR-01), recoverable asynchronous processing with bounded retries and no silent failures (NFR-02, Section 13), evaluation runs (FR-09), and reindexing jobs (FR-03). The PRD technology table listed `Kafka` as an initial candidate for async processing and `Redis` for caching, while the architecture directive explicitly requires evaluating whether Kafka is justified for the initial platform vs. Redis Streams, RabbitMQ, or Redis-backed task queues.

## Problem Statement

Is Apache Kafka justified for Groundline's initial releases, or should Groundline use a leaner durable queuing mechanism backed by PostgreSQL job state and Redis Streams, while preserving a migration path to Kafka?

## Decision Drivers

- **Delivery Guarantees & Recovery (NFR-02):** At-least-once delivery, crash recovery, dead-letter handling, bounded retries with exponential backoff.
- **Idempotency & Ordering:** Safe duplicate processing and deterministic version ordering per document.
- **Operational Complexity & Portability (NFR-06):** Fast, reliable local Docker Compose startup and low operational burden for open-source adopters.
- **Horizontal Scaling (NFR-04):** Worker pools must scale horizontally without duplicate job execution.
- **Redis Caching:** Clear boundary between cacheable vs. non-cacheable data.

## Alternatives Considered

### Option A: Redis Streams (`XREADGROUP` / `XACK` / `XAUTOCLAIM`) + PostgreSQL Transactional Outbox/Job State [PROPOSED]
- PostgreSQL `ingestion_jobs` / `evaluation_runs` / `outbox_events` tables serve as the durable System of Record for job state.
- Redis Streams (`groundline:ingest`, `groundline:reindex`, `groundline:eval`, plus `groundline:dlq`) provide low-latency, horizontally scalable consumer-group dispatch behind `JobQueuePort`.
- Crash recovery uses `XAUTOCLAIM` on stale Pending Entries List (PEL) items + a Postgres outbox sweeper if Redis experienced transient downtime.

### Option B: Apache Kafka (KRaft Mode)
- Distributed partitioned commit log with consumer groups.

### Option C: RabbitMQ (AMQP)
- Dedicated message broker with exchanges, queues, acks, and DLX.

### Option D: Redis-Backed Python Task Queue (Celery / ARQ / Dramatiq)
- Framework-coupled task queue using Redis Lists/PubSub.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: Redis Streams + Postgres Outbox** | Reuses already-required Redis (zero extra broker!); consumer groups + `XACK` + `XAUTOCLAIM` handle worker crash recovery natively; Postgres Outbox guarantees zero lost jobs on Redis outage; simple Python `redis.asyncio` integration | Streams reside in Redis RAM (mitigated by Postgres SoR + `MAXLEN` trimming after ack); lacks Kafka's multi-TB long-term log replay or complex multi-consumer topic fan-out |
| **B: Apache Kafka (KRaft)** | Massive throughput, durable partitioned log, multi-consumer event replay | Heavy JVM footprint, complex partition rebalancing, topic management, and consumer-group lag ops for what are single-consumer *work queue* jobs (not event streaming) |
| **C: RabbitMQ** | Mature work-queue semantics, per-message acks, native DLX | Introduces an additional Erlang broker alongside Redis and Postgres |
| **D: Celery / Dramatiq** | Quick decorator ergonomics | Ties domain workers tightly to Celery/broker internals; weaker control over Postgres-backed transactional outbox and custom tenant fair-queuing |

## Kafka Justification Verdict

**Apache Kafka is NOT justified for the initial platform (Releases 1–5).**
Groundline's asynchronous workloads (parsing documents, generating embeddings, updating indexes, running evaluations) are **discrete, stateful work-queue jobs** where each job is processed once by a worker pool—not high-fanout streaming telemetry requiring long-term ordered log retention across independent subscriber services. Introducing Kafka in Release 1 adds substantial operational, memory, and local Compose complexity without solving a problem that PostgreSQL + Redis Streams cannot solve more cleanly.

Kafka becomes justified (**Future infrastructure**) only if Groundline later expands into multi-consumer event-driven pipelines (e.g., high-volume external webhook fan-out, real-time CDC connectors ingesting >10,000 docs/minute with replay semantics).

## Redis Caching Strategy (What Should & Should Not Be Cached)

- **SHOULD be cached in Redis:**
  1. **Rate-limiting / quota counters** (sliding-window / token-bucket per `tenant_id` and `api_key_id`).
  2. **API Key & RBAC lookup metadata** (short TTL: 30–60s; explicitly invalidated on key revocation or role update; falls back to PostgreSQL on cache miss/outage—never skips auth).
  3. **Read-through configuration objects** (`IndexConfiguration`, `RetrievalConfiguration` by immutable version ID).
  4. **Query embedding vectors** (strictly **tenant-scoped key** `emb:{tenant_id}:{model_version}:{sha256(query)}` with short TTL, avoiding cross-tenant timing side channels).
- **SHOULD NOT be cached in Redis:**
  1. **Retrieved passages or generated answers across requests:** Document ACLs, deletions, or version updates can change immediately; caching passages risks stale authorization leakage.
  2. **Authoritative job/document lifecycle state:** PostgreSQL is the sole SoR.
  3. **Raw secrets or unhashed API keys.**

## Operational Implications

- Redis runs with AOF persistence (`appendonly yes`) enabled in Docker Compose / production.
- Streams are trimmed (`XTRIM ... MINID` or `MAXLEN ~`) only after `XACK`; unacknowledged jobs remain inspectable in PEL.
- Per-tenant fair scheduling or concurrency limits can be enforced in `JobDispatcher` to prevent one tenant's 50,000-doc batch from starving other tenants (noisy-neighbor protection).

## Security Implications

- Stream payloads carry only opaque IDs (`job_id`, `tenant_id`, `traceparent`)—never raw document bytes or secrets.
- Every worker re-hydrates and validates `tenant_id` and `DocumentVersion` state from PostgreSQL (with RLS) before touching S3 or Qdrant.

## Cost Implications

- Eliminates Kafka broker cluster compute/storage costs (~2–4+ GB RAM locally; multi-broker cluster in prod) by leveraging the already-required Redis instance.

## Proposed Decision

Adopt **Redis Streams (`XREADGROUP` / `XACK` / `XAUTOCLAIM`) backed by a PostgreSQL Transactional Outbox & Job State Machine** behind a `JobQueuePort` abstraction, and designate **Apache Kafka (KRaft)** as **Future** infrastructure.

- **Why it fits:** Delivers at-least-once guarantees, crash recovery, DLQ routing, and horizontal worker scaling with minimal infrastructure footprint.
- **Why alternatives were rejected/deferred:** Kafka and RabbitMQ add unnecessary broker complexity at baseline; Celery couples domain code to framework state.
- **Lock-in & Migration Path:** Workers and API interact exclusively with `JobQueuePort` (`enqueue`, `consume`, `ack`, `nack_to_dlq`, `reclaim_stale`). Swapping to `KafkaQueueAdapter` or `RabbitMQAdapter` requires zero changes to `packages/ingestion` or `packages/evaluation`.

## Consequences

- Must implement an outbox/stale-job sweeper coroutine in `workers/` to recover `pending` Postgres jobs if Redis was briefly unreachable during API enqueue, and to `XAUTOCLAIM` stalled PEL messages.
- Must expose Redis Stream queue depth and DLQ size via Prometheus metrics (FR-10).
