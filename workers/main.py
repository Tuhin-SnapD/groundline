"""Runtime worker loop for worker-ingestion (XREADGROUP, XAUTOCLAIM, OutboxRelay) and eval."""

import argparse
import asyncio
import os
import signal
from contextlib import suppress

from redis.asyncio import Redis

from groundline_core import (
    RedisStreamsJobQueue,
    S3ObjectStorage,
    Settings,
    StreamMessage,
    configure_logging,
    configure_telemetry,
    create_app_engine,
    create_session_factory,
    get_logger,
    get_settings,
)
from groundline_embeddings import (
    CachedEmbeddingProvider,
    DeterministicEmbeddingProvider,
    OpenAICompatibleEmbeddingProvider,
)
from groundline_processing import ProcessingPipeline
from groundline_retrieval import QdrantVectorStore
from workers.persistence import PostgresWorkerPersistence

STREAM_GROUPS: dict[str, tuple[str, ...]] = {
    "ingestion": ("groundline:ingest", "groundline:reindex", "groundline:dlq"),
    "eval": ("groundline:eval",),
}


def _build_embedding_provider(settings: Settings, redis_client: Redis) -> CachedEmbeddingProvider:
    if settings.embedding_provider == "openai" and settings.embedding_api_base:
        delegate: DeterministicEmbeddingProvider | OpenAICompatibleEmbeddingProvider = (
            OpenAICompatibleEmbeddingProvider(
                base_url=settings.embedding_api_base,
                api_key=settings.embedding_api_key,
            )
        )
    else:
        delegate = DeterministicEmbeddingProvider()
    return CachedEmbeddingProvider(delegate, redis_client=redis_client)


class IngestionWorkerRuntime:
    """Processes ingestion, reindex, and purge messages cleanly with crash recovery."""

    def __init__(
        self,
        *,
        settings: Settings,
        queue: RedisStreamsJobQueue,
        persistence: PostgresWorkerPersistence,
        pipeline: ProcessingPipeline,
        storage: S3ObjectStorage,
        vectors: QdrantVectorStore,
        consumer_name: str,
    ) -> None:
        self._settings = settings
        self._queue = queue
        self._persistence = persistence
        self._pipeline = pipeline
        self._storage = storage
        self._vectors = vectors
        self._consumer = consumer_name
        self._logger = get_logger(__name__).bind(consumer=consumer_name)

    async def handle_message(self, msg: StreamMessage) -> None:
        """Process one stream entry; XACK only on durable completion or DLQ quarantine."""
        env = msg.envelope
        if msg.delivery_count > self._settings.worker_max_attempts:
            await self._persistence.mark_job_dead_lettered(
                tenant_id=env.tenant_id,
                document_version_id=env.document_version_id,
                job_id=env.job_id,
                reason="Exceeded maximum delivery attempts via XAUTOCLAIM recovery.",
            )
            await self._queue.send_to_dlq(
                msg.stream,
                msg.message_id,
                env,
                reason="Exceeded maximum delivery attempts",
            )
            return

        try:
            if env.job_type == "delete":
                await self._persistence.purge_deleted_document(
                    envelope=env,
                    object_storage=self._storage,
                    vector_store=self._vectors,
                    default_vector_namespace=self._settings.qdrant_default_collection,
                )
            else:
                await self._pipeline.process_job(env)
            await self._queue.ack(msg.stream, msg.message_id)
        except Exception as exc:
            self._logger.error(
                "worker_job_transient_error",
                job_id=str(env.job_id),
                job_type=env.job_type,
                error=type(exc).__name__,
            )
            await self._persistence.mark_job_failed(
                tenant_id=env.tenant_id,
                document_version_id=env.document_version_id,
                job_id=env.job_id,
                error_code=type(exc).__name__.upper(),
                error_detail=str(exc),
                permanent=False,
            )

    async def poll_once(self, *, block_ms: int = 1000) -> int:
        """Execute one iteration of outbox relay, XAUTOCLAIM recovery, and XREADGROUP."""
        processed = 0
        with suppress(Exception):
            await self._persistence.flush_outbox(self._queue)

        active_streams = ("groundline:ingest", "groundline:reindex")
        for stream in active_streams:
            reclaimed = await self._queue.reclaim_stale(
                stream,
                consumer_name=self._consumer,
                min_idle_ms=self._settings.worker_claim_idle_ms,
                count=5,
            )
            for msg in reclaimed:
                await self.handle_message(msg)
                processed += 1

        messages = await self._queue.read_group(
            active_streams,
            consumer_name=self._consumer,
            count=5,
            block_ms=block_ms,
        )
        for msg in messages:
            await self.handle_message(msg)
            processed += 1
        return processed


async def run_worker(role: str) -> None:
    """Run worker event loop cleanly until SIGTERM/SIGINT."""
    settings = get_settings()
    configure_logging(level=settings.groundline_log_level, json_logs=settings.groundline_log_json)
    configure_telemetry(
        service_name=f"groundline-worker-{role}",
        otlp_endpoint=settings.otel_exporter_otlp_endpoint,
        enabled=settings.otel_enabled,
    )
    logger = get_logger(__name__).bind(worker_role=role)

    engine = create_app_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    queue = RedisStreamsJobQueue(redis_client)
    vectors = QdrantVectorStore(settings)
    storage = S3ObjectStorage(settings)
    persistence = PostgresWorkerPersistence(session_factory)
    embeddings = _build_embedding_provider(settings, redis_client)
    pipeline = ProcessingPipeline(
        persistence=persistence,
        object_storage=storage,
        embedding_provider=embeddings,
        vector_store=vectors,
    )
    consumer_name = f"{role}-{os.getpid()}"
    runtime = IngestionWorkerRuntime(
        settings=settings,
        queue=queue,
        persistence=persistence,
        pipeline=pipeline,
        storage=storage,
        vectors=vectors,
        consumer_name=consumer_name,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    try:
        await queue.ensure_groups(STREAM_GROUPS[role])
        logger.info("worker_ready", streams=STREAM_GROUPS[role], consumer=consumer_name)
        while not stop_event.is_set():
            if role == "ingestion":
                try:
                    await runtime.poll_once(block_ms=1000)
                except Exception as exc:
                    logger.warning("worker_poll_error", error=type(exc).__name__)
                    await asyncio.sleep(1.0)
            else:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop_event.wait(), timeout=5.0)
    finally:
        logger.info("worker_shutting_down")
        await vectors.close()
        await redis_client.aclose()
        await engine.dispose()


def main() -> None:
    """CLI entrypoint for Groundline async workers."""
    parser = argparse.ArgumentParser(description="Groundline async worker")
    parser.add_argument("--role", choices=("ingestion", "eval"), default="ingestion")
    args = parser.parse_args()
    with suppress(KeyboardInterrupt):
        asyncio.run(run_worker(args.role))


if __name__ == "__main__":
    main()
