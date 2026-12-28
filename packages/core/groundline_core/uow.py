"""Tenant-scoped Unit of Work enforcing PostgreSQL SET LOCAL RLS isolation."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from groundline_core.db import organization_transaction, tenant_transaction
from groundline_core.errors import AuthorizationError
from groundline_core.rbac import AuthContext


class UnitOfWorkPort(Protocol):
    """Port providing RLS-bound database transactions for an authenticated context."""

    @asynccontextmanager
    def session(
        self,
        ctx: AuthContext,
        *,
        include_deleted: bool = False,
    ) -> AsyncIterator[AsyncSession]:
        """Yield a transaction-scoped AsyncSession bound to `ctx.tenant_id`."""
        ...

    @asynccontextmanager
    def org_session(self, ctx: AuthContext) -> AsyncIterator[AsyncSession]:
        """Yield a transaction-scoped AsyncSession bound to `ctx.organization_id`."""
        ...


class PostgresUnitOfWork:
    """PostgreSQL UnitOfWork binding transaction-scoped `SET LOCAL` tenant/org GUCs."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @asynccontextmanager
    async def session(
        self,
        ctx: AuthContext,
        *,
        include_deleted: bool = False,
    ) -> AsyncIterator[AsyncSession]:
        """Open a tenant-isolated transaction after validating `AuthContext`."""
        if not ctx.is_valid():
            raise AuthorizationError(
                "Cannot open tenant database session without valid AuthContext.",
                error_code="AUTHZ_FORBIDDEN",
            )
        async with tenant_transaction(
            self._session_factory,
            ctx.tenant_id,
            organization_id=ctx.organization_id,
            include_deleted=include_deleted,
        ) as session:
            yield session

    @asynccontextmanager
    async def org_session(self, ctx: AuthContext) -> AsyncIterator[AsyncSession]:
        """Open an organization-scoped transaction after validating `AuthContext`."""
        if not ctx.is_valid():
            raise AuthorizationError(
                "Cannot open organization session without valid AuthContext.",
                error_code="AUTHZ_FORBIDDEN",
            )
        async with organization_transaction(self._session_factory, ctx.organization_id) as session:
            yield session

    @asynccontextmanager
    async def tenant_scope(
        self, tenant_id: UUID, organization_id: UUID
    ) -> AsyncIterator[AsyncSession]:
        """Open a tenant-scoped transaction for internal bootstrap/system seeding."""
        async with tenant_transaction(
            self._session_factory,
            tenant_id,
            organization_id=organization_id,
        ) as session:
            yield session
