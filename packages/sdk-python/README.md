# groundline-sdk

A typed Python client for the [Groundline](https://github.com/Tuhin-SnapD/groundline) REST API.

**Groundline is self-hosted.** There is no hosted service behind this package: `pip install
groundline-sdk` gives you a client, and it does nothing useful until you have a Groundline instance
to point it at. Start one from the repository (it ships a `docker-compose.yml` for PostgreSQL,
Qdrant, Redis and MinIO) and pass its base URL to the client.

**The API is Release 1.** That means tenancy, JWT and argon2 authentication, RBAC, the audit log,
PostgreSQL `FORCE ROW LEVEL SECURITY`, ingestion with SHA-256 versioning and a transactional outbox,
embeddings, and **dense** retrieval with ACL enforcement in both Qdrant and PostgreSQL. Hybrid
search, sparse BM25, reranking, grounded generation and evaluation are Release 2: they are
specified, not built, and this client does not expose them. `retrieve(mode=...)` accepts `dense`
only, because that is all the server will serve.

The version stays 0.x while Release 2 is going to change the retrieval surface.

## Install

```console
pip install groundline-sdk
```

Python 3.10 or newer.

## Use it

```python
from groundline_sdk import GroundlineClient

client = GroundlineClient(
    "http://localhost:8000",
    api_key="gl_...",          # or bearer_token="<jwt>"
    tenant_id="<tenant uuid>",
)

print(client.health_ready().status)

index = client.create_index_configuration(name="default-1536")
collection = client.create_collection(name="handbook", active_index_config_id=index.id)

accepted = client.ingest_document(
    collection.id,
    filename="handbook.txt",
    content=b"...",
    idempotency_key="handbook-v1",
)
job = client.get_ingestion_job(accepted.job_id)
print(job.status)

results = client.retrieve("expense policy", collection_ids=[collection.id], top_k=5)
for passage in results.passages:
    print(passage.rank, passage.document_id, passage.content[:80])
```

An `AsyncGroundlineClient` with the same methods is available for asyncio code.

Every response is a pydantic model (`CollectionRecord`, `DocumentRecord`, `IngestionAccepted`,
`IngestionJobRecord`, `RetrievalResponse`, and so on), so you get validation and type hints instead
of raw dictionaries. HTTP 4xx/5xx responses raise `GroundlineAPIError`, a subclass of
`httpx.HTTPStatusError` with `status_code`, `error_code`, `title`, `detail`, `request_id`,
`trace_id`, and the parsed JSON object in `problem`. Missing or non-string metadata fields
are `None`; non-JSON error bodies also leave `problem` as `None`. The original
`httpx.HTTPStatusError` is chained as the cause, and its request and response are preserved.

## What is covered

| Method | Endpoint |
| --- | --- |
| `health_live`, `health_ready` | `GET /health/live`, `GET /health/ready` |
| `create_index_configuration` | `POST /api/v1/index-configurations` |
| `create_collection` | `POST /api/v1/collections` |
| `ingest_document` | `POST /api/v1/collections/{id}/documents` |
| `get_ingestion_job` | `GET /api/v1/ingestion-jobs/{id}` |
| `get_document`, `update_document_permissions`, `delete_document` | `GET`, `PATCH /permissions`, `DELETE /api/v1/documents/{id}` |
| `retrieve` | `POST /api/v1/retrieve` |

## Development

The package lives in the Groundline monorepo at `packages/sdk-python`. Its contract tests drive both
clients through an `httpx` mock transport and assert the parsed models against the API schemas, so
they run without any services:

```console
pip install -e ".[dev]"
pytest tests/contract
```

## License

Apache-2.0, the same as Groundline.
