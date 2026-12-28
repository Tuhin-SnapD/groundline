"""Health check probes for PostgreSQL, Qdrant, Redis, and S3-compatible object storage."""

import asyncio
import time
from typing import Any

import boto3
import httpx
from botocore.client import BaseClient
from botocore.config import Config as BotoConfig
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from groundline_core.config import Settings


class DependencyCheck(BaseModel):
    """Single dependency probe status."""

    status: str
    latency_ms: int
    detail: str | None = None


class ReadinessResponse(BaseModel):
    """Response contract matching RAG-API-001 §3.4."""

    status: str
    checks: dict[str, DependencyCheck]


async def check_postgresql(engine: AsyncEngine) -> DependencyCheck:
    """Verify PostgreSQL connectivity using the runtime groundline_app role."""
    start = time.perf_counter()
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return DependencyCheck(
            status="up",
            latency_ms=max(1, int((time.perf_counter() - start) * 1000)),
        )
    except Exception as exc:
        return DependencyCheck(
            status="down",
            latency_ms=max(1, int((time.perf_counter() - start) * 1000)),
            detail=type(exc).__name__,
        )


async def check_qdrant(settings: Settings) -> DependencyCheck:
    """Verify Qdrant HTTP readiness."""
    start = time.perf_counter()
    headers: dict[str, str] = {}
    if settings.qdrant_api_key:
        headers["api-key"] = settings.qdrant_api_key
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{settings.qdrant_url.rstrip('/')}/readyz", headers=headers)
            resp.raise_for_status()
        return DependencyCheck(
            status="up",
            latency_ms=max(1, int((time.perf_counter() - start) * 1000)),
        )
    except Exception as exc:
        return DependencyCheck(
            status="down",
            latency_ms=max(1, int((time.perf_counter() - start) * 1000)),
            detail=type(exc).__name__,
        )


async def check_redis(redis_client: Redis) -> DependencyCheck:
    """Verify Redis PING response."""
    start = time.perf_counter()
    try:
        pong = await redis_client.ping()
        if not pong:
            raise RuntimeError("Redis ping returned false")
        return DependencyCheck(
            status="up",
            latency_ms=max(1, int((time.perf_counter() - start) * 1000)),
        )
    except Exception as exc:
        return DependencyCheck(
            status="down",
            latency_ms=max(1, int((time.perf_counter() - start) * 1000)),
            detail=type(exc).__name__,
        )


def _create_s3_client(settings: Settings) -> BaseClient:
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key_id,
        aws_secret_access_key=settings.s3_secret_access_key,
        region_name=settings.s3_region,
        use_ssl=settings.s3_use_ssl,
        config=BotoConfig(connect_timeout=2, read_timeout=2, retries={"max_attempts": 1}),
    )


async def check_object_storage(settings: Settings) -> DependencyCheck:
    """Verify S3/MinIO connectivity and target bucket visibility."""
    start = time.perf_counter()

    def _head_bucket() -> Any:
        client = _create_s3_client(settings)
        return client.head_bucket(Bucket=settings.s3_bucket)

    try:
        await asyncio.to_thread(_head_bucket)
        return DependencyCheck(
            status="up",
            latency_ms=max(1, int((time.perf_counter() - start) * 1000)),
        )
    except Exception as exc:
        return DependencyCheck(
            status="down",
            latency_ms=max(1, int((time.perf_counter() - start) * 1000)),
            detail=type(exc).__name__,
        )


async def run_readiness_checks(
    *,
    engine: AsyncEngine,
    redis_client: Redis,
    settings: Settings,
) -> ReadinessResponse:
    """Run all core dependency checks concurrently."""
    pg_res, qdrant_res, redis_res, s3_res = await asyncio.gather(
        check_postgresql(engine),
        check_qdrant(settings),
        check_redis(redis_client),
        check_object_storage(settings),
    )
    checks = {
        "postgresql": pg_res,
        "qdrant": qdrant_res,
        "redis": redis_res,
        "object_storage": s3_res,
    }
    all_up = all(c.status == "up" for c in checks.values())
    return ReadinessResponse(status="ready" if all_up else "not_ready", checks=checks)
