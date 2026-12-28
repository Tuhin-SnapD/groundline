"""Cursor-based pagination schemas and token encoding matching RAG-API-001 §1.4."""

import base64
import binascii
import json
from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel

from groundline_core import ValidationError


class PageMeta(BaseModel):
    """Pagination metadata returned on list endpoints."""

    next_cursor: str | None
    has_more: bool
    limit: int


def encode_cursor(created_at: datetime, item_id: UUID) -> str:
    """Encode a deterministic `(created_at, id)` keyset cursor as URL-safe base64 JSON."""
    payload = {"created_at": created_at.astimezone(UTC).isoformat(), "id": str(item_id)}
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    """Decode and validate an opaque keyset pagination cursor."""
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        payload = json.loads(decoded)
        created_at = datetime.fromisoformat(str(payload["created_at"]))
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        item_id = UUID(str(payload["id"]))
        return created_at, item_id
    except (ValueError, KeyError, TypeError, binascii.Error) as exc:
        raise ValidationError(
            "Malformed pagination cursor.",
            error_code="VALIDATION_ERROR",
        ) from exc
