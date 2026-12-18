# Groundline

**Design stage. Architecture documents only: there is no code in this repository yet.**

Groundline is a planned enterprise retrieval and knowledge-intelligence platform: ingest an organisation's documents, keep them permission-aware, retrieve with a hybrid of dense, sparse and lexical search, and answer with citations a reviewer can check.

This repository is the design record, kept public so the reasoning is reviewable before implementation starts. If you are looking for working software, see [CodeMind](https://github.com/Tuhin-SnapD/codemind) (codebase intelligence, running today) or [Traceveil](https://github.com/Tuhin-SnapD/Traceveil) (data-deletion auditing, running today).

## What is here

- `docs/product/RAG-PRD-001.md` - problem statement, users, scope and non-goals.
- `docs/architecture/RAG-ARCH-001.md` - system architecture.
- `docs/architecture/RAG-COMP-001.md` - component responsibilities and boundaries.
- `docs/architecture/RAG-ERD-001.md` - data model.
- `docs/architecture/RAG-API-001.md` - API surface.
- `docs/architecture/RAG-SEC-001.md` - security and threat model.
- `docs/architecture/adr/` - eleven decision records: service boundaries, primary persistence, vector storage, hybrid retrieval, background processing, object storage, embedding and LLM provider abstraction, reranking, multi-tenancy and authorization, observability, deployment.

## Status

- Implemented: nothing. No service, no schema, no deployment.
- Next step: the first vertical slice described in `RAG-ARCH-001.md` (ingest one document type, one tenant, with citations).
- Issues and pull requests are welcome on the design itself - an ADR that is wrong is cheaper to fix now than after it is built.

## License

MIT (no code yet; the documents are shared under the same terms).
