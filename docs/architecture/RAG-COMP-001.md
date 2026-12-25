# GROUNDLINE
## Component Specification

**Document ID:** RAG-COMP-001  
**Version:** 0.1.0  
**Status:** Approved — Project Owner Approved (2026-12-25)  
**Authoritative Baseline:** `docs/product/RAG-PRD-001.md` (v0.1.0)  
**Parent Architecture:** `docs/architecture/RAG-ARCH-001.md`

---

## 1. Purpose & Dependency Rules

This document specifies the responsibilities, public interfaces, dependencies, I/O contracts, data ownership, failure behaviors, and scaling characteristics of every Groundline module.

### 1.1 Allowed Package Dependency DAG

```text
apps/api ─────────┐
                  ├──► packages/{ingestion,processing,embeddings,retrieval,reranking,generation,evaluation}
workers/ ─────────┘          │
                             ▼
                       packages/core  (AuthContext, Tenancy, Config, Errors, Telemetry, Ports)

packages/sdk-python ──► (Standalone HTTP Client; zero dependency on server packages)
```

**Strict Architectural Rules:**
1. Domain packages (`ingestion`, `processing`, `embeddings`, `retrieval`, `reranking`, `generation`, `evaluation`) **must never** import ORM models or private repositories belonging to another domain package; cross-domain coordination happens via `Protocol` ports or orchestrators in `apps/api` / `workers/`.
2. Every external dependency (PostgreSQL, Qdrant, OpenSearch, Redis, S3/MinIO, OpenAI, Anthropic, Ollama, Rerankers) sits behind an explicit Python `Protocol`.
3. `AuthContext` is a mandatory parameter on all tenant-scoped service methods (never optional, never implicitly defaulted).

---

## 2. Core Kernel (`packages/core`)

- **Responsibilities:** `AuthContext`, tenant/org/user/role/APIKey management, RBAC evaluation, `AuditEvent` emission, shared domain exceptions, `RetryPolicy` & `CircuitBreaker`, `SecretProvider`, `Telemetry` initialization, and PostgreSQL RLS session binding (`set_tenant_context`).
- **Public Interfaces:**
  - `AuthResolverPort.resolve(credential: str) -> AuthContext`
  - `RBACAuthorizer.authorize(ctx: AuthContext, permission: Permission, resource: ResourceScope | None) -> None`
  - `AuditLoggerPort.record(event: AuditEventCreate) -> None`
  - `UnitOfWorkPort.session(ctx: AuthContext) -> AsyncContextManager[TenantDBSession]`
  - `JobQueuePort.enqueue(stream: str, payload: JobEnvelope) -> str`
- **Dependencies:** PostgreSQL (`organizations`, `tenants`, `users`, `roles`, `api_keys`, `audit_events`, `outbox_events`), Redis (auth metadata cache, rate limiter, Streams).
- **Data Ownership:** Owns identity, tenancy, RBAC, and audit tables.
- **Failure Behavior:** Fails closed (`AuthenticationError` -> 401, `AuthorizationError` -> 403) if credential or tenant context is invalid/missing or DB/RLS binding fails. Redis cache unavailability falls back cleanly to PostgreSQL for auth checks.
- **Scaling:** Stateless library imported by `apps/api` and `workers/`.

---

## 3. Ingestion (`packages/ingestion`)

- **Responsibilities:** File upload validation (extension, MIME, magic bytes, max size), SHA-256 content fingerprinting, duplicate detection, `Document` & `DocumentVersion` lifecycle creation, raw object streaming to S3/MinIO, `IngestionJob` creation, document deletion & reindexing orchestration.
- **Public Interfaces:**
  - `IngestionService.ingest_document(ctx: AuthContext, cmd: IngestDocumentCommand) -> IngestionAcceptedResult`
  - `IngestionService.get_job_status(ctx: AuthContext, job_id: UUID) -> IngestionJobView`
  - `IngestionService.delete_document(ctx: AuthContext, document_id: UUID, mode: DeleteMode) -> DeletionResult`
  - `IngestionService.trigger_reindex(ctx: AuthContext, cmd: ReindexCommand) -> ReindexJobResult`
  - `ObjectStoragePort` (`put_object`, `get_object_stream`, `delete_object`, `head_object`)
