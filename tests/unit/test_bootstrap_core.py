"""Bootstrap unit tests for settings, RFC 9457 error formatting, and health endpoints."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.health import DependencyCheck, ReadinessResponse
from apps.api.main import create_app
from groundline_core import AuthenticationError, Settings


@pytest.mark.unit
def test_settings_defaults() -> None:
    """Verify baseline settings load with expected safe defaults."""
    settings = Settings()
    assert settings.qdrant_default_collection == "chunks_1536_cosine"
    assert settings.qdrant_vector_dimensions == 1536
    assert settings.otel_enabled is False


@pytest.mark.unit
def test_health_live_and_error_handler() -> None:
    """Verify /health/live, X-Request-ID header, and RFC 9457 ProblemDetail error responses."""
    app = create_app(Settings())

    @app.get("/_test/auth-fail")
    async def auth_fail() -> None:
        raise AuthenticationError("Missing API key")

    with TestClient(app) as client:
        live = client.get("/health/live", headers={"X-Request-ID": "req-test-123"})
        assert live.status_code == 200
        assert live.json() == {"status": "alive", "checks": {}}
        assert live.headers["X-Request-ID"] == "req-test-123"

        err = client.get("/_test/auth-fail")
        assert err.status_code == 401
        assert err.headers["content-type"].startswith("application/problem+json")
        body = err.json()
        assert body["error_code"] == "AUTH_INVALID_CREDENTIAL"
        assert body["status"] == 401
        assert body["detail"] == "Missing API key"


@pytest.mark.unit
def test_health_ready_returns_503_when_dependency_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify /health/ready returns 503 Service Unavailable if any backing store is down."""

    async def fake_readiness(**_kwargs: object) -> ReadinessResponse:
        return ReadinessResponse(
            status="not_ready",
            checks={
                "postgresql": DependencyCheck(status="up", latency_ms=2),
                "qdrant": DependencyCheck(status="down", latency_ms=5, detail="ConnectError"),
                "redis": DependencyCheck(status="up", latency_ms=1),
                "object_storage": DependencyCheck(status="up", latency_ms=4),
            },
        )

    @asynccontextmanager
    async def noop_lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = Settings()
        app.state.db_engine = object()
        app.state.redis_client = object()
        yield

    monkeypatch.setattr("apps.api.main.run_readiness_checks", fake_readiness)
    app = create_app(Settings())
    app.router.lifespan_context = noop_lifespan

    with TestClient(app) as client:
        resp = client.get("/health/ready")
        assert resp.status_code == 503
        assert resp.json()["status"] == "not_ready"
        assert resp.json()["checks"]["qdrant"]["status"] == "down"
