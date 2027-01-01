"""Embedding provider adapters and tenant-isolated query embedding cache (`ADR-007`)."""

import hashlib
import json
import math
import re
import time
from uuid import UUID

import httpx
from redis.asyncio import Redis

from groundline_core import (
    CircuitBreaker,
    DependencyUnavailableError,
    EmbeddingBatchResult,
    EmbeddingProviderPort,
    EmbeddingVectorResult,
    ModelSpec,
    RetryPolicy,
    get_logger,
)
from groundline_embeddings.validator import ModelValidator

_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")
_LOGGER = get_logger(__name__)


def _deterministic_embed_text(text: str, dimensions: int) -> list[float]:
    """Produce a deterministic L2-normalized dense vector via signed feature hashing."""
    vec = [0.0] * dimensions
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        tokens = [text.lower() or "empty"]

    # Unigrams + bigrams + character 4-grams capture exact identifiers and lexical overlap
    features: list[str] = list(tokens)
    features.extend(f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1))
    for tok in tokens:
        if len(tok) >= 4:
            features.extend(tok[i : i + 4] for i in range(len(tok) - 3))

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[bucket] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


class DeterministicEmbeddingProvider:
    """Offline reproducible embedding provider for local dev and integration suites."""

    async def embed_documents(
        self,
        texts: list[str],
        model: ModelSpec,
        *,
        tenant_id: UUID,
    ) -> EmbeddingBatchResult:
        """Generate normalized deterministic vectors matching `model.dimensions`."""
        _ = tenant_id
        start = time.perf_counter()
        vectors = [_deterministic_embed_text(text, model.dimensions) for text in texts]
        for vec in vectors:
            ModelValidator.assert_compatible(len(vec), model)
        tokens = sum(max(1, len(text.split())) for text in texts)
        return EmbeddingBatchResult(
            vectors=vectors,
            provider=model.provider,
            model=model.model,
            model_version=model.model_version,
            dimensions=model.dimensions,
            total_tokens=tokens,
            latency_ms=(time.perf_counter() - start) * 1000.0,
        )

    async def embed_query(
        self,
        text: str,
        model: ModelSpec,
        *,
        tenant_id: UUID,
    ) -> EmbeddingVectorResult:
        """Generate normalized deterministic query vector."""
        batch = await self.embed_documents([text], model, tenant_id=tenant_id)
        return EmbeddingVectorResult(
            vector=batch.vectors[0],
            provider=batch.provider,
            model=batch.model,
            model_version=batch.model_version,
            dimensions=batch.dimensions,
            total_tokens=batch.total_tokens,
            latency_ms=batch.latency_ms,
            cache_hit=False,
        )


