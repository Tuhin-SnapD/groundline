"""Tenant audit log query endpoints (`/api/v1/audit-events`)."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import and_, or_, select

from apps.api.dependencies import get_uow, require_permission
from apps.api.pagination import PageMeta, decode_cursor, encode_cursor
from groundline_core import AuditEventModel, AuthContext, Permission, UnitOfWorkPort

router = APIRouter(prefix="/audit-events", tags=["audit"])


class AuditEventResponse(BaseModel):
    """Immutable audit log record returned for tenant compliance inspection."""

    id: UUID
    tenant_id: UUID
    actor_id: UUID | None
    actor_type: str
    action: str
    resource_type: str
    resource_id: str
    outcome: str
    trace_id: str | None
    request_id: str | None
    details: dict[str, Any]
    created_at: datetime


class AuditEventListResponse(BaseModel):
    """Cursor-paginated list of tenant audit events."""

    items: list[AuditEventResponse]
    page: PageMeta


@router.get("", response_model=AuditEventListResponse)
async def list_audit_events(
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.AUDIT_READ))],
    uow: Annotated[UnitOfWorkPort, Depends(get_uow)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query()] = None,
    action: Annotated[str | None, Query(max_length=120)] = None,
    resource_type: Annotated[str | None, Query(max_length=64)] = None,
) -> AuditEventListResponse:
    """Query append-only tenant audit logs under PostgreSQL RLS (`audit:read` only)."""
    async with uow.session(ctx) as session:
        stmt = select(AuditEventModel).order_by(
            AuditEventModel.created_at.desc(), AuditEventModel.id.desc()
        )
        if action is not None:
            stmt = stmt.where(AuditEventModel.action == action)
        if resource_type is not None:
            stmt = stmt.where(AuditEventModel.resource_type == resource_type)
        if cursor is not None:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    AuditEventModel.created_at < cursor_ts,
                    and_(
                        AuditEventModel.created_at == cursor_ts,
                        AuditEventModel.id < cursor_id,
                    ),
                )
            )
        rows = list((await session.execute(stmt.limit(limit + 1))).scalars().all())

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        encode_cursor(page_rows[-1].created_at, page_rows[-1].id)
        if has_more and page_rows
        else None
    )

    return AuditEventListResponse(
        items=[
            AuditEventResponse(
                id=row.id,
                tenant_id=row.tenant_id,
                actor_id=row.actor_id,
                actor_type=row.actor_type,
                action=row.action,
                resource_type=row.resource_type,
                resource_id=row.resource_id,
                outcome=row.outcome,
                trace_id=row.trace_id,
                request_id=row.request_id,
                details=dict(row.details),
                created_at=row.created_at,
            )
            for row in page_rows
        ],
        page=PageMeta(next_cursor=next_cursor, has_more=has_more, limit=limit),
    )
