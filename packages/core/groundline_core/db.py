"""PostgreSQL async engine, session management, and transaction-scoped RLS helpers."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def create_app_engine(
    database_url: str,
    *,
    pool_size: int = 10,
    max_overflow: int = 10,
) -> AsyncEngine:
    """Create an async SQLAlchemy engine configured for safe pool rollback hygiene."""
    return create_async_engine(
        database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
        pool_reset_on_return="rollback",
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an async session factory bound to the provided engine."""
    return async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def tenant_transaction(
    session_factory: async_sessionmaker[AsyncSession],
    tenant_id: UUID,
) -> AsyncIterator[AsyncSession]:
    """Open an explicit transaction with transaction-scoped `SET LOCAL` tenant context.

    PostgreSQL resets `app.current_tenant_id` automatically on COMMIT or ROLLBACK,
    preventing tenant context bleed across pooled connections.
    """
    async with session_factory() as session:
        async with session.begin():
            await session.execute(
                text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
                {"tenant_id": str(tenant_id)},
            )
            yield session
