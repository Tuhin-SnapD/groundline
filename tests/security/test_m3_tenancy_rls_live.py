"""Live security tests verifying M3 PostgreSQL FORCE RLS, audit immutability, and API auth."""

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from apps.api.main import create_app
from groundline_core import (
    BASELINE_ROLE_PERMISSIONS,
    Settings,
    create_app_engine,
    create_session_factory,
    generate_api_key,
    tenant_transaction,
)


def _live_stack_enabled() -> bool:
    return os.getenv("GROUNDLINE_RUN_LIVE_TESTS", "0") == "1"


def _generate_rsa_pair() -> tuple[bytes, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return priv_pem, pub_pem


@pytest.mark.security
@pytest.mark.skipif(
    not _live_stack_enabled(), reason="Set GROUNDLINE_RUN_LIVE_TESTS=1 for live stack"
)
async def test_m3_core_tables_rls_pool_isolation_and_append_only_audit() -> None:
    """Verify FORCE RLS across M3 tables, pool reuse isolation, and append-only audit_events."""
    settings = Settings()
    migrator_engine = create_app_engine(
        settings.migration_database_url, pool_size=1, max_overflow=0
    )
    app_engine = create_app_engine(settings.database_url, pool_size=1, max_overflow=0)
    app_sessions = create_session_factory(app_engine)

    org_id = uuid4()
    tenant_a = uuid4()
    tenant_b = uuid4()
    user_a = uuid4()
    user_b = uuid4()
    role_a = uuid4()
    role_b = uuid4()
    audit_a = uuid4()
    audit_b = uuid4()

    try:
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO organizations (id, name, slug, status) "
                    "VALUES (:id, :name, :slug, 'active')"
                ),
                {"id": str(org_id), "name": "Test Org", "slug": f"org-{org_id.hex[:8]}"},
            )
            for tid, label in ((tenant_a, "ta"), (tenant_b, "tb")):
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, organization_id, name, slug, status) "
                        "VALUES (:id, :org_id, :name, :slug, 'active')"
                    ),
                    {
                        "id": str(tid),
                        "org_id": str(org_id),
                        "name": f"Tenant {label}",
                        "slug": f"slug-{tid.hex[:8]}",
                    },
                )

        # 1. Unset tenant context must return 0 rows and reject INSERT as groundline_app
        async with app_sessions() as session:
            assert (await session.execute(text("SELECT id FROM users"))).all() == []
            assert (await session.execute(text("SELECT id FROM api_keys"))).all() == []
            assert (await session.execute(text("SELECT id FROM audit_events"))).all() == []

            with pytest.raises(DBAPIError):
                await session.execute(
                    text(
                        "INSERT INTO users (id, tenant_id, external_subject, email) "
                        "VALUES (:id, :tid, 'sub-fail', 'fail@test.local')"
                    ),
                    {"id": str(uuid4()), "tid": str(tenant_a)},
                )
            await session.rollback()

        # 2. Seed Tenant A and Tenant B rows using app role under transaction-scoped SET LOCAL
        async with tenant_transaction(app_sessions, tenant_a, organization_id=org_id) as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, tenant_id, external_subject, email) "
                    "VALUES (:id, :tid, 'alice', 'alice@a.test')"
                ),
                {"id": str(user_a), "tid": str(tenant_a)},
            )
            await session.execute(
                text(
                    "INSERT INTO roles (id, tenant_id, name, permissions) "
                    "VALUES (:id, :tid, 'tenant_admin', '[\"tenants:read\"]'::jsonb)"
                ),
                {"id": str(role_a), "tid": str(tenant_a)},
            )
            await session.execute(
                text(
                    "INSERT INTO audit_events "
                    "(id, tenant_id, actor_id, actor_type, action, resource_type, "
                    "resource_id, outcome) "
                    "VALUES (:id, :tid, :actor_id, 'user', 'test.a', 'user', "
                    ":resource_id, 'success')"
                ),
                {
                    "id": str(audit_a),
                    "tid": str(tenant_a),
                    "actor_id": str(user_a),
                    "resource_id": str(user_a),
                },
            )

        async with tenant_transaction(app_sessions, tenant_b, organization_id=org_id) as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, tenant_id, external_subject, email) "
                    "VALUES (:id, :tid, 'bob', 'bob@b.test')"
                ),
                {"id": str(user_b), "tid": str(tenant_b)},
            )
            await session.execute(
                text(
                    "INSERT INTO roles (id, tenant_id, name, permissions) "
                    "VALUES (:id, :tid, 'reader', '[\"tenants:read\"]'::jsonb)"
                ),
                {"id": str(role_b), "tid": str(tenant_b)},
            )
            await session.execute(
                text(
                    "INSERT INTO audit_events "
                    "(id, tenant_id, actor_id, actor_type, action, resource_type, "
                    "resource_id, outcome) "
                    "VALUES (:id, :tid, :actor_id, 'user', 'test.b', 'user', "
                    ":resource_id, 'success')"
                ),
                {
                    "id": str(audit_b),
                    "tid": str(tenant_b),
                    "actor_id": str(user_b),
                    "resource_id": str(user_b),
                },
            )

        # 3. Single pooled connection (pool_size=1): Tenant A sees only Tenant A
        async with tenant_transaction(app_sessions, tenant_a) as session:
            user_ids = {r.id for r in (await session.execute(text("SELECT id FROM users"))).all()}
            audit_ids = {
                r.id for r in (await session.execute(text("SELECT id FROM audit_events"))).all()
            }
            assert user_ids == {user_a}
            assert audit_ids == {audit_a}

        # 4. audit_events MUST reject UPDATE and DELETE by groundline_app
        with pytest.raises(DBAPIError):
            async with tenant_transaction(app_sessions, tenant_a) as session:
                await session.execute(
                    text("UPDATE audit_events SET outcome = 'tampered' WHERE id = :id"),
                    {"id": str(audit_a)},
                )

        with pytest.raises(DBAPIError):
            async with tenant_transaction(app_sessions, tenant_a) as session:
                await session.execute(
                    text("DELETE FROM audit_events WHERE id = :id"),
                    {"id": str(audit_a)},
                )

        # 5. Same pooled connection after commit has zero context bleed
        async with app_sessions() as session:
            assert (await session.execute(text("SELECT id FROM users"))).all() == []
            assert (await session.execute(text("SELECT id FROM audit_events"))).all() == []
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM tenants WHERE organization_id = :org_id"),
                {"org_id": str(org_id)},
            )
            await conn.execute(
                text("DELETE FROM organizations WHERE id = :org_id"),
                {"org_id": str(org_id)},
            )
        await app_engine.dispose()
        await migrator_engine.dispose()