class OpenAICompatibleEmbeddingProvider:
    """HTTP adapter supporting OpenAI and Ollama/vLLM OpenAI-compatible `/embeddings`."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._retry = RetryPolicy(
            max_attempts=3,
            retryable_exceptions=(httpx.TimeoutException, httpx.TransportError, OSError),
        )
        self._breaker = CircuitBreaker(failure_threshold=5, recovery_timeout_seconds=30.0)

    async def embed_documents(
        self,
        texts: list[str],
        model: ModelSpec,
        *,
        tenant_id: UUID,
    ) -> EmbeddingBatchResult:
        """Batch embed texts via OpenAI-compatible REST endpoint with retries & validation."""
        _ = tenant_id
        if not texts:
            return EmbeddingBatchResult(
                vectors=[],
                provider=model.provider,
                model=model.model,
                model_version=model.model_version,
                dimensions=model.dimensions,
                total_tokens=0,
                latency_ms=0.0,
            )

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        start = time.perf_counter()

        async def _call() -> dict[str, object]:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/embeddings",
                    headers=headers,
                    json={"model": model.model, "input": texts},
                )
                if resp.status_code in {429, 500, 502, 503, 504}:
                    raise httpx.TransportError(f"Transient provider status {resp.status_code}")
                resp.raise_for_status()
                data: dict[str, object] = resp.json()
                return data

        try:
            payload = await self._breaker.call(lambda: self._retry.execute(_call))
        except Exception as exc:
            raise DependencyUnavailableError(
                f"Embedding provider unavailable: {type(exc).__name__}",
                error_code="EMBEDDING_PROVIDER_ERROR",
            ) from exc

        raw_items = payload.get("data")
        if not isinstance(raw_items, list) or len(raw_items) != len(texts):
            raise DependencyUnavailableError(
                "Malformed response returned by embedding provider.",
                error_code="EMBEDDING_PROVIDER_ERROR",
            )

        ordered = sorted(raw_items, key=lambda item: int(item.get("index", 0)))
        vectors: list[list[float]] = []
        for item in ordered:
            vec = [float(x) for x in item["embedding"]]
            ModelValidator.assert_compatible(len(vec), model)
            vectors.append(vec)

        usage = payload.get("usage")
        total_tokens = (
            int(usage.get("total_tokens", 0)) if isinstance(usage, dict) else 0
        )

        return EmbeddingBatchResult(
            vectors=vectors,
            provider=model.provider,
            model=model.model,
            model_version=model.model_version,
            dimensions=model.dimensions,
            total_tokens=total_tokens,
            latency_ms=(time.perf_counter() - start) * 1000.0,
        )

    async def embed_query(
        self,
        text: str,
        model: ModelSpec,
        *,
        tenant_id: UUID,
    ) -> EmbeddingVectorResult:
        """Embed a single query text."""
        batch = await self.embed_documents([text], model, tenant_id=tenant_id)
        return EmbeddingVectorResult(
            vector=batch.vectors[0],
            provider=batch.provider,
            model=batch.model,
            model_version=batch.model_version,
            dimensions=batch.dimensions,
            total_tokens=batch.total_tokens,
            latency_ms=batch.latency_ms,
            cache_hit=False,
        )


class CachedEmbeddingProvider:
    """Wraps an EmbeddingProviderPort with tenant-scoped query vector caching in Redis."""

    def __init__(
        self,
        delegate: EmbeddingProviderPort,
        *,
        redis_client: Redis | None = None,
        ttl_seconds: int = 300,
    ) -> None:
        self._delegate = delegate
        self._redis = redis_client
        self._ttl_seconds = ttl_seconds

    def _query_cache_key(self, tenant_id: UUID, model: ModelSpec, text: str) -> str:
        query_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return f"emb:{tenant_id}:{model.model_version}:{model.dimensions}:{query_sha}"

    async def embed_documents(
        self,
        texts: list[str],
        model: ModelSpec,
        *,
        tenant_id: UUID,
    ) -> EmbeddingBatchResult:
        """Delegate document batch embedding directly without caching."""
        return await self._delegate.embed_documents(texts, model, tenant_id=tenant_id)

    async def embed_query(
        self,
        text: str,
        model: ModelSpec,
        *,
        tenant_id: UUID,
    ) -> EmbeddingVectorResult:
        """Check tenant-scoped Redis cache before calling underlying embedding provider."""
        cache_key = self._query_cache_key(tenant_id, model, text)
        if self._redis is not None and self._ttl_seconds > 0:
            try:
                cached = await self._redis.get(cache_key)
                if isinstance(cached, str) and cached:
                    raw_vec = [float(x) for x in json.loads(cached)]
                    ModelValidator.assert_compatible(len(raw_vec), model)
                    return EmbeddingVectorResult(
                        vector=raw_vec,
                        provider=model.provider,
                        model=model.model,
                        model_version=model.model_version,
                        dimensions=model.dimensions,
                        total_tokens=0,
                        latency_ms=0.5,
                        cache_hit=True,
                    )
            except Exception as exc:
                _LOGGER.warning("embedding_cache_read_failed", error=type(exc).__name__)

        result = await self._delegate.embed_query(text, model, tenant_id=tenant_id)
        if self._redis is not None and self._ttl_seconds > 0:
            try:
                await self._redis.set(
                    cache_key,
                    json.dumps(result.vector),
                    ex=self._ttl_seconds,
                )
            except Exception as exc:
                _LOGGER.warning("embedding_cache_write_failed", error=type(exc).__name__)
        return result
