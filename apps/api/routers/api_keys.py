"""Scoped API key issuance, listing, and immediate revocation endpoints (`/api/v1/api-keys`)."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select

from apps.api.dependencies import (
    get_audit_logger,
    get_auth_resolver,
    get_settings_dep,
    get_uow,
    require_permission,
)
from apps.api.pagination import PageMeta, decode_cursor, encode_cursor
from groundline_core import (
    ALL_TENANT_PERMISSIONS,
    APIKeyModel,
    AuditEventCreate,
    AuditLoggerPort,
    AuthContext,
    AuthorizationError,
    AuthResolverPort,
    Permission,
    ResourceNotFoundError,
    Settings,
    UnitOfWorkPort,
    ValidationError,
    generate_api_key,
)

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


class APIKeyCreateRequest(BaseModel):
    """Request payload for issuing a tenant-scoped API key."""

    name: str = Field(min_length=2, max_length=120)
    scopes: list[str] = Field(min_length=1)
    allowed_collection_ids: list[UUID] | None = None
    expires_at: datetime | None = None
    user_id: UUID | None = None


class APIKeySummary(BaseModel):
    """Non-secret persisted API key metadata."""

    id: UUID
    tenant_id: UUID
    user_id: UUID | None
    name: str
    key_prefix: str
    scopes: list[str]
    allowed_collection_ids: list[UUID] | None
    expires_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class APIKeyCreatedResponse(APIKeySummary):
    """One-time issuance response returning the plaintext `glk_...` credential."""

    api_key: str


class APIKeyListResponse(BaseModel):
    """Cursor-paginated list of tenant API keys."""

    items: list[APIKeySummary]
    page: PageMeta


@router.post("", response_model=APIKeyCreatedResponse, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    payload: APIKeyCreateRequest,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.API_KEYS_WRITE))],
    uow: Annotated[UnitOfWorkPort, Depends(get_uow)],
    audit_logger: Annotated[AuditLoggerPort, Depends(get_audit_logger)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> APIKeyCreatedResponse:
    """Mint a least-privilege tenant-scoped API key (`key_hash` stored, plaintext shown once)."""
    unknown_scopes = set(payload.scopes) - ALL_TENANT_PERMISSIONS
    if unknown_scopes:
        raise ValidationError(
            f"Unknown permission scopes requested: {sorted(unknown_scopes)}.",
            error_code="VALIDATION_ERROR",
        )

    escalated_scopes = set(payload.scopes) - ctx.permissions
    if escalated_scopes:
        raise AuthorizationError(
            "Cannot issue an API key with scopes exceeding the caller's permissions.",
            error_code="AUTHZ_FORBIDDEN",
        )

    if payload.expires_at is not None:
        exp = (
            payload.expires_at
            if payload.expires_at.tzinfo is not None
            else payload.expires_at.replace(tzinfo=UTC)
        )
        if exp <= datetime.now(UTC):
            raise ValidationError(
                "API key expiration timestamp must be in the future.",
                error_code="VALIDATION_ERROR",
            )

    raw_key, key_prefix, key_hash = generate_api_key(pepper=settings.api_key_pepper)
    key_id = uuid4()
    deduped_scopes = sorted(set(payload.scopes))
    allowed_cols = (
        [str(cid) for cid in payload.allowed_collection_ids]
        if payload.allowed_collection_ids is not None
        else None
    )

    async with uow.session(ctx) as session:
        model = APIKeyModel(
            id=key_id,
            tenant_id=ctx.tenant_id,
            user_id=payload.user_id,
            name=payload.name.strip(),
            key_prefix=key_prefix,
            key_hash=key_hash,
            scopes=deduped_scopes,
            allowed_collection_ids=allowed_cols,
            expires_at=payload.expires_at,
        )
        session.add(model)
        await session.flush()

        await audit_logger.record(
            session,
            ctx,
            AuditEventCreate(
                action="api_key.created",
                resource_type="api_key",
                resource_id=str(key_id),
                outcome="success",
                details={
                    "key_prefix": key_prefix,
                    "scopes": deduped_scopes,
                    "allowed_collection_count": (
                        len(allowed_cols) if allowed_cols is not None else None
                    ),
                },
            ),
        )

    return APIKeyCreatedResponse(
        id=model.id,
        tenant_id=model.tenant_id,
        user_id=model.user_id,
        name=model.name,
        key_prefix=model.key_prefix,
        scopes=list(model.scopes),
        allowed_collection_ids=(
            [UUID(cid) for cid in model.allowed_collection_ids]
            if model.allowed_collection_ids is not None
            else None
        ),
        expires_at=model.expires_at,
        revoked_at=model.revoked_at,
        created_at=model.created_at,
        api_key=raw_key,
    )


@router.get("", response_model=APIKeyListResponse)
async def list_api_keys(
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.API_KEYS_READ))],
    uow: Annotated[UnitOfWorkPort, Depends(get_uow)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query()] = None,
) -> APIKeyListResponse:
    """List tenant API keys using cursor pagination under PostgreSQL RLS."""
    async with uow.session(ctx) as session:
        stmt = select(APIKeyModel).order_by(
            APIKeyModel.created_at.desc(), APIKeyModel.id.desc()
        )
        if cursor is not None:
            cursor_ts, cursor_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    APIKeyModel.created_at < cursor_ts,
                    and_(
                        APIKeyModel.created_at == cursor_ts,
                        APIKeyModel.id < cursor_id,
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

    items = [
        APIKeySummary(
            id=row.id,
            tenant_id=row.tenant_id,
            user_id=row.user_id,
            name=row.name,
            key_prefix=row.key_prefix,
            scopes=list(row.scopes),
            allowed_collection_ids=(
                [UUID(cid) for cid in row.allowed_collection_ids]
                if row.allowed_collection_ids is not None
                else None
            ),
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
            created_at=row.created_at,
        )
        for row in page_rows
    ]
    return APIKeyListResponse(
        items=items,
        page=PageMeta(next_cursor=next_cursor, has_more=has_more, limit=limit),
    )


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    key_id: UUID,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.API_KEYS_WRITE))],
    uow: Annotated[UnitOfWorkPort, Depends(get_uow)],
    audit_logger: Annotated[AuditLoggerPort, Depends(get_audit_logger)],
    auth_resolver: Annotated[AuthResolverPort, Depends(get_auth_resolver)],
) -> Response:
    """Revoke a tenant API key immediately and evict its auth cache entry."""
    key_prefix: str | None = None
    async with uow.session(ctx) as session:
        stmt = select(APIKeyModel).where(APIKeyModel.id == key_id)
        model = (await session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise ResourceNotFoundError(
                "API key not found.",
                error_code="RESOURCE_NOT_FOUND",
            )

        key_prefix = model.key_prefix
        if model.revoked_at is None:
            model.revoked_at = datetime.now(UTC)

        await audit_logger.record(
            session,
            ctx,
            AuditEventCreate(
                action="api_key.revoked",
                resource_type="api_key",
                resource_id=str(model.id),
                outcome="success",
                details={"key_prefix": key_prefix},
            ),
        )

    if key_prefix is not None:
        await auth_resolver.invalidate_api_key(key_prefix)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
