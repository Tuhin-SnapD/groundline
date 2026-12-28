"""Live integration tests verifying the M2 Docker Compose core stack."""

import os

import httpx
import pytest
from qdrant_client import QdrantClient
from redis.asyncio import Redis

from groundline_core import Settings
from groundline_sdk import AsyncGroundlineClient


def _live_stack_enabled() -> bool:
    return os.getenv("GROUNDLINE_RUN_LIVE_TESTS", "0") == "1"


@pytest.mark.integration
@pytest.mark.skipif(
    not _live_stack_enabled(), reason="Set GROUNDLINE_RUN_LIVE_TESTS=1 for live stack"
)
async def test_live_api_health_and_backing_stores() -> None:
    """Verify live API /health/live, /health/ready, Qdrant indexes, and Redis Streams."""
    settings = Settings()
    api_url = os.getenv("GROUNDLINE_API_URL", "http://127.0.0.1:8000")

    sdk = AsyncGroundlineClient(api_url)
    try:
        live = await sdk.health_live()
        assert live.status == "alive"

        ready = await sdk.health_ready()
        assert ready.status == "ready"
        for dep in ("postgresql", "qdrant", "redis", "object_storage"):
            assert ready.checks[dep]["status"] == "up"
    finally:
        await sdk.aclose()

    qdrant = QdrantClient(url=settings.qdrant_url, timeout=5)
    assert qdrant.collection_exists(settings.qdrant_default_collection)
    info = qdrant.get_collection(settings.qdrant_default_collection)
    for idx in (
        "tenant_id",
        "collection_id",
        "document_id",
        "document_version_id",
        "index_config_id",
        "collection_visibility",
        "collection_acl_principals",
        "visibility",
        "acl_principals",
        "acl_version",
        "status",
    ):
        assert idx in info.payload_schema

    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        streams = ("groundline:ingest", "groundline:reindex", "groundline:dlq", "groundline:eval")
        for stream in streams:
            groups = await redis_client.xinfo_groups(stream)
            assert any(g["name"] == "groundline-workers" for g in groups)
    finally:
        await redis_client.aclose()

    async with httpx.AsyncClient(timeout=3.0) as client:
        resp = await client.get(f"{api_url}/health/live")
        assert resp.status_code == 200
