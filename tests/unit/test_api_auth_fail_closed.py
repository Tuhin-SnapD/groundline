"""Unit tests for FastAPI fail-closed auth, tenant mismatch, RBAC, and escalation checks."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.main import create_app
from groundline_core import (
    BASELINE_ROLE_PERMISSIONS,
    AuditEventCreate,
    AuthContext,
    AuthorizationError,
    RBACAuthorizer,
    Settings,
    build_principals,
)


@dataclass
class _StubAuthResolver:
    ctx: AuthContext

    async def resolve_api_key(
        self,
        raw_key: str,
        *,
        requested_tenant_id: str | None = None,
        request_id: str | None = None,
    ) -> AuthContext:
        if requested_tenant_id and UUID(requested_tenant_id) != self.ctx.tenant_id:
            raise AuthorizationError(
                "X-Tenant-ID header conflicts with API key tenant scope.",
                error_code="TENANT_MISMATCH",
            )
        return self.ctx

    async def resolve_jwt(
        self,
        token: str,
        *,
        requested_tenant_id: str | None = None,
        request_id: str | None = None,
    ) -> AuthContext:
        return self.ctx

    async def invalidate_api_key(self, key_prefix: str) -> None:
        return None


class _NoopAuditLogger:
    async def record(self, session: Any, ctx: AuthContext, event: AuditEventCreate) -> UUID:
        return uuid4()


class _NoopUoW:
    @asynccontextmanager
    async def session(
        self, ctx: AuthContext, *, include_deleted: bool = False
    ) -> AsyncIterator[Any]:
        yield object()

    @asynccontextmanager
    async def org_session(self, ctx: AuthContext) -> AsyncIterator[Any]:
        yield object()


def _make_test_app(role: str) -> tuple[FastAPI, AuthContext]:
    org_id = uuid4()
    tenant_id = uuid4()
    user_id = uuid4()
    ctx = AuthContext(
        organization_id=org_id,
        tenant_id=tenant_id,
        actor_id=user_id,
        actor_type="user",
        roles=frozenset({role}),
        permissions=BASELINE_ROLE_PERMISSIONS[role],
        principals=build_principals(
            tenant_id=tenant_id,
            actor_id=user_id,
            actor_type="user",
            roles=frozenset({role}),
        ),
    )

    @asynccontextmanager
    async def stub_lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = Settings(api_key_pepper="test-pepper")
        app.state.db_engine = object()
        app.state.redis_client = object()
        app.state.uow = _NoopUoW()
        app.state.audit_logger = _NoopAuditLogger()
        app.state.rbac = RBACAuthorizer()
        app.state.auth_resolver = _StubAuthResolver(ctx=ctx)
        yield

    app = create_app(Settings())
    app.router.lifespan_context = stub_lifespan
    return app, ctx


@pytest.mark.unit
def test_v1_endpoints_fail_closed_without_credentials() -> None:
    """Verify every /api/v1 endpoint rejects missing or conflicting auth headers."""
    app, _ = _make_test_app("tenant_admin")
    with TestClient(app) as client:
        for method, path in (
            ("GET", "/api/v1/tenants/current"),
            ("POST", "/api/v1/tenants"),
            ("GET", "/api/v1/api-keys"),
            ("POST", "/api/v1/api-keys"),
            ("DELETE", f"/api/v1/api-keys/{uuid4()}"),
            ("GET", "/api/v1/audit-events"),
        ):
            resp = client.request(method, path)
            assert resp.status_code == 401
            assert resp.headers["content-type"].startswith("application/problem+json")
            assert resp.json()["error_code"] == "AUTH_MISSING"

        bad_scheme = client.get(
            "/api/v1/tenants/current",
            headers={"Authorization": "Basic dXNlcjpwYXNz"},
        )
        assert bad_scheme.status_code == 401
        assert bad_scheme.json()["error_code"] == "AUTH_INVALID_CREDENTIAL"

        conflict_hdrs = client.get(
            "/api/v1/tenants/current",
            headers={
                "Authorization": "Bearer glk_12345678_aaaaaaaaaaaaaaaaaaaa",
                "X-API-Key": "glk_99999999_bbbbbbbbbbbbbbbbbbbb",
            },
        )
        assert conflict_hdrs.status_code == 401


@pytest.mark.unit
def test_tenant_header_mismatch_and_rbac_denials() -> None:
    """Verify X-Tenant-ID mismatch returns 403 and insufficient roles fail closed."""
    app_dev, _ = _make_test_app("developer")
    with TestClient(app_dev) as client:
        mismatch = client.get(
            "/api/v1/tenants/current",
            headers={
                "X-API-Key": "glk_12345678_aaaaaaaaaaaaaaaaaaaa",
                "X-Tenant-ID": str(uuid4()),
            },
        )
        assert mismatch.status_code == 403
        assert mismatch.json()["error_code"] == "TENANT_MISMATCH"

        denied_audit = client.get(
            "/api/v1/audit-events",
            headers={"X-API-Key": "glk_12345678_aaaaaaaaaaaaaaaaaaaa"},
        )
        assert denied_audit.status_code == 403
        assert denied_audit.json()["error_code"] == "AUTHZ_FORBIDDEN"

        denied_create_tenant = client.post(
            "/api/v1/tenants",
            headers={"X-API-Key": "glk_12345678_aaaaaaaaaaaaaaaaaaaa"},
            json={"name": "New Tenant", "slug": "new-tenant"},
        )
        assert denied_create_tenant.status_code == 403

        # Ensure error response never leaks raw credential header
        assert "glk_12345678" not in denied_create_tenant.text

    # Prevent scope escalation when minting an API key as tenant_admin (lacks tenants:write)
    app_admin, _ = _make_test_app("tenant_admin")
    with TestClient(app_admin) as client:
        escalated = client.post(
            "/api/v1/api-keys",
            headers={"X-API-Key": "glk_12345678_aaaaaaaaaaaaaaaaaaaa"},
            json={"name": "Escalated Key", "scopes": ["tenants:write"]},
        )
        assert escalated.status_code == 403
        assert escalated.json()["error_code"] == "AUTHZ_FORBIDDEN"

        bad_scope = client.post(
            "/api/v1/api-keys",
            headers={"X-API-Key": "glk_12345678_aaaaaaaaaaaaaaaaaaaa"},
            json={"name": "Bad Scope Key", "scopes": ["nonexistent:perm"]},
        )
        assert bad_scope.status_code == 400
        assert bad_scope.json()["error_code"] == "VALIDATION_ERROR"
