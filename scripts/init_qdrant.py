"""Idempotent Qdrant collection and payload-index bootstrapper (ADR-003, ADR-004)."""

import sys

from qdrant_client import QdrantClient, models

from groundline_core import configure_logging, get_logger, get_settings

PAYLOAD_INDEXES: tuple[tuple[str, models.PayloadSchemaType | models.KeywordIndexParams], ...] = (
    ("tenant_id", models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True)),
    ("collection_id", models.PayloadSchemaType.KEYWORD),
    ("document_id", models.PayloadSchemaType.KEYWORD),
    ("document_version_id", models.PayloadSchemaType.KEYWORD),
    ("index_config_id", models.PayloadSchemaType.KEYWORD),
    ("collection_visibility", models.PayloadSchemaType.KEYWORD),
    ("collection_acl_principals", models.PayloadSchemaType.KEYWORD),
    ("visibility", models.PayloadSchemaType.KEYWORD),
    ("acl_principals", models.PayloadSchemaType.KEYWORD),
    ("acl_version", models.PayloadSchemaType.INTEGER),
    ("status", models.PayloadSchemaType.KEYWORD),
)


def init_qdrant() -> None:
    """Create default Qdrant collection and canonical payload indexes if missing."""
    settings = get_settings()
    configure_logging(level=settings.groundline_log_level, json_logs=settings.groundline_log_json)
    logger = get_logger(__name__)

    client = QdrantClient(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key or None,
        timeout=10,
    )
    collection = settings.qdrant_default_collection

    if not client.collection_exists(collection):
        client.create_collection(
            collection_name=collection,
            vectors_config={
                "dense": models.VectorParams(
                    size=settings.qdrant_vector_dimensions,
                    distance=models.Distance.COSINE,
                )
            },
            sparse_vectors_config={
                "sparse": models.SparseVectorParams(
                    modifier=models.Modifier.IDF,
                )
            },
        )
        logger.info("qdrant_collection_created", collection=collection)
    else:
        logger.info("qdrant_collection_exists", collection=collection)

    for field_name, field_schema in PAYLOAD_INDEXES:
        client.create_payload_index(
            collection_name=collection,
            field_name=field_name,
            field_schema=field_schema,
            wait=True,
        )
    logger.info("qdrant_payload_indexes_ready", collection=collection, count=len(PAYLOAD_INDEXES))


if __name__ == "__main__":
    try:
        init_qdrant()
    except Exception as exc:
        print(f"Qdrant bootstrap failed: {exc}", file=sys.stderr)
        sys.exit(1)
