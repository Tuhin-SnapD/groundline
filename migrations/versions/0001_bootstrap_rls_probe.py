"""Bootstrap RLS probe table verifying groundline_app isolation

Revision ID: 0001_bootstrap_rls_probe
Revises:
Create Date: 2026-12-25 16:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_bootstrap_rls_probe"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create minimal bootstrap RLS probe table and enforce FORCE ROW LEVEL SECURITY."""
    op.create_table(
        "bootstrap_rls_probe",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_bootstrap_rls_probe_tenant_id",
        "bootstrap_rls_probe",
        ["tenant_id"],
    )
    op.execute("ALTER TABLE bootstrap_rls_probe ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE bootstrap_rls_probe FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY bootstrap_rls_probe_tenant_permissive ON bootstrap_rls_probe
            AS PERMISSIVE
            FOR ALL
            TO groundline_app
            USING (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            )
            WITH CHECK (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            );
        """
    )


def downgrade() -> None:
    """Drop bootstrap RLS probe table and policy."""
    op.execute(
        "DROP POLICY IF EXISTS bootstrap_rls_probe_tenant_permissive ON bootstrap_rls_probe;"
    )
    op.drop_index("ix_bootstrap_rls_probe_tenant_id", table_name="bootstrap_rls_probe")
    op.drop_table("bootstrap_rls_probe")
