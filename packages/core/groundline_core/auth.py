"""API key & OIDC JWT authentication, Redis metadata caching, and fail-closed resolver."""

import json
import secrets
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from jwt import PyJWKClient
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from groundline_core.config import Settings
from groundline_core.db import tenant_transaction
from groundline_core.errors import AuthenticationError, AuthorizationError
from groundline_core.rbac import (
    ActorType,
    AuthContext,
    build_principals,
)
from groundline_core.telemetry import get_logger

_PASSWORD_HASHER = PasswordHasher()
_FORBIDDEN_JWT_ALGS: frozenset[str] = frozenset({"none", "NONE", "None"})
_LOGGER = get_logger(__name__)


def generate_api_key(*, pepper: str = "") -> tuple[str, str, str]:
    """Generate a new `glk_<8hex>_<secret>` credential and return `(raw_key, prefix, hash)`."""
    key_prefix = secrets.token_hex(4)
    key_secret = secrets.token_urlsafe(32)
    raw_key = f"glk_{key_prefix}_{key_secret}"
    key_hash = hash_api_key_secret(key_secret, pepper=pepper)
    return raw_key, key_prefix, key_hash


def hash_api_key_secret(key_secret: str, *, pepper: str = "") -> str:
    """Hash an API key secret with Argon2id bound to the server pepper."""
    material = f"{pepper}:{key_secret}" if pepper else key_secret
    return _PASSWORD_HASHER.hash(material)


def verify_api_key_secret(key_secret: str, stored_hash: str, *, pepper: str = "") -> bool:
    """Verify an API key secret against a persisted Argon2id hash."""
    material = f"{pepper}:{key_secret}" if pepper else key_secret
    try:
        return bool(_PASSWORD_HASHER.verify(stored_hash, material))
    except (VerifyMismatchError, InvalidHashError):
        return False


def parse_api_key(raw_key: str) -> tuple[str, str]:
    """Parse `glk_<8char_prefix>_<secret>` and fail closed on malformed tokens."""
    stripped = raw_key.strip()
    if not stripped.startswith("glk_"):
        raise AuthenticationError(
            "Invalid API key format.",
            error_code="AUTH_INVALID_CREDENTIAL",
        )
    rest = stripped[4:]
    if len(rest) < 28 or rest[8] != "_":
        raise AuthenticationError(
            "Invalid API key format.",
            error_code="AUTH_INVALID_CREDENTIAL",
        )
    key_prefix = rest[:8]
    key_secret = rest[9:]
    if not key_prefix.isalnum() or len(key_secret) < 16:
        raise AuthenticationError(
            "Invalid API key format.",
            error_code="AUTH_INVALID_CREDENTIAL",
        )
    return key_prefix, key_secret


class JWTAuthVerifier:
    """OIDC / JWT verifier rejecting `alg=none` and validating issuer, audience, and expiry."""

    def __init__(self, settings: Settings) -> None:
        self._issuer = settings.jwt_issuer
        self._audience = settings.jwt_audience
        self._public_key_pem = settings.jwt_public_key_pem
        self._jwks_client = (
            PyJWKClient(settings.jwt_jwks_url) if settings.jwt_jwks_url else None
        )
        self._algorithms = [
            alg for alg in settings.jwt_algorithms if alg not in _FORBIDDEN_JWT_ALGS
        ]
        if not self._algorithms:
            self._algorithms = ["RS256", "ES256"]

    def decode(self, token: str) -> dict[str, Any]:
        """Validate and decode a JWT bearer token, failing closed on any invalid claim."""
        try:
            header = jwt.get_unverified_header(token)
        except InvalidTokenError as exc:
            raise AuthenticationError(
                "Malformed JWT header.",
                error_code="AUTH_INVALID_CREDENTIAL",
            ) from exc

        alg = header.get("alg")
        if not isinstance(alg, str) or alg in _FORBIDDEN_JWT_ALGS or alg not in self._algorithms:
            raise AuthenticationError(
                "Unsupported or forbidden JWT signing algorithm.",
                error_code="AUTH_INVALID_CREDENTIAL",
            )

        signing_key: Any = self._public_key_pem
        if signing_key is None and self._jwks_client is not None:
            try:
                signing_key = self._jwks_client.get_signing_key_from_jwt(token).key
            except Exception as exc:
                raise AuthenticationError(
                    "Unable to resolve JWT signing key from JWKS.",
                    error_code="AUTH_INVALID_CREDENTIAL",
                ) from exc

        if signing_key is None:
            raise AuthenticationError(
                "JWT authentication is not configured on this server.",
                error_code="AUTH_INVALID_CREDENTIAL",
            )

        try:
            decoded: dict[str, Any] = jwt.decode(
                token,
                key=signing_key,
                algorithms=self._algorithms,
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["sub", "exp", "iss", "aud"]},
            )
            return decoded
        except ExpiredSignatureError as exc:
            raise AuthenticationError(
                "JWT bearer token has expired.",
                error_code="AUTH_EXPIRED",
            ) from exc
        except InvalidTokenError as exc:
            raise AuthenticationError(
                "Invalid JWT bearer token.",
                error_code="AUTH_INVALID_CREDENTIAL",
            ) from exc


