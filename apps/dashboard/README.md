# Groundline Knowledge Intelligence Console (`apps/dashboard`)

A React + TypeScript console for the operational workflows in `RAG-PRD-001` FR-13. It is a UI mock: every view renders fixtures from `src/data/mockConsoleData.ts`, and the only network call in the app is a `/health/ready` probe (`src/App.tsx`). The header reads `SPEC DEMO` until that probe succeeds and `LIVE API` after it, and the workspace data is the same either way.

Per workspace, what the view shows and what exists behind it:

- **Search & Grounded QA** — shows hybrid dense + sparse BM25 retrieval (`RRF`), a reranker toggle, insufficient-evidence abstention, clickable inline citation provenance (`CitationVerifier`) and pipeline latency waterfalls. **Designed.** The API behind it (`POST /api/v1/search`, `POST /api/v1/retrieve`) runs dense retrieval only; `RetrievalService.retrieve` rejects every other mode, and `packages/generation` and `packages/reranking` are placeholders.
- **Ingestion & Documents** — shows SHA-256 versioning, chunking strategies, failure diagnostics with DLQ retry and Release 1 ACL inheritance. **Built behind the view, not wired to it:** `/api/v1/documents`, `/api/v1/documents/{id}/versions`, `/api/v1/collections/{id}/documents`, `/api/v1/ingestion-jobs/{id}`, and the Redis Streams DLQ in `groundline_core.queue`.
- **Retrieval Diagnostics** — shows per-run fusion scores, Postgres hydration stale-ACL drops and OpenTelemetry trace correlation. **Partially built:** `GET /api/v1/retrieval-runs/{run_id}` returns candidates evaluated, stale-filtered count, latency, diagnostics and ranked passages from `retrieval_runs`; there is no list endpoint, and no fusion scores while retrieval is dense-only. The view does not call it.
- **Evaluation Runs** — shows reproducible `Recall@K` / `Precision@5` / `MRR@10` / `nDCG@10` / `Citation Validity` comparisons with `external_judge_opt_in=false` isolation. **Designed:** `packages/evaluation` is a placeholder.
- **Tenancy, ACL & Audit** — shows a `CollectionGate AND DocumentGate` truth-table simulator, `FORCE RLS` status and append-only `audit_events`. **Built behind the view:** `/api/v1/tenants`, `/api/v1/api-keys`, `/api/v1/audit-events`, collection ACLs and Postgres `FORCE ROW LEVEL SECURITY`.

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
