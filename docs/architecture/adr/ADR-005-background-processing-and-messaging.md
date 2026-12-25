# ADR-005: Background Processing and Messaging

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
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

## Redis Streams Reliability & Effectively-Once Processing Model

Groundline explicitly treats Redis Streams as an **at-least-once transport**—it **never** claims exactly-once transport delivery. Instead, Groundline achieves **effectively-once business processing** by pairing Redis Streams delivery primitives with PostgreSQL ACID state transitions and idempotent worker operations:

1. **Redis Persistence:** Redis runs with Append-Only File persistence (`appendonly yes`, `appendfsync everysec`) plus periodic RDB snapshots. Because `appendfsync everysec` carries up to a ~1s crash window in Redis itself, Redis is **not** the durable System of Record—PostgreSQL is.
2. **Transactional Outbox Dispatch (`outbox_events`):** When `apps/api` accepts an upload or evaluation run, it writes `IngestionJob` (`status=queued`) and an `outbox_events` row inside the **same PostgreSQL ACID transaction**. After commit, it performs a fast-path `XADD` to Redis Streams and marks the outbox row dispatched.
3. **Consumer Groups & Acknowledgement Timing:** Workers consume via `XGROUP CREATE ... MKSTREAM` and `XREADGROUP`. A worker calls `XACK` **strictly after** PostgreSQL commits the final `ProcessingRun`/`DocumentVersion` transaction and Qdrant upserts succeed—never on read or mid-flight.
4. **Pending-Entry Recovery (`XAUTOCLAIM`):** Unacknowledged messages stay in the Consumer Group Pending Entries List (PEL). Healthy workers run a periodic recovery loop calling `XAUTOCLAIM` for entries idle longer than the worker lease/visibility threshold (e.g., `60,000 ms`, extended via heartbeat for large PDFs).
5. **Duplicate Delivery & Idempotent Processing:** Redeliveries (from `XAUTOCLAIM`, network retries, or outbox replay) are handled safely because:
   - Workers execute a conditional PostgreSQL Compare-And-Swap (`UPDATE ingestion_jobs SET status='running', attempt_count=attempt_count+1 WHERE id=:job_id AND status IN ('queued', 'retrying')` or reclaim after lease expiry). Jobs already marked `succeeded` are `XACK`ed immediately as no-ops.
   - `Chunk` IDs are deterministic (`uuid5(processing_run_id, chunk_index)`), Postgres writes use `ON CONFLICT DO NOTHING/UPDATE`, and Qdrant `upsert` overwrites identically by `chunk_id`.
6. **Retry Policy & Backoff:** Transient failures (429/5xx/provider timeout) transition the job to `retrying` with bounded attempts (`max_attempts = 5`) and exponential backoff + jitter (`next_attempt_at` scheduled via Postgres/delayed retry ZSET before re-`XADD`).
7. **Dead-Letter Handling & Poison Messages:**
   - Permanent errors (corrupt file, unsupported MIME, `DimensionMismatchError`) bypass retries, transition the job to `failed` immediately with structured `error_code`, and `XACK` the stream entry.
   - Messages exceeding `max_attempts` OR exceeding `XAUTOCLAIM`/`XPENDING` delivery count thresholds (poison messages causing repeated worker OOM/crashes) are quarantined into `groundline:dlq` (`XADD`) + marked `dead_lettered` in PostgreSQL, then `XACK`ed from the main stream with an alert emitted.
8. **Backpressure:**
   - Stream growth is bounded by `XTRIM ... MAXLEN ~` (only trimming acknowledged history or capped retention while Postgres outbox/jobs retain full history).
   - Workers bound in-flight concurrency via `XREADGROUP COUNT` + async semaphore and enforce per-tenant concurrency quotas (`max_active_jobs_per_tenant`) to prevent noisy-neighbor starvation.
   - API ingestion checks queue/outbox backlog thresholds and returns `429`/`503` (`Retry-After`) if extreme saturation occurs.
9. **Redis Outage Recovery:** If Redis is unreachable at API request time, the PostgreSQL transaction still commits `IngestionJob` + `outbox_events` safely (returning `202 Accepted` or bounded backpressure error). When Redis recovers, a background `OutboxRelayWorker` polls undispatched `outbox_events` (`dispatched_at IS NULL`) and `XADD`s them into Redis Streams; if Redis lost its in-memory stream entirely, any Postgres `IngestionJob` in `queued`/`running` past its lease is re-dispatched from the outbox/recovery sweeper with zero lost jobs.

## Operational Implications

- Redis runs with AOF persistence (`appendonly yes`, `appendfsync everysec`) enabled in Docker Compose / production.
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
