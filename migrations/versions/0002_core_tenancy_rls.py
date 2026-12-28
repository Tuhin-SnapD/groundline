"""Create core tenancy, identity, RBAC, API key, and audit tables with FORCE RLS

Revision ID: 0002_core_tenancy_rls
Revises: 0001_bootstrap_rls_probe
Create Date: 2026-12-28 21:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_core_tenancy_rls"
down_revision: str | Sequence[str] | None = "0001_bootstrap_rls_probe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enable_tenant_rls(table_name: str) -> None:
    op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;")
    op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY;")
    op.execute(
        f"""
        CREATE POLICY {table_name}_tenant_permissive ON {table_name}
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
    op.execute(
        f"""
        CREATE POLICY {table_name}_migrator_admin ON {table_name}
            AS PERMISSIVE
            FOR ALL
            TO groundline_migrator
            USING (true)
            WITH CHECK (true);
        """
    )


def upgrade() -> None:
    """Create core tenancy, RBAC, API key, and audit schema with RLS and lookup functions."""
    op.create_table(
        "organizations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(120), nullable=False, unique=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "tenants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(120), nullable=False, unique=True),
        sa.Column("isolation_tier", sa.String(32), nullable=False, server_default="shared_rls"),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_tenants_organization_id", "tenants", ["organization_id"])

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("external_subject", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("tenant_id", "external_subject", name="uq_users_tenant_subject"),
    )
    op.create_index("ix_users_tenant_status", "users", ["tenant_id", "status"])

    op.create_table(
        "roles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column(
            "permissions",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("tenant_id", "name", name="uq_roles_tenant_name"),
    )
    op.create_index("ix_roles_tenant_id", "roles", ["tenant_id"])

    op.create_table(
        "user_roles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("collection_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_user_roles_tenant_user", "user_roles", ["tenant_id", "user_id"])
    op.create_index("ix_user_roles_tenant_role", "user_roles", ["tenant_id", "role_id"])

    op.create_table(
        "api_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("key_prefix", sa.String(16), nullable=False, unique=True),
        sa.Column("key_hash", sa.Text(), nullable=False),
        sa.Column(
            "scopes",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("allowed_collection_ids", postgresql.JSONB(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_api_keys_tenant_created", "api_keys", ["tenant_id", "created_at"])
    op.create_index("ix_api_keys_tenant_prefix", "api_keys", ["tenant_id", "key_prefix"])

    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_type", sa.String(32), nullable=False),
        sa.Column("action", sa.String(120), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.String(120), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("trace_id", sa.String(64), nullable=True),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_audit_events_tenant_created",
        "audit_events",
        ["tenant_id", "created_at", "id"],
    )
    op.create_index("ix_audit_events_tenant_action", "audit_events", ["tenant_id", "action"])

    # Runtime role grants and append-only audit_events enforcement
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON "
        "organizations, tenants, users, roles, user_roles, api_keys TO groundline_app;"
    )
    op.execute("REVOKE ALL ON audit_events FROM groundline_app;")
    op.execute("GRANT SELECT, INSERT ON audit_events TO groundline_app;")

    # RLS on organizations (scoped via app.current_organization_id)
    op.execute("ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE organizations FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY organizations_scope_permissive ON organizations
            AS PERMISSIVE
            FOR ALL
            TO groundline_app
            USING (
                id = NULLIF(current_setting('app.current_organization_id', true), '')::uuid
            )
            WITH CHECK (
                id = NULLIF(current_setting('app.current_organization_id', true), '')::uuid
            );
        """
    )
    op.execute(
        """
        CREATE POLICY organizations_migrator_admin ON organizations
            AS PERMISSIVE
            FOR ALL
            TO groundline_migrator
            USING (true)
            WITH CHECK (true);
        """
    )

    # RLS on tenants (read by current_tenant_id or current_organization_id; write only within org)
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenants_scope_permissive ON tenants
            AS PERMISSIVE
            FOR ALL
            TO groundline_app
            USING (
                id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
                OR organization_id = NULLIF(
                    current_setting('app.current_organization_id', true), ''
                )::uuid
            )
            WITH CHECK (
                organization_id = NULLIF(
                    current_setting('app.current_organization_id', true), ''
                )::uuid
            );
        """
    )
    op.execute(
        """
        CREATE POLICY tenants_migrator_admin ON tenants
            AS PERMISSIVE
            FOR ALL
            TO groundline_migrator
            USING (true)
            WITH CHECK (true);
        """
    )

    for tenant_table in ("users", "roles", "user_roles", "api_keys", "audit_events"):
        _enable_tenant_rls(tenant_table)

    # Narrow SECURITY DEFINER pre-auth lookup functions (invokable only by groundline_app)
    op.execute(
        """
        CREATE FUNCTION resolve_api_key_auth(p_key_prefix text)
        RETURNS TABLE (
            key_id uuid,
            tenant_id uuid,
            organization_id uuid,
            user_id uuid,
            key_hash text,
            scopes jsonb,
            allowed_collection_ids jsonb,
            expires_at timestamptz,
            revoked_at timestamptz,
            tenant_status text,
            org_status text,
            user_status text,
            role_names jsonb
        )
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT
                k.id AS key_id,
                k.tenant_id,
                t.organization_id,
                k.user_id,
                k.key_hash,
                k.scopes,
                k.allowed_collection_ids,
                k.expires_at,
                k.revoked_at,
                t.status AS tenant_status,
                o.status AS org_status,
                u.status AS user_status,
                COALESCE(
                    (
                        SELECT jsonb_agg(r.name ORDER BY r.name)
                        FROM user_roles ur
                        JOIN roles r
                            ON r.id = ur.role_id AND r.tenant_id = ur.tenant_id
                        WHERE k.user_id IS NOT NULL
                          AND ur.user_id = k.user_id
                          AND ur.tenant_id = k.tenant_id
                          AND ur.collection_id IS NULL
                    ),
                    '[]'::jsonb
                ) AS role_names
            FROM api_keys k
            JOIN tenants t ON t.id = k.tenant_id
            JOIN organizations o ON o.id = t.organization_id
            LEFT JOIN users u ON u.id = k.user_id AND u.tenant_id = k.tenant_id
            WHERE k.key_prefix = p_key_prefix
            LIMIT 1;
        $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION resolve_api_key_auth(text) FROM PUBLIC;")
    op.execute("GRANT EXECUTE ON FUNCTION resolve_api_key_auth(text) TO groundline_app;")

    op.execute(
        """
        CREATE FUNCTION resolve_jwt_subject_auth(p_external_subject text, p_tenant_id uuid)
        RETURNS TABLE (
            user_id uuid,
            tenant_id uuid,
            organization_id uuid,
            user_status text,
            tenant_status text,
            org_status text
        )
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT
                u.id AS user_id,
                u.tenant_id,
                t.organization_id,
                u.status AS user_status,
                t.status AS tenant_status,
                o.status AS org_status
            FROM users u
            JOIN tenants t ON t.id = u.tenant_id
            JOIN organizations o ON o.id = t.organization_id
            WHERE u.external_subject = p_external_subject
              AND u.tenant_id = p_tenant_id
            LIMIT 1;
        $$;
        """
    )
    op.execute("REVOKE ALL ON FUNCTION resolve_jwt_subject_auth(text, uuid) FROM PUBLIC;")
    op.execute(
        "GRANT EXECUTE ON FUNCTION resolve_jwt_subject_auth(text, uuid) TO groundline_app;"
    )


def downgrade() -> None:
    """Drop core tenancy lookup functions, RLS policies, and tables."""
    op.execute("DROP FUNCTION IF EXISTS resolve_jwt_subject_auth(text, uuid);")
    op.execute("DROP FUNCTION IF EXISTS resolve_api_key_auth(text);")

    for tenant_table in ("audit_events", "api_keys", "user_roles", "roles", "users"):
        op.execute(f"DROP POLICY IF EXISTS {tenant_table}_migrator_admin ON {tenant_table};")
        op.execute(f"DROP POLICY IF EXISTS {tenant_table}_tenant_permissive ON {tenant_table};")

    op.execute("DROP POLICY IF EXISTS tenants_migrator_admin ON tenants;")
    op.execute("DROP POLICY IF EXISTS tenants_scope_permissive ON tenants;")
    op.execute("DROP POLICY IF EXISTS organizations_migrator_admin ON organizations;")
    op.execute("DROP POLICY IF EXISTS organizations_scope_permissive ON organizations;")

    op.drop_index("ix_audit_events_tenant_action", table_name="audit_events")
    op.drop_index("ix_audit_events_tenant_created", table_name="audit_events")
    op.drop_table("audit_events")

    op.drop_index("ix_api_keys_tenant_prefix", table_name="api_keys")
    op.drop_index("ix_api_keys_tenant_created", table_name="api_keys")
    op.drop_table("api_keys")

    op.drop_index("ix_user_roles_tenant_role", table_name="user_roles")
    op.drop_index("ix_user_roles_tenant_user", table_name="user_roles")
    op.drop_table("user_roles")

    op.drop_index("ix_roles_tenant_id", table_name="roles")
    op.drop_table("roles")

    op.drop_index("ix_users_tenant_status", table_name="users")
    op.drop_table("users")

    op.drop_index("ix_tenants_organization_id", table_name="tenants")
    op.drop_table("tenants")
    op.drop_table("organizations")
