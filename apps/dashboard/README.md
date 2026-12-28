# Groundline Knowledge Intelligence Console (`apps/dashboard`)

Interactive web console visualizing Groundline's core enterprise RAG capabilities (`RAG-PRD-001` FR-13):

- **Search & Grounded QA:** Hybrid dense + sparse BM25 retrieval (`RRF`), reranking toggles, insufficient-evidence abstention, clickable inline citation provenance (`CitationVerifier`), and pipeline latency waterfalls.
- **Ingestion & Documents:** SHA-256 versioning, chunking strategies, explicit failure diagnostics + DLQ retry, and Release 1 ACL inheritance.
- **Retrieval Diagnostics:** Per-run latency metrics, Postgres hydration stale-ACL drops, and OpenTelemetry trace correlation.
- **Evaluation Runs:** Reproducible `Recall@K` / `Precision@5` / `MRR@10` / `nDCG@10` / `Citation Validity` comparisons with `external_judge_opt_in=false` isolation.
- **Tenancy, ACL & Audit:** Interactive `CollectionGate AND DocumentGate` truth-table simulator, `FORCE RLS` status, and append-only `audit_events`.

## Local Development

```bash
cd apps/dashboard
npm install
npm run dev
```

Build and type-check:

```bash
npm run build
```
