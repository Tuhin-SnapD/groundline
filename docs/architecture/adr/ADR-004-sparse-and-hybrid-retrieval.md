# ADR-004: Sparse and Hybrid Retrieval

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `ADR-003`
- **Infrastructure Classification:** Required (`Qdrant Native Sparse + RRF`); Optional (`OpenSearch`)

---

## Context

`RAG-PRD-001` FR-04 mandates three retrieval modes:
1. Dense vector retrieval.
2. Sparse keyword retrieval using BM25-compatible search.
3. Hybrid retrieval combining both via Reciprocal Rank Fusion (RRF) or another explicitly configurable fusion strategy, with filters for Tenant, Collection, Document, Metadata, and Authorization scope.

At the same time, Section 7 of the architecture prompt mandates avoiding unnecessary infrastructure unless justified.

## Problem Statement

Should Groundline introduce a separate dedicated lexical search cluster (e.g., OpenSearch) as required infrastructure from Release 2, rely on PostgreSQL Full-Text Search, or leverage Qdrant's native sparse vector BM25/IDF and RRF capabilities with a pluggable `SparseRetrieverPort`?

## Decision Drivers

- **FR-04 / FR-08:** BM25-compatible sparse search, RRF hybrid fusion, and identical tenant/ACL pre-filtering across dense and sparse legs.
- **NFR-01:** Hybrid retrieval P95 < 500 ms.
- **NFR-02:** Atomic consistency between dense and sparse indexes on document updates and deletions.
- **NFR-06:** Minimal local Docker infrastructure footprint without sacrificing enterprise upgrade paths.

## Alternatives Considered

### Option A: Qdrant Native Sparse Vectors (BM25 / IDF) + Built-in RRF as Required Default, Behind `SparseRetrieverPort` with Optional OpenSearch Adapter [PROPOSED]
- Every indexed chunk in Qdrant stores both a named `dense` vector and a named `sparse` BM25/IDF token-weight vector in a single atomic point upsert.
- Hybrid retrieval uses Qdrant's Universal Query API (`query_points` with `prefetch` on `dense` and `sparse`, each carrying identical tenant/ACL pre-filters, fused via `RrfQuery` or application-level configurable weighted fusion).
- `SparseRetrieverPort` and `HybridRetrieverPort` allow plugging in an **OpenSearch** cluster adapter when enterprise deployments require full Lucene analyzers, phrase proximity slop, fuzzy matching, or OpenSearch DLS/FLS.

### Option B: OpenSearch as Mandatory Core Infrastructure Alongside Qdrant
- Require both Qdrant (dense) and OpenSearch (BM25) in every local and production deployment, synchronizing chunk writes/deletes across two search clusters and fusing ranks in Python.

### Option C: PostgreSQL Full-Text Search (`tsvector` + GIN)
- Use Postgres `to_tsvector` / `ts_rank_cd` for sparse retrieval alongside Qdrant for dense retrieval.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: Qdrant Sparse+RRF Default + OpenSearch Port** | Single atomic upsert/delete for dense + sparse vectors (zero dual-index drift!); single network round-trip for hybrid RRF; tenant-scoped `idf` supported in Qdrant; zero JVM cluster needed in Docker Compose; clean OpenSearch adapter path | Qdrant sparse BM25 lacks full Lucene query DSL (wildcards, complex phrase proximity slop, multi-language custom stemmer pipelines) compared to OpenSearch |
| **B: Mandatory Qdrant + OpenSearch** | Best-in-class lexical analyzers and BM25 DSL out of the box | Adds heavy JVM cluster (2–4 GB+ RAM minimum locally) + dual-write consistency bugs + 2x network calls + client-side fusion overhead |
| **C: PostgreSQL `tsvector`** | No extra service | `ts_rank`/`ts_rank_cd` does not compute true corpus-wide BM25 IDF/document-length normalization; mixes full-text I/O with OLTP database; separate network hop and Python RRF required |

## Retrieval Technology Validation (Qdrant Sparse+Hybrid vs. OpenSearch)

To validate whether Qdrant native sparse vectors satisfy Groundline's PRD requirements (`FR-04`, `NFR-01`) without mandatory OpenSearch from Release 2, both candidates are evaluated across seven enterprise retrieval dimensions:

