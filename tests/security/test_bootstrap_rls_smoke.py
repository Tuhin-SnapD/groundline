"""Live security smoke tests verifying groundline_app role restrictions and RLS isolation."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from groundline_core import Settings, create_app_engine, create_session_factory, tenant_transaction


def _live_stack_enabled() -> bool:
    return os.getenv("GROUNDLINE_RUN_LIVE_TESTS", "0") == "1"


@pytest.mark.security
@pytest.mark.skipif(
    not _live_stack_enabled(), reason="Set GROUNDLINE_RUN_LIVE_TESTS=1 for live stack"
)
async def test_groundline_app_role_and_rls_fail_closed() -> None:
    """Verify groundline_app lacks SUPERUSER/BYPASSRLS and enforces SET LOCAL RLS isolation."""
    settings = Settings()
    engine = create_app_engine(settings.database_url, pool_size=1, max_overflow=0)
    session_factory = create_session_factory(engine)

    tenant_a = uuid4()
    tenant_b = uuid4()
    row_a = uuid4()
    row_b = uuid4()

    try:
        async with session_factory() as session:
            role_row = (
                await session.execute(
                    text(
                        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
                    )
                )
            ).one()
            assert role_row.rolsuper is False
            assert role_row.rolbypassrls is False

            # Unset tenant context must return 0 rows and reject writes (fail closed)
            unset_rows = (
                await session.execute(text("SELECT id FROM bootstrap_rls_probe"))
            ).all()
            assert unset_rows == []

            with pytest.raises(DBAPIError):
                await session.execute(
                    text(
                        "INSERT INTO bootstrap_rls_probe (id, tenant_id, label) "
                        "VALUES (:id, :tenant_id, 'should_fail')"
                    ),
                    {"id": str(uuid4()), "tenant_id": str(tenant_a)},
                )
            await session.rollback()

        # Insert Tenant A and Tenant B rows in separate transactions
        async with tenant_transaction(session_factory, tenant_a) as session:
            await session.execute(
                text(
                    "INSERT INTO bootstrap_rls_probe (id, tenant_id, label) "
                    "VALUES (:id, :tenant_id, 'tenant_a')"
                ),
                {"id": str(row_a), "tenant_id": str(tenant_a)},
            )

        async with tenant_transaction(session_factory, tenant_b) as session:
            await session.execute(
                text(
                    "INSERT INTO bootstrap_rls_probe (id, tenant_id, label) "
                    "VALUES (:id, :tenant_id, 'tenant_b')"
                ),
                {"id": str(row_b), "tenant_id": str(tenant_b)},
            )

        # Verify Tenant A cannot see Tenant B, and single pooled connection does not bleed context
        async with tenant_transaction(session_factory, tenant_a) as session:
            visible_ids = {
                r.id
                for r in (
                    await session.execute(text("SELECT id FROM bootstrap_rls_probe"))
                ).all()
            }
            assert row_a in visible_ids
            assert row_b not in visible_ids

        # Same pooled connection (pool_size=1) after commit must have zero tenant context bleed
        async with session_factory() as session:
            after_rows = (
                await session.execute(text("SELECT id FROM bootstrap_rls_probe"))
            ).all()
            assert after_rows == []
    finally:
        await engine.dispose()
