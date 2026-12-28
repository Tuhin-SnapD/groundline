"""Minimal bootstrap Python SDK client with health probes."""

from typing import Any

import httpx
from pydantic import BaseModel


class HealthStatus(BaseModel):
    """Typed response model for /health/live and /health/ready."""

    status: str
    checks: dict[str, Any] = {}


class GroundlineClient:
    """Synchronous HTTP client for Groundline API."""

    def __init__(self, base_url: str, *, api_key: str | None = None, timeout: float = 10.0) -> None:
        headers: dict[str, str] = {}
        if api_key:
            headers["X-API-Key"] = api_key
        self._client = httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout)

    def health_live(self) -> HealthStatus:
        """Check API liveness."""
        response = self._client.get("/health/live")
        response.raise_for_status()
        return HealthStatus.model_validate(response.json())

    def health_ready(self) -> HealthStatus:
        """Check API and backing-service readiness."""
        response = self._client.get("/health/ready")
        response.raise_for_status()
        return HealthStatus.model_validate(response.json())

    def close(self) -> None:
        """Close underlying HTTP connection pool."""
        self._client.close()


class AsyncGroundlineClient:
    """Asynchronous HTTP client for Groundline API."""

    def __init__(self, base_url: str, *, api_key: str | None = None, timeout: float = 10.0) -> None:
        headers: dict[str, str] = {}
        if api_key:
            headers["X-API-Key"] = api_key
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout
        )

    async def health_live(self) -> HealthStatus:
        """Check API liveness."""
        response = await self._client.get("/health/live")
        response.raise_for_status()
        return HealthStatus.model_validate(response.json())

    async def health_ready(self) -> HealthStatus:
        """Check API and backing-service readiness."""
        response = await self._client.get("/health/ready")
        response.raise_for_status()
        return HealthStatus.model_validate(response.json())

    async def aclose(self) -> None:
        """Close underlying async HTTP connection pool."""
        await self._client.aclose()
