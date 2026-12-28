"""Contract tests for Python SDK health probes against RAG-API-001 schema."""

import httpx
import pytest

from groundline_sdk import AsyncGroundlineClient, GroundlineClient


@pytest.mark.contract
def test_sync_sdk_health_contract() -> None:
    """Verify GroundlineClient parses /health/live and /health/ready contracts."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/live":
            return httpx.Response(200, json={"status": "alive", "checks": {}})
        if request.url.path == "/health/ready":
            return httpx.Response(
                200,
                json={
                    "status": "ready",
                    "checks": {
                        "postgresql": {"status": "up", "latency_ms": 2},
                        "qdrant": {"status": "up", "latency_ms": 3},
                    },
                },
            )
        return httpx.Response(404)

    sdk = GroundlineClient("http://groundline.test")
    sdk._client = httpx.Client(
        base_url="http://groundline.test",
        transport=httpx.MockTransport(handler),
    )
    try:
        live = sdk.health_live()
        ready = sdk.health_ready()
        assert live.status == "alive"
        assert ready.status == "ready"
        assert ready.checks["postgresql"]["status"] == "up"
    finally:
        sdk.close()


@pytest.mark.contract
async def test_async_sdk_health_contract() -> None:
    """Verify AsyncGroundlineClient parses /health/live and /health/ready contracts."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/live":
            return httpx.Response(200, json={"status": "alive", "checks": {}})
        return httpx.Response(200, json={"status": "ready", "checks": {}})

    sdk = AsyncGroundlineClient("http://groundline.test")
    sdk._client = httpx.AsyncClient(
        base_url="http://groundline.test",
        transport=httpx.MockTransport(handler),
    )
    try:
        live = await sdk.health_live()
        ready = await sdk.health_ready()
        assert live.status == "alive"
        assert ready.status == "ready"
    finally:
        await sdk.aclose()