- **I/O Contract:**
  - *Input (`IngestDocumentCommand`):* `collection_id`, `source_key`, `filename`, `content_type`, `byte_stream`, `upload_metadata: dict`, `visibility`, `inherit_collection_acl`, `acl_principals`, `index_config_id | None`, `idempotency_key | None`.
  - *Output (`IngestionAcceptedResult`):* `document_id`, `version_id`, `version_number`, `job_id`, `status` (`queued` | `deduplicated`), `sha256`.
- **Dependencies:** `packages/core`, `ObjectStoragePort`, `JobQueuePort`, PostgreSQL (`document_sources`, `documents`, `document_versions`, `ingestion_jobs`).
- **Data Ownership:** Owns `document_sources`, `documents`, `document_versions`, `ingestion_jobs`.
- **Failure Behavior:**
  - Invalid file/MIME/magic bytes/size -> synchronous `400`/`415`/`413`, zero S3/DB writes.
  - S3 upload failure -> abort prior to DB commit.
  - DB commit failure after S3 upload -> compensating S3 delete + error log.
  - Redis unavailable during enqueue -> DB `outbox_events` retains job for sweeper dispatch; API still succeeds `202 Accepted` safely.
- **Scaling:** API endpoint streams upload chunks (`O(1)` memory); scales horizontally with `apps/api`.

---

## 4. Processing (`packages/processing`)

- **Responsibilities:** Format-specific parsing (`PDF`, `DOCX`, `TXT`, `Markdown`, `HTML`), text normalization (Unicode NFC, whitespace cleanup), structural segmentation (pages, headings, sections), chunking (`fixed`, `recursive`, `structure_aware`, `semantic`), deterministic metadata enrichment (`system > upload_metadata > extracted_metadata` merged into `Chunk.metadata`), sparse lexical tokenization, `ProcessingRun` and `Chunk` persistence.
- **Public Interfaces:**
  - `ParserRegistry.parse(content_type: str, stream: BinaryIO) -> ParsedDocument`
  - `ChunkingEngine.chunk(doc: ParsedDocument, config: ChunkingConfig) -> list[ChunkDraft]`
  - `ProcessingPipeline.process_version(ctx: AuthContext, job: ProcessingJobCommand) -> ProcessingRunResult`
- **I/O Contract:**
  - *Input (`ProcessingJobCommand`):* `tenant_id`, `document_id`, `version_id`, `index_config_id`, `processing_run_id`.
  - *Output (`ProcessingRunResult`):* `processing_run_id`, `status`, `chunk_count`, `token_count`, `duration_ms`, `error_code | None`.
- **Dependencies:** `packages/core`, `ObjectStoragePort`, `EmbeddingProviderPort` (for semantic chunking & vector indexing), `VectorStorePort`, PostgreSQL (`processing_runs`, `chunks`, `index_configurations`).
- **Data Ownership:** Owns `processing_runs` and `chunks` (canonical text, `source_location`, `content_hash`).
- **Failure Behavior:**
  - Corrupt/encrypted/unparseable document -> permanent failure (`PERMANENT_PARSE_ERROR`), sets `DocumentVersion.status = failed` with diagnostic `error_code`/`error_message`, `XACK`s job (no useless retries).
  - Transient embedding/Qdrant failure -> raises `TransientProcessingError` for bounded retry with backoff; idempotent `chunk_id` (`uuid5(version_id, chunk_index)`) ensures retries never duplicate chunks.
- **Scaling:** Runs inside `workers/`; CPU-bound parsing scales horizontally across worker replicas.

---

## 5. Embeddings (`packages/embeddings`)

