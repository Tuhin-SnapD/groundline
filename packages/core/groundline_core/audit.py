"""Append-only audit logging and sensitive credential redaction helpers."""

from typing import Any, Protocol
from uuid import UUID

from opentelemetry import trace
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from groundline_core.models import AuditEventModel
from groundline_core.rbac import AuthContext

_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "credential",
        "key_hash",
        "password",
        "pepper",
        "secret",
        "token",
        "x-api-key",
    }
)


def redact_sensitive_mapping(payload: dict[str, Any]) -> dict[str, Any]:
    """Recursively mask sensitive fields before persisting audit details or emitting logs."""
    sanitized: dict[str, Any] = {}
    for key, value in payload.items():
        lowered = key.lower()
        if lowered in _SENSITIVE_KEYS or any(
            marker in lowered for marker in ("secret", "password", "token", "api_key")
        ):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = redact_sensitive_mapping(value)
        elif isinstance(value, list):
            sanitized[key] = [
                redact_sensitive_mapping(item) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            sanitized[key] = value
    return sanitized


class AuditEventCreate(BaseModel):
    """Input payload for appending an immutable audit event."""

    action: str
    resource_type: str
    resource_id: str
    outcome: str = "success"
    details: dict[str, Any] = Field(default_factory=dict)


class AuditLoggerPort(Protocol):
    """Port for recording append-only security and governance events."""

    async def record(
        self,
        session: AsyncSession,
        ctx: AuthContext,
        event: AuditEventCreate,
    ) -> UUID:
        """Persist an audit event within the caller's RLS-bound tenant transaction."""
        ...


class PostgresAuditLogger:
    """Append-only PostgreSQL audit logger writing into `audit_events`."""

    async def record(
        self,
        session: AsyncSession,
        ctx: AuthContext,
        event: AuditEventCreate,
    ) -> UUID:
        """Insert a redacted AuditEvent row in the current tenant transaction."""
        span_ctx = trace.get_current_span().get_span_context()
        trace_id = format(span_ctx.trace_id, "032x") if span_ctx.is_valid else None

        row = AuditEventModel(
            tenant_id=ctx.tenant_id,
            actor_id=ctx.actor_id,
            actor_type=ctx.actor_type,
            action=event.action,
            resource_type=event.resource_type,
            resource_id=event.resource_id,
            outcome=event.outcome,
            trace_id=trace_id,
            request_id=ctx.request_id,
            details=redact_sensitive_mapping(event.details),
        )
        session.add(row)
        await session.flush()
        return row.id