| Dimension | Qdrant Native Sparse + RRF (Proposed Baseline) | Optional OpenSearch (`SparseRetrieverPort`) | Architectural Assessment |
|---|---|---|---|
| **Exact Identifier Matching** (`ERR-4021`, SKUs, UUIDs, RFC IDs) | Depends on client-side lexical tokenizer (`QdrantSparseTokenizer`). Punctuation-preserving sub-tokenization (e.g., preserving `err-4021` + `err` + `4021`) is required so identifiers do not split inconsistently. | Native Lucene `keyword` / `whitespace` / custom `char_filter` multi-fields index exact tokens and normalized tokens simultaneously. | **Gap if naive tokenizer used:** Groundline must enforce an identifier-preserving tokenizer for Qdrant sparse vectors, or route exact-ID heavy workloads to OpenSearch. |
| **Rare Technical Terminology** | Supports Qdrant `Modifier.IDF` (`idf` scaling) on sparse indexes; however, global collection IDF across mixed tenants can skew rare-term weights unless tenant-scoped IDF or TF-BM25 normalization is configured. | Native per-index/shard BM25 IDF (`k1`, `b`) with mature field-length normalization and custom technical synonym dictionaries. | **Monitor:** Verify tenant-scoped IDF behavior in Qdrant during Release 2 benchmarking. |
| **Phrase Matching** (`"zero trust architecture"`) | **Known limitation:** Qdrant sparse vectors are unordered bag-of-tokens representations (`indices`, `values`). They do **not** store token positions and cannot natively evaluate ordered phrase adjacency or proximity `slop`. | Full positional inverted index natively supporting `match_phrase`, `slop`, and `span_near` queries. | **Explicit Trade-off:** Acceptable if Release 2 semantic/hybrid + reranking compensates; if strict legal/compliance phrase proximity is required, OpenSearch adapter is mandatory. |
| **Metadata Filtering** | Single-stage payload filtering executed inside HNSW & inverted sparse index traversal (`prefetch` filters), preserving top-K counts under narrow ACL/metadata filters. | `bool.filter` / bitset pre-filtering in Lucene; strong faceted aggregations; hybrid pre-filtering supported in OpenSearch Neural Search. | **Parity / Qdrant simpler** for unified dense+sparse single-stage filtering. |
| **Hybrid Fusion** | Single round-trip `query_points` with `prefetch=[dense, sparse]` and native `RrfQuery` (or DBSF). Configurable custom weighted fusion executed in Python if `top_n` candidates are returned separately. | OpenSearch search pipelines (min-max / L2 score normalization + weighted or RRF fusion) or Python-side RRF across Qdrant + OpenSearch. | **Qdrant advantage** on latency and atomic sync when both vectors live in one engine. |
| **Retrieval Quality** | High semantic+lexical recall for natural language and keyword queries; weaker on positional phrase constraints and fuzzy typos (`fuzziness: AUTO`). | Superior pure lexical/BM25 precision for complex queries, fuzziness, synonyms, and phrase proximity. | Requires empirical validation via the benchmark methodology below (no fabricated numbers). |
| **Operational Complexity** | **Low:** 1 search cluster (Qdrant), 1 atomic upsert/delete per chunk, zero dual-write drift. | **High:** Extra JVM cluster (2–4+ GB RAM locally), dual-write sync + reconciliation between Qdrant and OpenSearch, OpenSearch index template lifecycle. | Justifies keeping Qdrant as Release 2 default and OpenSearch behind `SparseRetrieverPort`. |

### Benchmark Methodology (5-System Comparison on Identical Corpus & Judgments)

