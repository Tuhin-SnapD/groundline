# ADR-007: Embedding and LLM Provider Abstraction

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `RAG-COMP-001`
- **Infrastructure Classification:** Required (`EmbeddingProviderPort` & `LLMProviderPort` adapters); Optional local runtime (`Ollama` / OpenAI-compatible)

---

## Context

`RAG-PRD-001` Principle 4 requires provider independence ("avoid permanent dependency on one LLM or embedding vendor"). FR-03 mandates pluggable embedding providers, model/dimension compatibility validation, batch embedding, retry handling, model version tracking, and reindexing support when models change. FR-06 mandates configurable LLM providers, prompt templates, context-window management, token/latency tracking, and generation error handling.

## Problem Statement

How should Groundline abstract external and local embedding/LLM providers so callers remain vendor-agnostic while guaranteeing strict dimension safety, reproducible model versioning, resilience, and accurate cost/latency telemetry?

## Decision Drivers

- **Principle 4 & FR-03 / FR-06:** Zero hard-coding to OpenAI, Anthropic, or any single vendor.
- **FR-03:** Prevent silent dimension mismatches or mixing vectors from different embedding models in the same index.
- **NFR-02:** Bounded retries with exponential backoff, timeouts, and circuit-breaking when providers degrade.
- **FR-09 / FR-10:** Capture `model_name`, `model_version`, `prompt_tokens`, `completion_tokens`, and `latency_ms` uniformly.

## Alternatives Considered

### Option A: Explicit Domain Ports (`EmbeddingProviderPort`, `LLMProviderPort`) + Native Provider Adapters (`openai`, `anthropic`, `ollama` / `openai_compatible`) + `ModelRegistry` [PROPOSED]
- Define strict Python `Protocol` interfaces in `packages/embeddings` and `packages/generation` returning normalized typed response objects (`EmbeddingBatchResult`, `LLMGenerationResult`).
- Maintain a `ModelProfile` / `IndexConfiguration` validation layer checking `provider`, `model_id`, `model_version`, `dimensions`, and `max_context_tokens`.
- Wrap all outbound provider calls in shared resilience policies (`Timeout`, `RetryPolicy`, `CircuitBreaker`).

### Option B: Direct `LiteLLM` / Third-Party Universal Router Library as Core Domain Coupling
- Use a third-party multi-provider SDK directly across domain packages without Groundline-owned ports.

### Option C: Vendor-Specific Direct Calls (e.g., OpenAI SDK Everywhere)
- Use the `openai` SDK directly for both embeddings and generation.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: Domain Ports + Focused Adapters** | Full control over error categorization (`rate_limit`, `timeout`, `auth`, `invalid_request`), dimension validation, OpenTelemetry spans, and zero-dependency core tests via fake/mock adapters | Requires maintaining thin adapter classes per provider family (OpenAI, Anthropic, Ollama/OpenAI-compatible) |
| **B: Direct `LiteLLM` Coupling** | Broad model coverage immediately | Heavy transitive dependency tree, opaque exception normalization, harder to enforce strict Groundline `IndexConfiguration` dimension contracts; note: a `LiteLLMAdapter` can still implement `LLMProviderPort` optionally! |
| **C: OpenAI-only** | Minimal code initially | Violates PRD Principle 4 & FR-06 (Anthropic / local providers explicitly listed) |

## Operational Implications

- **Embedding Dimension Guardrail:** `IndexConfiguration` pins `(embedding_provider, embedding_model, embedding_model_version, embedding_dimensions)`. On startup/config creation and before Qdrant upsert, `EmbeddingService` verifies that returned vector lengths equal `embedding_dimensions`; mismatches fail fast rather than corrupting indexes.
- **Zero-Downtime Model Migration:** Changing an embedding model creates a new `IndexConfiguration` version, triggers an async shadow reindex across `DocumentVersion`s into a matching Qdrant namespace/named vector, and swaps the collection's active `IndexConfiguration` atomically upon completion.
- **Resilience:** Provider adapters classify errors into `TransientProviderError` (429, 502/503/504, timeout -> retry with jitter), `ConfigurationError` (401/403/404/dimension mismatch -> fail fast, no retry), and `ContentPolicyError`.

## Security Implications

- Provider API keys are resolved via `SecretProvider` (env/Vault/K8s Secrets), never stored in plaintext inside `IndexConfiguration` or `RetrievalConfiguration` JSON rows (which store only `credential_ref` / provider key alias).
- Tenant isolation for local vs. cloud providers can be enforced via tenant-level allowed-provider policies (`RAG-SEC-001`).

## Cost Implications

- Batching (`batch_size` configurable per provider) reduces HTTP overhead and embedding API round-trips.
- Token accounting (`prompt_tokens`, `completion_tokens`, `embedding_tokens`) is emitted on every call to OTel metrics and persisted on `Answer` / `ProcessingRun` for chargeback and budget control.

## Proposed Decision

Implement **Groundline-owned `EmbeddingProviderPort` and `LLMProviderPort` interfaces** with first-class thin adapters for **OpenAI**, **Anthropic** (LLM), and **Ollama / OpenAI-compatible** endpoints (covering vLLM, TGI, Azure OpenAI, Bedrock gateways, and local models), governed by `IndexConfiguration` dimension validation and shared retry/circuit-breaker policies.

- **Why it fits:** Directly satisfies Principle 4, FR-03, FR-06, NFR-02, and FR-10 while keeping domain packages dependency-light and testable.
- **Why alternatives were rejected/deferred:** Vendor lock-in violates the PRD; heavy third-party wrapper libraries introduce opaque failure modes (though an optional `LiteLLMAdapter` remains easy to plug behind the same port later).
- **Lock-in & Migration Path:** Switching models or vendors is a configuration change (`IndexConfiguration` / `GenerationConfiguration`) + automated async reindex for embeddings.

## Consequences

- Must define canonical error taxonomy and provider capability metadata (`supports_dimensions_param`, `max_batch_size`, `max_context_tokens`).
- Local Docker Compose can include an optional `ollama` profile for completely offline evaluation and testing.
