"""Tenant workspace lifecycle endpoints (`/api/v1/tenants`)."""

from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from apps.api.dependencies import get_audit_logger, get_uow, require_permission
from groundline_core import (
    BASELINE_ROLE_PERMISSIONS,
    AuditEventCreate,
    AuditLoggerPort,
    AuthContext,
    ConflictError,
    Permission,
    PostgresUnitOfWork,
    ResourceNotFoundError,
    RoleModel,
    TenantModel,
    UnitOfWorkPort,
)

router = APIRouter(prefix="/tenants", tags=["tenants"])


class TenantCreateRequest(BaseModel):
    """Request payload for creating a tenant workspace (`POST /api/v1/tenants`)."""

    name: str = Field(min_length=2, max_length=200)
    slug: str = Field(min_length=2, max_length=120, pattern=r"^[a-z0-9][a-z0-9-]*$")
    isolation_tier: str = Field(default="shared_rls", pattern=r"^(shared_rls|dedicated_db)$")


class TenantResponse(BaseModel):
    """Public tenant workspace representation."""

    id: UUID
    organization_id: UUID
    name: str
    slug: str
    isolation_tier: str
    status: str
    created_at: datetime


@router.post("", response_model=TenantResponse, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    payload: TenantCreateRequest,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.TENANTS_WRITE))],
    uow: Annotated[UnitOfWorkPort, Depends(get_uow)],
    audit_logger: Annotated[AuditLoggerPort, Depends(get_audit_logger)],
) -> TenantResponse:
    """Create a new isolated tenant within the caller's organization and seed system roles."""
    new_tenant_id = uuid4()
    try:
        async with uow.org_session(ctx) as session:
            tenant = TenantModel(
                id=new_tenant_id,
                organization_id=ctx.organization_id,
                name=payload.name.strip(),
                slug=payload.slug.strip().lower(),
                isolation_tier=payload.isolation_tier,
                status="active",
            )
            session.add(tenant)
            await session.flush()
            response = TenantResponse(
                id=tenant.id,
                organization_id=tenant.organization_id,
                name=tenant.name,
                slug=tenant.slug,
                isolation_tier=tenant.isolation_tier,
                status=tenant.status,
                created_at=tenant.created_at,
            )
    except IntegrityError as exc:
        raise ConflictError(
            f"Tenant slug '{payload.slug}' is already in use.",
            error_code="DUPLICATE_TENANT",
        ) from exc

    # Seed system roles + audit event in the new tenant's RLS-bound transaction.
    if isinstance(uow, PostgresUnitOfWork):
        async with uow.tenant_scope(new_tenant_id, ctx.organization_id) as tenant_session:
            for role_name, perms in BASELINE_ROLE_PERMISSIONS.items():
                tenant_session.add(
                    RoleModel(
                        id=uuid4(),
                        tenant_id=new_tenant_id,
                        name=role_name,
                        permissions=sorted(perms),
                        is_system=True,
                    )
                )
            await tenant_session.flush()

    async with uow.session(ctx) as caller_session:
        await audit_logger.record(
            caller_session,
            ctx,
            AuditEventCreate(
                action="tenant.created",
                resource_type="tenant",
                resource_id=str(new_tenant_id),
                outcome="success",
                details={"slug": response.slug, "isolation_tier": response.isolation_tier},
            ),
        )

    return response


@router.get("/current", response_model=TenantResponse)
async def get_current_tenant(
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.TENANTS_READ))],
    uow: Annotated[UnitOfWorkPort, Depends(get_uow)],
) -> TenantResponse:
    """Return metadata for the authenticated caller's current tenant under PostgreSQL RLS."""
    async with uow.session(ctx) as session:
        stmt = select(TenantModel).where(TenantModel.id == ctx.tenant_id)
        tenant = (await session.execute(stmt)).scalar_one_or_none()

    if tenant is None:
        raise ResourceNotFoundError(
            "Tenant workspace not found.",
            error_code="RESOURCE_NOT_FOUND",
        )

    return TenantResponse(
        id=tenant.id,
        organization_id=tenant.organization_id,
        name=tenant.name,
        slug=tenant.slug,
        isolation_tier=tenant.isolation_tier,
        status=tenant.status,
        created_at=tenant.created_at,
    )