Before finalizing Release 2 production recommendations (Open Question #5), Groundline will execute a reproducible benchmark harness comparing all five retrieval configurations on the **exact same corpus, chunking `IndexConfiguration`, and ground-truth relevance judgments** (without inventing results in advance):
1. **Systems Compared:**
   - (S1) **Dense-only** (Qdrant dense vector)
   - (S2) **Sparse-only** (Qdrant native sparse BM25/IDF)
   - (S3) **Hybrid** (Qdrant dense + sparse + RRF)
   - (S4) **Hybrid + Reranking** (Qdrant hybrid `top_n` -> `RerankerPort` `top_k`)
   - (S5) **OpenSearch lexical retrieval** (OpenSearch BM25 baseline; plus optional Qdrant dense + OpenSearch BM25 RRF reference)
2. **Datasets & Query Slices:** Evaluate on public technical benchmarks plus a deterministic seeded Groundline corpus segmented into four query slices: (a) natural-language semantic queries, (b) exact identifier/code lookups (`ERR-*`, UUIDs, config keys), (c) multi-word quoted/proximity phrases, and (d) rare domain jargon (plus short vs. long query splits).
3. **Corpus & Filter Selectivity Matrix:** Test at `100k`, `500k` (NFR-01 baseline), `1M`, and `5M` chunk scales across three ACL/metadata selectivity bands (`1%`, `10%`, `100%` of tenant corpus) and concurrency levels (`25`, `50`, `100` QPS).
4. **Captured Metrics:**
   - *Quality:* `Recall@10`, `Recall@20`, `Precision@5`, `MRR@10`, `nDCG@10` per query slice and aggregate.
   - *Latency & Resources:* `P50`, `P95`, `P99` retrieval-only and end-to-end latency against NFR-01 (`P95 < 500 ms`), peak RAM, disk footprint, indexing throughput (`chunks/sec`), and delete-propagation lag.
5. **Proposed Decision & Non-Regression Gates (Do Not Require Hybrid to Win Every Slice):**
   - *Aggregate Improvement Gate:* (S3) Hybrid must exceed `max(S1 Dense-only, S2 Sparse-only)` on aggregate `nDCG@10` and `Recall@20`; (S4) Hybrid + Reranking must improve aggregate `nDCG@10` and `MRR@10` over (S3) Hybrid.
   - *Per-Category Non-Regression Gate:* (S3) Hybrid is **not** required to outperform every single-mode retriever on every individual slice (e.g., pure exact-identifier lookups where (S2) Sparse or (S5) OpenSearch may tie or lead slightly), provided Hybrid shows `<= 3%` relative `nDCG@10` regression vs. `max(S1, S2)` on any category and stays within `<= 5%` of (S5) OpenSearch on exact-ID/rare-term slices (or escalates OpenSearch for lexical/phrase-critical deployments).

## Operational Implications

- **Baseline stack (`core` Compose profile):** Only PostgreSQL, Qdrant, Redis, and MinIO are required—no JVM search cluster overhead for developers or baseline deployments.
- **Enterprise profile (`opensearch` optional):** Enabling `SPARSE_BACKEND=opensearch` routes sparse queries and indexing through `OpenSearchSparseAdapter` with pre-filtered BM25 + configurable fusion in Python or OpenSearch search pipelines.
- Note on Qdrant IDF scoping: Multi-tenant sparse BM25 scoring must avoid global corpus IDF distortion across tenants; Groundline configures tenant-scoped IDF / TF-IDF token weighting strategies and documents exact scoring behavior in diagnostics (`RetrievalRun`).

## Security Implications

- In Option A, dense and sparse `prefetch` sub-queries share the exact same mandatory `tenant_id` and `acl_principals` payload filter, eliminating authorization drift between two separate search engines.
- When the optional OpenSearch adapter is enabled, identical `tenant_id` and `acl_principals` term filters must be enforced on every OpenSearch `bool.filter` clause.

## Cost Implications

- Saves significant RAM/CPU costs in dev, CI, and small-to-medium production clusters by eliminating a dedicated OpenSearch cluster until lexical complexity truly warrants it.

## Proposed Decision

Adopt **Qdrant Native Sparse Vectors (BM25/IDF) + Built-in RRF** as the **Required** Release 2 baseline for sparse and hybrid retrieval, abstracted behind **`SparseRetrieverPort` / `HybridRetrieverPort`** with **OpenSearch** designated as an **Optional** enterprise adapter.

- **Why it fits:** Meets FR-04 (dense, BM25-compatible sparse, RRF), NFR-01 (single-hop hybrid query), NFR-02 (atomic dense+sparse lifecycle), and NFR-06 (lean Docker stack).
- **Why alternatives were rejected/deferred:** Mandatory OpenSearch adds premature JVM and dual-write complexity; PostgreSQL `tsvector` lacks true BM25 IDF semantics and burdens OLTP.
- **Lock-in & Migration Path:** Canonical chunk text is persisted in PostgreSQL. Migrating a tenant or deployment from Qdrant sparse to OpenSearch requires enabling the OpenSearch adapter and running a standard reindex job (`POST /api/v1/collections/{collection_id}/reindex`).

## Consequences

- `packages/processing` must include a deterministic lexical tokenizer/BM25-TF-weight generator compatible with Qdrant sparse vectors (and configurable language stopword/stemming rules).
- Open Question #5 in `RAG-ARCH-001` flags this baseline choice for Project Owner confirmation before Release 2.
