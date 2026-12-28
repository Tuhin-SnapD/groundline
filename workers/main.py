"""Bootstrap entrypoint for worker-ingestion and worker-eval consumer groups."""

import argparse
import asyncio
import signal
from contextlib import suppress

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from groundline_core import configure_logging, configure_telemetry, get_logger, get_settings

STREAM_GROUPS: dict[str, tuple[str, ...]] = {
    "ingestion": ("groundline:ingest", "groundline:reindex", "groundline:dlq"),
    "eval": ("groundline:eval",),
}
CONSUMER_GROUP = "groundline-workers"


async def ensure_stream_groups(redis_client: Redis, role: str) -> None:
    """Idempotently ensure Redis Streams and consumer groups exist."""
    for stream in STREAM_GROUPS[role]:
        with suppress(ResponseError):
            await redis_client.xgroup_create(
                name=stream,
                groupname=CONSUMER_GROUP,
                id="0",
                mkstream=True,
            )


async def run_worker(role: str) -> None:
    """Run bootstrap worker loop until SIGTERM/SIGINT."""
    settings = get_settings()
    configure_logging(level=settings.groundline_log_level, json_logs=settings.groundline_log_json)
    configure_telemetry(
        service_name=f"groundline-worker-{role}",
        otlp_endpoint=settings.otel_exporter_otlp_endpoint,
        enabled=settings.otel_enabled,
    )
    logger = get_logger(__name__).bind(worker_role=role)

    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    try:
        await ensure_stream_groups(redis_client, role)
        logger.info("worker_ready", streams=STREAM_GROUPS[role], consumer_group=CONSUMER_GROUP)
        while not stop_event.is_set():
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=5.0)
    finally:
        logger.info("worker_shutting_down")
        await redis_client.aclose()


def main() -> None:
    """CLI entrypoint for Groundline async workers."""
    parser = argparse.ArgumentParser(description="Groundline async worker")
    parser.add_argument("--role", choices=("ingestion", "eval"), default="ingestion")
    args = parser.parse_args()
    with suppress(KeyboardInterrupt):
        asyncio.run(run_worker(args.role))


if __name__ == "__main__":
    main()
