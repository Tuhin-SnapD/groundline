"""FastAPI fail-closed authentication, RBAC permission checks, and state dependencies."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Header, Request

from groundline_core import (
    AuditLoggerPort,
    AuthContext,
    AuthenticationError,
    AuthResolverPort,
    Permission,
    RBACAuthorizer,
    Settings,
    UnitOfWorkPort,
)
from groundline_ingestion import IngestionService
from groundline_retrieval import CollectionService, RetrievalService


def get_settings_dep(request: Request) -> Settings:
    """Return runtime settings from FastAPI app state."""
    return request.app.state.settings  # type: ignore[no-any-return]


def get_uow(request: Request) -> UnitOfWorkPort:
    """Return RLS-enforcing UnitOfWork from FastAPI app state."""
    return request.app.state.uow  # type: ignore[no-any-return]


def get_audit_logger(request: Request) -> AuditLoggerPort:
    """Return AuditLogger from FastAPI app state."""
    return request.app.state.audit_logger  # type: ignore[no-any-return]


def get_auth_resolver(request: Request) -> AuthResolverPort:
    """Return AuthResolver from FastAPI app state."""
    return request.app.state.auth_resolver  # type: ignore[no-any-return]


def get_rbac(request: Request) -> RBACAuthorizer:
    """Return RBACAuthorizer from FastAPI app state."""
    return request.app.state.rbac  # type: ignore[no-any-return]


def get_collection_service(request: Request) -> CollectionService:
    """Return CollectionService from FastAPI app state."""
    return request.app.state.collection_service  # type: ignore[no-any-return]


def get_ingestion_service(request: Request) -> IngestionService:
    """Return IngestionService from FastAPI app state."""
    return request.app.state.ingestion_service  # type: ignore[no-any-return]


def get_retrieval_service(request: Request) -> RetrievalService:
    """Return RetrievalService from FastAPI app state."""
    return request.app.state.retrieval_service  # type: ignore[no-any-return]


async def get_auth_context(
    request: Request,
    auth_resolver: Annotated[AuthResolverPort, Depends(get_auth_resolver)],
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-ID")] = None,
) -> AuthContext:
    """Resolve and validate incoming credentials fail-closed into an immutable AuthContext."""
    request_id = getattr(request.state, "request_id", None)
    bearer_token: str | None = None

    if authorization is not None:
        parts = authorization.strip().split(" ", maxsplit=1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise AuthenticationError(
                "Malformed Authorization header; expected Bearer credential.",
                error_code="AUTH_INVALID_CREDENTIAL",
            )
        bearer_token = parts[1].strip()

    if bearer_token is None and x_api_key is None:
        raise AuthenticationError(
            "Authentication credentials are required.",
            error_code="AUTH_MISSING",
        )

    if bearer_token is not None and x_api_key is not None and bearer_token != x_api_key.strip():
        raise AuthenticationError(
            "Conflicting credentials supplied in Authorization and X-API-Key headers.",
            error_code="AUTH_INVALID_CREDENTIAL",
        )

    api_key_candidate = x_api_key.strip() if x_api_key is not None else None
    if api_key_candidate is None and bearer_token is not None and bearer_token.startswith("glk_"):
        api_key_candidate = bearer_token

    if api_key_candidate is not None:
        ctx = await auth_resolver.resolve_api_key(
            api_key_candidate,
            requested_tenant_id=x_tenant_id,
            request_id=request_id,
        )
    else:
        assert bearer_token is not None
        ctx = await auth_resolver.resolve_jwt(
            bearer_token,
            requested_tenant_id=x_tenant_id,
            request_id=request_id,
        )

    request.state.tenant_id = str(ctx.tenant_id)
    request.state.actor_id = str(ctx.actor_id)
    return ctx


def require_permission(
    permission: Permission | str,
) -> Callable[[AuthContext, RBACAuthorizer], Awaitable[AuthContext]]:
    """FastAPI dependency factory enforcing RBAC permission before handler execution."""

    async def _dependency(
        ctx: Annotated[AuthContext, Depends(get_auth_context)],
        rbac: Annotated[RBACAuthorizer, Depends(get_rbac)],
    ) -> AuthContext:
        rbac.authorize(ctx, permission)
        return ctx

    return _dependency