- **Responsibilities:** Unified embedding generation (`EmbeddingProviderPort`), batching, model/dimension compatibility verification, retry/backoff/circuit-breaking, model version tracking, optional tenant-scoped query embedding cache.
- **Public Interfaces:**
  - `EmbeddingProviderPort.embed_documents(texts: list[str], model: ModelSpec) -> EmbeddingBatchResult`
  - `EmbeddingProviderPort.embed_query(text: str, model: ModelSpec) -> EmbeddingVectorResult`
  - `ModelValidator.assert_compatible(returned_dim: int, expected: IndexConfiguration) -> None`
- **I/O Contract:**
  - *Output (`EmbeddingBatchResult`):* `vectors: list[list[float]]`, `provider: str`, `model: str`, `model_version: str`, `dimensions: int`, `total_tokens: int`, `latency_ms: float`.
- **Dependencies:** `packages/core`, HTTP clients (`OpenAI`, `Ollama`/`OpenAI-compatible`), Redis (optional query embedding cache).
- **Data Ownership:** Stateless gateway (returns vectors + usage telemetry to callers; no owned DB tables; `embeddings` vector metadata/records are linked to `chunks` + `index_configurations`).
- **Failure Behavior:** Rate limits (429) / 5xx / timeouts trigger bounded exponential backoff + jitter; dimension mismatches fail immediately (`DimensionMismatchError`, non-retryable); persistent outages trip provider circuit breaker.
- **Scaling:** Bounded concurrency/batching inside workers; query embedding in `apps/api` protected by Redis cache + short timeouts.

---

## 6. Retrieval (`packages/retrieval`)

- **Responsibilities:** Mandatory server-side tenant + ACL filter construction (active from Release 1), dense retrieval, sparse BM25-compatible retrieval, hybrid retrieval & RRF/configurable fusion, PostgreSQL canonical chunk hydration with authoritative `current_version_id` and ACL revalidation, `RetrievalRun` & `RetrievedPassage` diagnostics logging, and periodic index reconciliation.
- **Public Interfaces:**
  - `RetrievalService.retrieve(ctx: AuthContext, req: RetrievalRequest) -> RetrievalResult`
  - `VectorStorePort` (`upsert_points`, `set_payload`, `delete_by_version`, `delete_by_document`, `query_dense`, `query_sparse`, `query_hybrid`)
  - `SparseRetrieverPort` (default Qdrant sparse adapter; optional OpenSearch adapter)
  - `RetrievalFilterBuilder.build(ctx: AuthContext, user_filters: FilterSpec | None) -> MandatoryFilter`
  - `ChunkAuthorizationRevalidator.filter_authorized(ctx: AuthContext, candidate_chunks: list[Chunk]) -> list[Chunk]`
- **I/O Contract:**
  - *Input (`RetrievalRequest`):* `query_text`, `collection_ids`, `mode` (`dense` | `sparse` | `hybrid`), `top_n`, `top_k`, `metadata_filters`, `retrieval_config_id | None`, `include_rerank: bool`.
  - *Output (`RetrievalResult`):* `retrieval_run_id`, `passages: list[RetrievedPassageDTO]`, `reranking_run: RerankingRunDTO | None`, `diagnostics: RetrievalDiagnosticsDTO`, `degraded: bool`.
- **Dependencies:** `packages/core`, `EmbeddingProviderPort`, `RerankerPort`, Qdrant (and optional OpenSearch), PostgreSQL (`index_configurations`, `retrieval_configurations`, `retrieval_runs`, `retrieved_passages`, `chunks`/`documents`/`collections` read-only via `ChunkReadPort`).
- **Data Ownership:** Owns `index_configurations`, `retrieval_configurations`, `retrieval_runs`, `retrieved_passages`.
- **PostgreSQL–Qdrant Consistency Guard:** Hydration verifies against PostgreSQL SoR that each returned chunk belongs to `Document.current_version_id`, `Document.lifecycle_status == 'active'`, and `ctx.principals` satisfies the current `Document`/`Collection` ACL *before* reranking or LLM context assembly. Any stale or unauthorized candidate returned due to async Qdrant lag is dropped and flagged for reconciliation.
- **Failure Behavior:** Missing `AuthContext` -> fail closed; Qdrant unavailable -> `503 Service Unavailable` with categorized error (`VECTOR_STORE_UNAVAILABLE`); metadata filter attempting to inject `tenant_id`, `acl_principals`, or `status` is rejected/overwritten by `RetrievalFilterBuilder`.
- **Scaling:** Stateless async I/O in `apps/api`; Qdrant scales independently via shards/replicas.