class AuthResolverPort(Protocol):
    """Port resolving an API key or JWT credential into an immutable `AuthContext`."""

    async def resolve_api_key(
        self,
        raw_key: str,
        *,
        requested_tenant_id: str | None = None,
        request_id: str | None = None,
    ) -> AuthContext:
        """Resolve and validate a `glk_...` API key."""
        ...

    async def resolve_jwt(
        self,
        token: str,
        *,
        requested_tenant_id: str | None = None,
        request_id: str | None = None,
    ) -> AuthContext:
        """Resolve and validate an OIDC/JWT bearer token."""
        ...

    async def invalidate_api_key(self, key_prefix: str) -> None:
        """Evict cached API key metadata immediately on revocation."""
        ...


def _parse_optional_uuid(raw_value: str | None, *, header_name: str) -> UUID | None:
    if raw_value is None or not raw_value.strip():
        return None
    try:
        return UUID(raw_value.strip())
    except ValueError as exc:
        raise AuthorizationError(
            f"Malformed UUID in header '{header_name}'.",
            error_code="TENANT_MISMATCH",
        ) from exc


class PostgresRedisAuthResolver:
    """Fail-closed authentication resolver backed by PostgreSQL and short-TTL Redis cache."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        redis_client: Redis | None = None,
        jwt_verifier: JWTAuthVerifier | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._redis = redis_client
        self._jwt_verifier = jwt_verifier or JWTAuthVerifier(settings)

    def _cache_key(self, key_prefix: str) -> str:
        return f"groundline:auth:apikey:{key_prefix}"

    async def invalidate_api_key(self, key_prefix: str) -> None:
        """Immediately remove cached API key metadata when a key is revoked."""
        if self._redis is None:
            return
        try:
            await self._redis.delete(self._cache_key(key_prefix))
        except Exception:
            # Fail open only for cache eviction; DB authoritative revoked_at still governs.
            return

    async def _fetch_api_key_record(self, key_prefix: str) -> dict[str, Any] | None:
        if self._redis is not None and self._settings.auth_cache_ttl_seconds > 0:
            try:
                cached = await self._redis.get(self._cache_key(key_prefix))
                if isinstance(cached, str) and cached:
                    parsed: dict[str, Any] = json.loads(cached)
                    return parsed
            except Exception as exc:
                # Gracefully fall back to PostgreSQL on Redis outage (RAG-COMP-001 §2).
                _LOGGER.warning("auth_cache_read_failed", error=type(exc).__name__)

        async with self._session_factory() as session:
            async with session.begin():
                row = (
                    await session.execute(
                        text(
                            "SELECT key_id, tenant_id, organization_id, user_id, key_hash, "
                            "scopes, allowed_collection_ids, expires_at, revoked_at, "
                            "tenant_status, org_status, user_status, role_names "
                            "FROM resolve_api_key_auth(:key_prefix)"
                        ),
                        {"key_prefix": key_prefix},
                    )
                ).mappings().first()

        if row is None:
            return None

        record: dict[str, Any] = {
            "key_id": str(row["key_id"]),
            "tenant_id": str(row["tenant_id"]),
            "organization_id": str(row["organization_id"]),
            "user_id": str(row["user_id"]) if row["user_id"] is not None else None,
            "key_hash": str(row["key_hash"]),
            "scopes": list(row["scopes"] or []),
            "allowed_collection_ids": (
                [str(cid) for cid in row["allowed_collection_ids"]]
                if row["allowed_collection_ids"] is not None
                else None
            ),
            "expires_at": row["expires_at"].isoformat() if row["expires_at"] is not None else None,
            "revoked_at": row["revoked_at"].isoformat() if row["revoked_at"] is not None else None,
            "tenant_status": str(row["tenant_status"]),
            "org_status": str(row["org_status"]),
            "user_status": str(row["user_status"]) if row["user_status"] is not None else None,
            "role_names": list(row["role_names"] or []),
        }

        if (
            self._redis is not None
            and self._settings.auth_cache_ttl_seconds > 0
            and record["revoked_at"] is None
        ):
            try:
                await self._redis.set(
                    self._cache_key(key_prefix),
                    json.dumps(record),
                    ex=self._settings.auth_cache_ttl_seconds,
                )
            except Exception as exc:
                _LOGGER.warning("auth_cache_write_failed", error=type(exc).__name__)

        return record

    async def resolve_api_key(
        self,
        raw_key: str,
        *,
        requested_tenant_id: str | None = None,
        request_id: str | None = None,
    ) -> AuthContext:
        """Resolve `glk_<prefix>_<secret>` into a verified fail-closed `AuthContext`."""
        header_tenant_id = _parse_optional_uuid(requested_tenant_id, header_name="X-Tenant-ID")
        key_prefix, key_secret = parse_api_key(raw_key)
        record = await self._fetch_api_key_record(key_prefix)
        if record is None:
            raise AuthenticationError(
                "Invalid or unknown API key.",
                error_code="AUTH_INVALID_CREDENTIAL",
            )

        if not verify_api_key_secret(
            key_secret, record["key_hash"], pepper=self._settings.api_key_pepper
        ):
            raise AuthenticationError(
                "Invalid API key secret.",
                error_code="AUTH_INVALID_CREDENTIAL",
            )

        if record["revoked_at"] is not None:
            raise AuthenticationError(
                "API key has been revoked.",
                error_code="AUTH_INVALID_CREDENTIAL",
            )

        expires_raw = record.get("expires_at")
        if isinstance(expires_raw, str):
            expires_at = datetime.fromisoformat(expires_raw)
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if expires_at <= datetime.now(UTC):
                raise AuthenticationError(
                    "API key has expired.",
                    error_code="AUTH_EXPIRED",
                )

        if record["org_status"] != "active" or record["tenant_status"] != "active":
            raise AuthorizationError(
                "Tenant or organization is suspended.",
                error_code="AUTHZ_FORBIDDEN",
            )

        if record["user_status"] is not None and record["user_status"] != "active":
            raise AuthenticationError(
                "Credential owner user is inactive.",
                error_code="AUTH_INVALID_CREDENTIAL",
            )

        tenant_id = UUID(record["tenant_id"])
        organization_id = UUID(record["organization_id"])
        if header_tenant_id is not None and header_tenant_id != tenant_id:
            raise AuthorizationError(
                "X-Tenant-ID header conflicts with API key tenant scope.",
                error_code="TENANT_MISMATCH",
            )

        key_id = UUID(record["key_id"])
        user_id = UUID(record["user_id"]) if record["user_id"] is not None else None
        actor_id = user_id or key_id
        actor_type: ActorType = "user" if user_id is not None else "api_key"
        roles = frozenset(str(r) for r in record.get("role_names", []))
        scopes = frozenset(str(s) for s in record.get("scopes", []))
        if not scopes:
            raise AuthorizationError(
                "API key defines zero granted scopes.",
                error_code="AUTHZ_FORBIDDEN",
            )

        allowed_collections = (
            frozenset(UUID(cid) for cid in record["allowed_collection_ids"])
            if record.get("allowed_collection_ids") is not None
            else None
        )

        principals = build_principals(
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_type=actor_type,
            roles=roles,
            api_key_id=key_id,
        )
        return AuthContext(
            organization_id=organization_id,
            tenant_id=tenant_id,
            actor_id=actor_id,
            actor_type=actor_type,
            roles=roles,
            permissions=scopes,
            principals=principals,
            allowed_collection_ids=allowed_collections,
            api_key_id=key_id,
            request_id=request_id,
        )

    async def resolve_jwt(
        self,
        token: str,
        *,
        requested_tenant_id: str | None = None,
        request_id: str | None = None,
    ) -> AuthContext:
        """Resolve an OIDC/JWT token and load PostgreSQL user + RBAC roles under RLS."""
        claims = self._jwt_verifier.decode(token)
        subject = str(claims["sub"])

        header_tenant_id = _parse_optional_uuid(requested_tenant_id, header_name="X-Tenant-ID")
        claim_tenant_raw = claims.get("tenant_id")
        claim_tenant_id = (
            _parse_optional_uuid(str(claim_tenant_raw), header_name="jwt.tenant_id")
            if claim_tenant_raw is not None
            else None
        )

        if (
            header_tenant_id is not None
            and claim_tenant_id is not None
            and header_tenant_id != claim_tenant_id
        ):
            raise AuthorizationError(
                "X-Tenant-ID header conflicts with JWT tenant_id claim.",
                error_code="TENANT_MISMATCH",
            )

        target_tenant_id = header_tenant_id or claim_tenant_id
        if target_tenant_id is None:
            raise AuthorizationError(
                "Tenant context could not be determined from token or X-Tenant-ID header.",
                error_code="TENANT_MISMATCH",
            )

        async with self._session_factory() as session:
            async with session.begin():
                user_row = (
                    await session.execute(
                        text(
                            "SELECT user_id, tenant_id, organization_id, user_status, "
                            "tenant_status, org_status "
                            "FROM resolve_jwt_subject_auth(:sub, :tenant_id)"
                        ),
                        {"sub": subject, "tenant_id": str(target_tenant_id)},
                    )
                ).mappings().first()

        if user_row is None:
            raise AuthenticationError(
                "Authenticated subject is not registered in the target tenant.",
                error_code="AUTH_INVALID_CREDENTIAL",
            )
        if user_row["user_status"] != "active":
            raise AuthenticationError(
                "User account is inactive.",
                error_code="AUTH_INVALID_CREDENTIAL",
            )
        if user_row["tenant_status"] != "active" or user_row["org_status"] != "active":
            raise AuthorizationError(
                "Tenant or organization is suspended.",
                error_code="AUTHZ_FORBIDDEN",
            )

        user_id = UUID(str(user_row["user_id"]))
        tenant_id = UUID(str(user_row["tenant_id"]))
        organization_id = UUID(str(user_row["organization_id"]))

        async with tenant_transaction(
            self._session_factory,
            tenant_id,
            organization_id=organization_id,
        ) as session:
            role_rows = (
                await session.execute(
                    text(
                        "SELECT r.name, r.permissions "
                        "FROM user_roles ur "
                        "JOIN roles r ON r.id = ur.role_id AND r.tenant_id = ur.tenant_id "
                        "WHERE ur.user_id = :user_id AND ur.collection_id IS NULL"
                    ),
                    {"user_id": str(user_id)},
                )
            ).mappings().all()

        roles: set[str] = set()
        permissions: set[str] = set()
        for r in role_rows:
            roles.add(str(r["name"]))
            for perm in r["permissions"] or []:
                permissions.add(str(perm))

        if not permissions:
            raise AuthorizationError(
                "Authenticated user has no assigned tenant permissions.",
                error_code="AUTHZ_FORBIDDEN",
            )

        principals = build_principals(
            tenant_id=tenant_id,
            actor_id=user_id,
            actor_type="user",
            roles=frozenset(roles),
        )
        return AuthContext(
            organization_id=organization_id,
            tenant_id=tenant_id,
            actor_id=user_id,
            actor_type="user",
            roles=frozenset(roles),
            permissions=frozenset(permissions),
            principals=principals,
            allowed_collection_ids=None,
            api_key_id=None,
            request_id=request_id,
        )
