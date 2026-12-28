# ADR-006: Object Storage

- **Status:** Accepted
- **Date:** 2026-12-15
- **Approved Date:** 2026-12-25
- **Related Documents:** `RAG-PRD-001`, `RAG-ARCH-001`, `ADR-002`
- **Infrastructure Classification:** Required (`RustFS` / S3-compatible local / `S3-compatible` production)

---

## Context

`RAG-PRD-001` FR-01 requires ingesting multi-format files (PDF, DOCX, TXT, Markdown, HTML), retaining versions, supporting reindexing when chunking or embedding models change (FR-02, FR-03), and deleting documents cleanly (FR-01). NFR-04 and NFR-06 require stateless horizontally scaled API/worker pods and Docker portability.

## Problem Statement

Where should raw uploaded documents, normalized extracted intermediates (if persisted), and large evaluation datasets/reports be stored?

## Decision Drivers

- **FR-01 / FR-03:** Immutable retention of raw `DocumentVersion` source files for reproducible reprocessing/reindexing.
- **NFR-04 / NFR-06:** API and worker containers must be stateless (no local shared disk dependencies) and portable between local Docker and cloud environments.
- **NFR-02 / NFR-03:** Reliable streaming, tenant-scoped path isolation, and secure deletion.

## Alternatives Considered

### Option A: S3-Compatible Object Storage via `ObjectStoragePort` (MinIO locally; AWS S3 / GCS / Compatible in Cloud) [PROPOSED]
- Stream raw uploads directly to versioned, tenant-scoped object keys:
  `tenants/{tenant_id}/collections/{collection_id}/documents/{document_id}/versions/{version_id}/source/{sha256}`

### Option B: PostgreSQL `BYTEA` / Large Objects
- Store raw PDF/DOCX binaries inside PostgreSQL columns.

### Option C: Shared POSIX Filesystem / NFS / EFS Volume
- Mount a shared volume across API and worker containers.

## Pros and Cons

| Option | Pros | Cons |
|---|---|---|
| **A: S3-Compatible Object Storage** | Industry-standard API; zero DB bloat; cheap elastic capacity; native streaming & server-side encryption (SSE); seamless parity between local MinIO and cloud S3 | Adds MinIO container to local Compose; eventual/non-transactional coordination with Postgres (mitigated via two-phase upload-before-commit & orphan cleanup) |
| **B: PostgreSQL `BYTEA`** | Single transactional store | Severe database bloat, slow vacuum/backups, high storage cost, and memory pressure when streaming large PDFs |
| **C: Shared NFS / Local Disk** | Simple local prototype | Poor cloud portability, stateful pod coupling, locking issues, lacks native SSE/IAM/lifecycle policies |

## Operational Implications

- Upload sequence writes to S3 **before** committing `DocumentVersion(pending)` in PostgreSQL. If the S3 upload fails, no DB record is created; if the DB commit fails, a compensating delete removes the orphaned object (and a periodic reconciliation job cleans unreferenced staging keys).
- **Deviation / Registry Update (2026-12-25):** Upstream `minio/minio` and `minio/mc` container images were discontinued and removed from Docker Hub and Quay.io. Local Docker development therefore uses **RustFS (`rustfs/rustfs`, Apache 2.0)** as the S3-compatible local engine behind the identical `ObjectStoragePort` / `boto3` S3 contract (`scripts/init_s3.py` initializes buckets via S3 API).

## Security Implications

- Buckets are strictly private (zero public access); clients never receive direct raw bucket credentials.
- Object keys include `tenant_id` prefixes; optional SSE-KMS/SSE-S3 encrypts objects at rest.
- Document hard-deletion (FR-01) removes both PostgreSQL/Qdrant records and underlying S3 objects (verified asynchronously with audit logging).

## Cost Implications

- Object storage is orders of magnitude cheaper per GB than PostgreSQL SSD storage or vector memory.

## Proposed Decision

Use **S3-compatible Object Storage** behind `ObjectStoragePort` (`put_object`, `get_object_stream`, `delete_object`, `head_object`), backed by **MinIO** in local Docker environments and **AWS S3 / cloud S3-compatible storage** in production.

- **Why it fits:** Keeps PostgreSQL fast and lean, enables stateless horizontal scaling of API and worker pods (NFR-04), and guarantees raw sources remain available for future reindexing (FR-03).
- **Why alternatives were rejected/deferred:** Postgres `BYTEA` causes severe storage/backup bloat; shared POSIX volumes hinder cloud portability.
- **Lock-in & Migration Path:** Using standard S3 API calls (`aioboto3` / `boto3` or `minio` behind `ObjectStoragePort`) avoids cloud lock-in across AWS S3, GCP Cloud Storage (S3 interop), Azure Blob S3 gateway, MinIO, and Ceph.

## Consequences

- Must configure S3 endpoint URL, path-style vs. virtual-host addressing, and IAM/access keys via secure configuration.
- Must handle S3 orphan cleanup for aborted uploads and deleted document versions.