---

## 7. Reranking (`packages/reranking`)

- **Responsibilities:** Provider-independent candidate scoring (`RerankerPort`), top-N -> top-K selection, metadata preservation, score/latency recording (`RerankingRun`), graceful degradation on timeout/outage.
- **Public Interfaces:**
  - `RerankerPort.rerank(query: str, candidates: list[CandidatePassage], top_k: int, cfg: RerankerConfig) -> RerankerResult`
  - Adapters: `APIRerankerAdapter` (Cohere/Jina/Voyage), `CrossEncoderHTTPAdapter` (self-hosted TEI/ONNX), `NoOpRerankerAdapter`.
- **I/O Contract:**
  - *Output (`RerankerResult`):* `ranked_items: list[RankedCandidate]`, `model: str`, `latency_ms: float`, `degraded: bool`, `degradation_reason | None`.
- **Dependencies:** `packages/core`, external rerank APIs or local reranker inference container, PostgreSQL (`reranking_runs`).
- **Data Ownership:** Owns `reranking_runs`.
- **Failure Behavior:** Exceeding `timeout_ms` or receiving 5xx triggers configured `fallback_policy` (`fallback_to_retrieval_scores` with `degraded=true` by default, or `fail_closed` -> 503).
- **Scaling:** Independent CPU/GPU inference pods (`RerankerService`) scaled separately from `apps/api` (NFR-04).

---

## 8. Generation & Citation Verification (`packages/generation`)

- **Responsibilities:** Context assembly within token window budgets, untrusted-passage prompt delimiting, configurable insufficient-evidence behavior, `LLMProviderPort` invocation, token/latency capture, `CitationExtractor`, `CitationVerifier` (verifying every citation resolves to a passage in the current `RetrievalRun` with valid `document_id`, `document_version_id`, `chunk_id`, `source_location`).
- **Public Interfaces:**
  - `GenerationService.answer(ctx: AuthContext, req: QARequest) -> QAResult`
  - `LLMProviderPort.generate(messages: list[ChatMessage], cfg: GenerationConfig) -> LLMResponse`
  - `CitationVerifier.verify(raw_answer: str, retrieval_run: RetrievalResult, policy: CitationPolicy) -> VerifiedAnswerResult`
- **I/O Contract:**
  - *Input (`QARequest`):* `query_text`, `retrieval_request`, `prompt_template_id | None`, `generation_config`, `insufficient_evidence_policy`, `strict_citations: bool`.
  - *Output (`QAResult`):* `query_id`, `answer_id`, `retrieval_run_id`, `answer_text`, `evidence_status` (`sufficient` | `insufficient`), `citations: list[VerifiedCitationDTO]`, `citation_verification_summary`, `usage`, `latency_breakdown`.
- **Dependencies:** `packages/core`, `RetrievalService` (via port/orchestrator), `LLMProviderPort` (OpenAI, Anthropic, Ollama/OpenAI-compatible), PostgreSQL (`queries`, `answers`, `citations`).
- **Data Ownership:** Owns `queries`, `answers`, `citations`.
- **Failure Behavior:**
  - Insufficient retrieved evidence -> skips LLM hallucination risk and returns deterministic abstention per policy.
  - LLM timeout/5xx -> bounded retry then `502`/`504` (`LLM_PROVIDER_UNAVAILABLE`) with `Query` error recorded.
  - Invalid/unresolvable citations -> flagged in `Citation.verification_status` (`invalid_unknown_chunk`, `invalid_not_retrieved`, `invalid_version_mismatch`, `invalid_source_location`) and stripped/rejected when `strict_citations=true`.
