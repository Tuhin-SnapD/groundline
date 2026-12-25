# ADR-008: Reranking Architecture

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `ADR-004`
- **Infrastructure Classification:** Optional (`API Reranker Adapters` or `Local Cross-Encoder Inference Sidecar`)

---

## Context

`RAG-PRD-001` FR-05 requires a provider-independent reranking interface that takes an initial candidate set, scores candidates for query relevance, returns a configurable top-K result set, preserves source metadata, captures ranking scores and latency, and supports reranking model configuration. NFR-04 requires independent scaling of reranking workloads.

## Problem Statement

How should Groundline execute cross-encoder / neural reranking so that it supports both cloud API rerankers and self-hosted models, scales independently under load, and degrades safely under timeouts or outages?

## Decision Drivers

- **FR-05:** Provider independence, configurable `top_n` -> `top_k`, score/latency recording (`RerankingRun`).
- **NFR-01 / NFR-04:** Latency budgeting (< 500 ms target profile for hybrid retrieval; independent scaling of CPU/GPU reranking workloads).
- **NFR-02:** Graceful handling of unavailable providers without unnecessary total search failure where policy permits fallback.
- **NFR-06:** Usable in local Docker Compose without mandatory GPU hardware.

## Alternatives Considered

### Option A: `RerankerPort` with Pluggable API Adapters + Optional Out-of-Process Cross-Encoder Inference Service (HTTP/TEI) [PROPOSED]
- `packages/reranking` defines `RerankerPort` (`rerank(query, candidates, top_k, config) -> RerankingResult`).
- Supports:
  1. Hosted API reranker adapters (e.g., Cohere Rerank, Jina, Voyage).
  2. Self-hosted cross-encoder adapter calling an external inference container (e.g., HuggingFace Text Embeddings Inference / ONNX HTTP service) via async HTTP.
  3. `NoOpReranker` (pass-through when reranking is disabled in `RetrievalConfiguration`).
- Includes configurable timeout budget and `fallback_on_error` policy (`degrade_to_retrieval_order` vs. `fail_closed`).

### Option B: In-Process PyTorch / SentenceTransformers Cross-Encoder Inside `apps/api`
- Load cross-encoder model weights directly into every FastAPI worker process.

### Option C: Hosted Reranker APIs Only
- Support only third-party SaaS reranking endpoints.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: `RerankerPort` + API & Sidecar Service** | Keeps `apps/api` slim (no multi-GB PyTorch/CUDA weights in API containers); enables independent GPU/CPU pod scaling (NFR-04); works locally via API or optional CPU sidecar; clean degradation policy | Requires one HTTP hop when calling a self-hosted reranker container |
| **B: In-Process Model in API** | Zero network hop | Bloats API image to multi-GB; blocks Python GIL/event loop on CPU inference; forces API pods to scale on GPU/RAM (violates NFR-04) |
| **C: API-only** | Zero local inference ops | Fails air-gapped/on-prem enterprise deployments requiring local models |

## Operational Implications

- `RetrievalConfiguration` defines `rerank_enabled`, `rerank_provider`, `rerank_model`, `initial_top_n` (e.g., 50), `final_top_k` (e.g., 10), `timeout_ms`, and `fallback_policy`.
- Self-hosted reranker containers (`reranker-sidecar`) scale independently on dedicated CPU/GPU nodes in Kubernetes; local Docker Compose places it behind the optional `local-models` profile (`--profile local-models`).
- Every invocation writes a `RerankingRun` record capturing `model`, `candidate_count`, `returned_count`, per-passage `rerank_score`, `latency_ms`, and `degraded` boolean.

## Security Implications

- **Authorization happens BEFORE reranking:** Only passages that already passed `tenant_id` and `acl_principals` pre-filtering in Qdrant reach the reranker.
- Reranking providers receive only query + authorized candidate passage texts (no cross-tenant leakage; tenant policy governs whether external SaaS rerankers are permitted).

## Cost Implications

- API rerankers carry per-request/token pricing with zero idle GPU cost; self-hosted sidecars optimize high-volume cost via dedicated GPU batching.

## Proposed Decision

Adopt **`RerankerPort` supporting both Hosted Reranker APIs and an Independent Cross-Encoder HTTP Inference Adapter**, with `NoOp` pass-through when disabled and explicit timeout/fallback policies.

- **Why it fits:** Cleanly satisfies FR-05, NFR-02, NFR-04, and NFR-06 without bloating `apps/api`.
- **Why alternatives were rejected/deferred:** In-process PyTorch violates NFR-04 and balloons API memory; API-only breaks private/local deployments.
- **Lock-in & Migration Path:** Swapping between Cohere/Jina/self-hosted BGE-reranker requires only changing `RetrievalConfiguration` (`rerank_provider`, `rerank_model`).

## Consequences

- Must define `RerankingRun` persistence and `degraded=true` flag propagation in `RetrievalResponse` and OTel spans.
- Must validate `initial_top_n >= final_top_k` in `RetrievalConfiguration` schemas.
