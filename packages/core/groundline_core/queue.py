"""Redis Streams consumer-group job queue implementing JobQueuePort (`ADR-005`)."""

import json
from contextlib import suppress
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import ResponseError

from groundline_core.ports import JobEnvelope, StreamMessage

CONSUMER_GROUP = "groundline-workers"
DLQ_STREAM = "groundline:dlq"


def _encode_envelope(envelope: JobEnvelope) -> dict[str, str]:
    data: dict[str, str] = {
        "job_id": str(envelope.job_id),
        "tenant_id": str(envelope.tenant_id),
        "job_type": envelope.job_type,
        "document_id": str(envelope.document_id),
        "document_version_id": str(envelope.document_version_id),
        "attempt": str(envelope.attempt),
    }
    if envelope.index_config_id is not None:
        data["index_config_id"] = str(envelope.index_config_id)
    if envelope.traceparent is not None:
        data["traceparent"] = envelope.traceparent
    return data


def _decode_envelope(raw: dict[str, str]) -> JobEnvelope:
    return JobEnvelope(
        job_id=UUID(raw["job_id"]),
        tenant_id=UUID(raw["tenant_id"]),
        job_type=raw["job_type"],
        document_id=UUID(raw["document_id"]),
        document_version_id=UUID(raw["document_version_id"]),
        index_config_id=(
            UUID(raw["index_config_id"]) if raw.get("index_config_id") else None
        ),
        attempt=int(raw.get("attempt", "1")),
        traceparent=raw.get("traceparent") or None,
    )


class RedisStreamsJobQueue:
    """At-least-once job dispatcher using Redis Streams XREADGROUP, XACK, and XAUTOCLAIM."""

    def __init__(
        self,
        redis_client: Redis,
        *,
        consumer_group: str = CONSUMER_GROUP,
        dlq_stream: str = DLQ_STREAM,
    ) -> None:
        self._redis = redis_client
        self._group = consumer_group
        self._dlq_stream = dlq_stream

    async def ensure_groups(self, streams: tuple[str, ...]) -> None:
        """Idempotently initialize consumer groups and backing streams."""
        for stream in streams:
            with suppress(ResponseError):
                await self._redis.xgroup_create(
                    name=stream,
                    groupname=self._group,
                    id="0",
                    mkstream=True,
                )

    async def enqueue(self, stream: str, envelope: JobEnvelope) -> str:
        """Append opaque job envelope IDs to target Redis Stream."""
        fields: dict[object, object] = {
            k: v for k, v in _encode_envelope(envelope).items()
        }
        msg_id = await self._redis.xadd(
            name=stream,
            fields=fields,  # type: ignore[arg-type]
            maxlen=100_000,
            approximate=True,
        )
        return str(msg_id)

    async def read_group(
        self,
        streams: tuple[str, ...],
        *,
        consumer_name: str,
        count: int = 5,
        block_ms: int = 1000,
    ) -> list[StreamMessage]:
        """Read unconsumed entries from streams using consumer group."""
        if not streams:
            return []
        stream_map: dict[object, object] = {stream: ">" for stream in streams}
        raw = await self._redis.xreadgroup(
            groupname=self._group,
            consumername=consumer_name,
            streams=stream_map,  # type: ignore[arg-type]
            count=count,
            block=block_ms,
        )
        messages: list[StreamMessage] = []
        for stream_name, entries in raw:
            for msg_id, fields in entries:
                decoded = {str(k): str(v) for k, v in fields.items()}
                messages.append(
                    StreamMessage(
                        stream=str(stream_name),
                        message_id=str(msg_id),
                        envelope=_decode_envelope(decoded),
                        delivery_count=1,
                    )
                )
        return messages

    async def ack(self, stream: str, message_id: str) -> None:
        """Acknowledge message only after Postgres/Qdrant persistence commits."""
        await self._redis.xack(stream, self._group, message_id)

    async def reclaim_stale(
        self,
        stream: str,
        *,
        consumer_name: str,
        min_idle_ms: int,
        count: int = 10,
    ) -> list[StreamMessage]:
        """Reclaim stalled pending entries via XAUTOCLAIM after worker crash/lease expiry."""
        result = await self._redis.xautoclaim(
            name=stream,
            groupname=self._group,
            consumername=consumer_name,
            min_idle_time=min_idle_ms,
            start_id="0-0",
            count=count,
        )
        # redis-py returns (next_start_id, [(msg_id, fields), ...], deleted_ids)
        entries = result[1] if len(result) > 1 else []
        messages: list[StreamMessage] = []
        for msg_id, fields in entries:
            if not fields:
                continue
            decoded = {str(k): str(v) for k, v in fields.items()}
            messages.append(
                StreamMessage(
                    stream=stream,
                    message_id=str(msg_id),
                    envelope=_decode_envelope(decoded),
                    delivery_count=2,
                )
            )
        return messages

    async def send_to_dlq(
        self,
        source_stream: str,
        message_id: str,
        envelope: JobEnvelope,
        *,
        reason: str,
    ) -> str:
        """Move poison/exhausted job to DLQ stream and ACK source message."""
        payload = _encode_envelope(envelope)
        payload["source_stream"] = source_stream
        payload["source_message_id"] = message_id
        payload["reason"] = reason[:500]
        payload["raw_envelope"] = json.dumps(payload, sort_keys=True)
        dlq_id = await self._redis.xadd(
            name=self._dlq_stream,
            fields=payload,  # type: ignore[arg-type]
            maxlen=50_000,
            approximate=True,
        )
        await self.ack(source_stream, message_id)
        return str(dlq_id)