- **Scaling:** Async I/O in `apps/api`; concurrency bounded by per-tenant/provider rate limits.

---

## 9. Evaluation (`packages/evaluation`)

- **Responsibilities:**
  - Managing immutable, checksummed `EvaluationDataset` versions and `EvaluationCase` records with ground-truth judgments (`expected_document_ids`, `expected_chunk_ids`, graded relevance `0..3`, `expects_abstention`).
  - Executing reproducible `EvaluationRun` jobs asynchronously pinned to `(dataset_id, dataset_version, index_config_id, retrieval_config_id, generation_config, judge_config)`.
  - Computing deterministic retrieval metrics (`Recall@K`, `Precision@K`, `MRR`, `nDCG@K`), deterministic citation validity (`citation_validity_rate`), and operational latency/token aggregates separately from model-judged generation metrics (`Faithfulness`, `Answer Relevance`, `Context Relevance`, `Unsupported-Claim Rate`).
  - Baseline comparison & automated regression detection against configurable delta thresholds (`RegressionPolicy`).
  - Recording optional human review annotations (`reviewer_id`, `verdict`, `notes`, `calibrated_score`) on `evaluation_case_results`.
  - Enforcing **LLM-as-judge isolation**: external LLM-as-judge providers are strictly **opt-in** (`external_judge_opt_in = false` by default); default runs execute deterministic retrieval/citation metrics or local/self-hosted judge adapters with zero external data egress.
- **Public Interfaces:**
  - `EvaluationService.create_dataset(ctx: AuthContext, cmd: CreateDatasetCommand) -> EvaluationDatasetDTO`
  - `EvaluationService.start_run(ctx: AuthContext, cmd: StartEvalRunCommand) -> EvaluationRunDTO`
  - `EvaluationService.compare_runs(ctx: AuthContext, baseline_run_id: UUID, candidate_run_id: UUID, thresholds: RegressionThresholds | None) -> EvalComparisonDTO`
  - `EvaluationService.submit_human_review(ctx: AuthContext, case_result_id: UUID, review: HumanReviewInput) -> EvaluationCaseResultDTO`
- **Dependencies:** `packages/core`, `RetrievalService`, `GenerationService`, `LLMProviderPort` (isolated judge port respecting tenant opt-in policy), `JobQueuePort`, PostgreSQL (`evaluation_datasets`, `evaluation_cases`, `evaluation_runs`, `evaluation_case_results`).
- **Data Ownership:** Owns `evaluation_datasets`, `evaluation_cases`, `evaluation_runs`, `evaluation_case_results`.
- **Failure Behavior:** Attempting to invoke an external LLM judge without explicit `external_judge_opt_in=true` and tenant provider allowlist fails closed (`403`/`422`). Individual case failures record per-case error diagnostics without aborting the entire `EvaluationRun`; run concludes as `completed_with_errors` if partial failures occurred.
- **Scaling:** Executed in dedicated `worker-eval` processes scaled independently via Redis Stream lag.

---

## 10. Python SDK (`packages/sdk-python`) & Future Interfaces

- **Responsibilities:** Type-safe synchronous (`GroundlineClient`) and asynchronous (`AsyncGroundlineClient`) clients over `/api/v1/*`, Pydantic v2 request/response models, automatic `Authorization` / `X-API-Key` / `Idempotency-Key` headers, bounded retries on `429`/`502`/`503`/`504`, structured exception hierarchy matching RFC 9457 Problem Details.
- **Future Extensions (PRD FR-12, FR-13):**
  - `MCP Server` (Release 6): Thin tool wrapper delegating to `AsyncGroundlineClient` / `/api/v1/*` so external AI agents inherit identical RBAC, tenant isolation, and audit trails.
  - `apps/dashboard` (Release 5): Administrative Web UI consuming `/api/v1/*` admin, diagnostics, and evaluation APIs.