@pytest.mark.security
@pytest.mark.skipif(
    not _live_stack_enabled(), reason="Set GROUNDLINE_RUN_LIVE_TESTS=1 for live stack"
)
async def test_m3_end_to_end_auth_api_key_revocation_and_jwt_flow() -> None:
    """Verify live FastAPI + Postgres + Redis JWT auth, tenant creation, API key cache & revoke."""
    base_settings = Settings()
    priv_pem, pub_pem = _generate_rsa_pair()
    pepper = "live-test-pepper"
    settings = Settings(
        database_url=base_settings.database_url,
        migration_database_url=base_settings.migration_database_url,
        redis_url=base_settings.redis_url,
        qdrant_url=base_settings.qdrant_url,
        s3_endpoint_url=base_settings.s3_endpoint_url,
        s3_access_key_id=base_settings.s3_access_key_id,
        s3_secret_access_key=base_settings.s3_secret_access_key,
        jwt_issuer="https://oidc.groundline.test",
        jwt_audience="groundline-api",
        jwt_public_key_pem=pub_pem,
        jwt_algorithms=["RS256"],
        api_key_pepper=pepper,
        auth_cache_ttl_seconds=60,
    )

    migrator_engine = create_app_engine(
        settings.migration_database_url, pool_size=1, max_overflow=0
    )

    org_id = uuid4()
    tenant_id = uuid4()
    other_tenant_id = uuid4()
    admin_user_id = uuid4()
    role_id = uuid4()
    other_key_id = uuid4()
    subject = f"oidc-admin-{uuid4().hex[:8]}"

    try:
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO organizations (id, name, slug, status) "
                    "VALUES (:id, 'Live Sec Org', :slug, 'active')"
                ),
                {"id": str(org_id), "slug": f"live-org-{org_id.hex[:8]}"},
            )
            for tid, slug_prefix in ((tenant_id, "t1"), (other_tenant_id, "t2")):
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, organization_id, name, slug, status) "
                        "VALUES (:id, :org_id, :name, :slug, 'active')"
                    ),
                    {
                        "id": str(tid),
                        "org_id": str(org_id),
                        "name": f"Tenant {slug_prefix}",
                        "slug": f"{slug_prefix}-{tid.hex[:8]}",
                    },
                )

            await conn.execute(
                text(
                    "INSERT INTO users (id, tenant_id, external_subject, email, status) "
                    "VALUES (:id, :tid, :sub, 'admin@sec.test', 'active')"
                ),
                {"id": str(admin_user_id), "tid": str(tenant_id), "sub": subject},
            )
            await conn.execute(
                text(
                    "INSERT INTO roles (id, tenant_id, name, permissions, is_system) "
                    "VALUES (:id, :tid, 'org_admin', CAST(:perms AS jsonb), true)"
                ),
                {
                    "id": str(role_id),
                    "tid": str(tenant_id),
                    "perms": '["'
                    + '","'.join(sorted(BASELINE_ROLE_PERMISSIONS["org_admin"]))
                    + '"]',
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO user_roles (id, tenant_id, user_id, role_id) "
                    "VALUES (:id, :tid, :uid, :rid)"
                ),
                {
                    "id": str(uuid4()),
                    "tid": str(tenant_id),
                    "uid": str(admin_user_id),
                    "rid": str(role_id),
                },
            )
            # Insert an API key in other_tenant_id to verify cross-tenant 404 (no existence leak)
            _, other_prefix, other_hash = generate_api_key(pepper=pepper)
            await conn.execute(
                text(
                    "INSERT INTO api_keys (id, tenant_id, name, key_prefix, key_hash, scopes) "
                    "VALUES (:id, :tid, 'Other Tenant Key', :prefix, :hash, "
                    "'[\"tenants:read\"]'::jsonb)"
                ),
                {
                    "id": str(other_key_id),
                    "tid": str(other_tenant_id),
                    "prefix": other_prefix,
                    "hash": other_hash,
                },
            )

        app = create_app(settings)
        now = datetime.now(UTC)
        jwt_token = jwt.encode(
            {
                "sub": subject,
                "tenant_id": str(tenant_id),
                "iss": "https://oidc.groundline.test",
                "aud": "groundline-api",
                "exp": now + timedelta(minutes=10),
            },
            priv_pem,
            algorithm="RS256",
        )

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://groundline.test"
            ) as client:
                # 1. Authenticate via RS256 JWT and verify /tenants/current
                curr_resp = await client.get(
                    "/api/v1/tenants/current",
                    headers={"Authorization": f"Bearer {jwt_token}"},
                )
                assert curr_resp.status_code == 200
                assert curr_resp.json()["id"] == str(tenant_id)

                # 2. org_admin creates a third tenant (seeds system roles + writes audit)
                created_tenant = await client.post(
                    "/api/v1/tenants",
                    headers={"Authorization": f"Bearer {jwt_token}"},
                    json={"name": "Engineering Sandbox", "slug": f"eng-{uuid4().hex[:6]}"},
                )
                assert created_tenant.status_code == 201

                # 3. Issue a scoped API key via JWT
                key_resp = await client.post(
                    "/api/v1/api-keys",
                    headers={"Authorization": f"Bearer {jwt_token}"},
                    json={
                        "name": "CI Runner Key",
                        "scopes": ["tenants:read", "api_keys:read", "audit:read"],
                    },
                )
                assert key_resp.status_code == 201
                key_payload = key_resp.json()
                raw_api_key = key_payload["api_key"]
                key_id = key_payload["id"]
                assert raw_api_key.startswith("glk_")

                # 4. Call /tenants/current with API key (populates Redis auth cache)
                api_key_ok = await client.get(
                    "/api/v1/tenants/current",
                    headers={"X-API-Key": raw_api_key},
                )
                assert api_key_ok.status_code == 200

                # 5. X-Tenant-ID mismatch fails closed with 403 TENANT_MISMATCH
                mismatch = await client.get(
                    "/api/v1/tenants/current",
                    headers={
                        "X-API-Key": raw_api_key,
                        "X-Tenant-ID": str(other_tenant_id),
                    },
                )
                assert mismatch.status_code == 403
                assert mismatch.json()["error_code"] == "TENANT_MISMATCH"

                # 6. Cross-tenant API key revoke returns 404 (no existence leak)
                cross_delete = await client.delete(
                    f"/api/v1/api-keys/{other_key_id}",
                    headers={"Authorization": f"Bearer {jwt_token}"},
                )
                assert cross_delete.status_code == 404
                assert cross_delete.json()["error_code"] == "RESOURCE_NOT_FOUND"

                # 7. Revoke the minted key -> cache evicted -> immediate 401 on reuse
                rev_resp = await client.delete(
                    f"/api/v1/api-keys/{key_id}",
                    headers={"Authorization": f"Bearer {jwt_token}"},
                )
                assert rev_resp.status_code == 204

                after_revoke = await client.get(
                    "/api/v1/tenants/current",
                    headers={"X-API-Key": raw_api_key},
                )
                assert after_revoke.status_code == 401

                # 8. Query audit trail via JWT -> verify audit events & zero secret leakage
                audit_resp = await client.get(
                    "/api/v1/audit-events",
                    headers={"Authorization": f"Bearer {jwt_token}"},
                )
                assert audit_resp.status_code == 200
                actions = {item["action"] for item in audit_resp.json()["items"]}
                assert {"tenant.created", "api_key.created", "api_key.revoked"} <= actions
                assert raw_api_key not in audit_resp.text
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM tenants WHERE organization_id = :org_id"),
                {"org_id": str(org_id)},
            )
            await conn.execute(
                text("DELETE FROM organizations WHERE id = :org_id"),
                {"org_id": str(org_id)},
            )
        await migrator_engine.dispose()
