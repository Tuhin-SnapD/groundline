"""RBAC permissions, AuthContext, and deterministic CollectionGate/DocumentGate ACL engine."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal
from uuid import UUID

from groundline_core.errors import AuthorizationError

Visibility = Literal["tenant", "restricted"]
ActorType = Literal["user", "api_key", "system"]


class Permission(StrEnum):
    """Canonical RBAC permission constants matching RAG-API-001 §2 and RAG-SEC-001 §3.2."""

    TENANTS_READ = "tenants:read"
    TENANTS_WRITE = "tenants:write"
    API_KEYS_READ = "api_keys:read"
    API_KEYS_WRITE = "api_keys:write"
    AUDIT_READ = "audit:read"
    COLLECTIONS_READ = "collections:read"
    COLLECTIONS_WRITE = "collections:write"
    COLLECTIONS_DELETE = "collections:delete"
    DOCUMENTS_READ = "documents:read"
    DOCUMENTS_WRITE = "documents:write"
    DOCUMENTS_ADMIN = "documents:admin"
    DOCUMENTS_DELETE = "documents:delete"
    INDEXES_READ = "indexes:read"
    INDEXES_WRITE = "indexes:write"
    RETRIEVE_EXECUTE = "retrieve:execute"
    QA_EXECUTE = "qa:execute"
    DIAGNOSTICS_READ = "diagnostics:read"
    EVAL_READ = "eval:read"
    EVAL_WRITE = "eval:write"


ALL_TENANT_PERMISSIONS: frozenset[str] = frozenset(p.value for p in Permission)

BASELINE_ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "org_admin": ALL_TENANT_PERMISSIONS,
    "tenant_admin": ALL_TENANT_PERMISSIONS - {Permission.TENANTS_WRITE.value},
    "knowledge_admin": frozenset(
        {
            Permission.TENANTS_READ.value,
            Permission.COLLECTIONS_READ.value,
            Permission.COLLECTIONS_WRITE.value,
            Permission.COLLECTIONS_DELETE.value,
            Permission.DOCUMENTS_READ.value,
            Permission.DOCUMENTS_WRITE.value,
            Permission.DOCUMENTS_ADMIN.value,
            Permission.DOCUMENTS_DELETE.value,
            Permission.INDEXES_READ.value,
            Permission.INDEXES_WRITE.value,
            Permission.RETRIEVE_EXECUTE.value,
            Permission.QA_EXECUTE.value,
            Permission.DIAGNOSTICS_READ.value,
            Permission.EVAL_READ.value,
            Permission.EVAL_WRITE.value,
        }
    ),
    "developer": frozenset(
        {
            Permission.TENANTS_READ.value,
            Permission.COLLECTIONS_READ.value,
            Permission.COLLECTIONS_WRITE.value,
            Permission.DOCUMENTS_READ.value,
            Permission.DOCUMENTS_WRITE.value,
            Permission.INDEXES_READ.value,
            Permission.RETRIEVE_EXECUTE.value,
            Permission.QA_EXECUTE.value,
            Permission.DIAGNOSTICS_READ.value,
            Permission.EVAL_READ.value,
            Permission.EVAL_WRITE.value,
        }
    ),
    "reader": frozenset(
        {
            Permission.TENANTS_READ.value,
            Permission.COLLECTIONS_READ.value,
            Permission.DOCUMENTS_READ.value,
            Permission.RETRIEVE_EXECUTE.value,
            Permission.QA_EXECUTE.value,
        }
    ),
    "auditor": frozenset(
        {
            Permission.TENANTS_READ.value,
            Permission.AUDIT_READ.value,
            Permission.EVAL_READ.value,
            Permission.DIAGNOSTICS_READ.value,
        }
    ),
}


@dataclass(frozen=True, slots=True)
class AuthContext:
    """Immutable verified authorization context required across tenant-scoped services."""

    organization_id: UUID
    tenant_id: UUID
    actor_id: UUID
    actor_type: ActorType
    roles: frozenset[str]
    permissions: frozenset[str]
    principals: frozenset[str]
    allowed_collection_ids: frozenset[UUID] | None = None
    api_key_id: UUID | None = None
    request_id: str | None = None

    def is_valid(self) -> bool:
        """Verify mandatory fail-closed invariants on principal set."""
        return len(self.principals) > 0 and len(self.permissions) > 0


@dataclass(frozen=True, slots=True)
class ACLDecision:
    """Result of evaluating CollectionGate AND DocumentGate."""

    allowed: bool
    collection_gate_passed: bool
    document_gate_passed: bool
    reason: str


def build_principals(
    *,
    tenant_id: UUID,
    actor_id: UUID,
    actor_type: ActorType,
    roles: frozenset[str],
    api_key_id: UUID | None = None,
    extra_principals: frozenset[str] | None = None,
) -> frozenset[str]:
    """Build canonical principal strings (`tenant:<uuid>`, `user:<uuid>`, `role:<name>`)."""
    principals: set[str] = {f"tenant:{tenant_id}"}
    if actor_type == "user":
        principals.add(f"user:{actor_id}")
    elif actor_type == "api_key":
        principals.add(f"api_key:{actor_id}")
    else:
        principals.add(f"system:{actor_id}")

    if api_key_id is not None:
        principals.add(f"api_key:{api_key_id}")

    for role in roles:
        principals.add(f"role:{role}")

    if extra_principals:
        principals.update(extra_principals)

    return frozenset(principals)


def evaluate_collection_and_document_acl(
    *,
    ctx_principals: frozenset[str],
    collection_visibility: Visibility | str,
    collection_acl_principals: frozenset[str],
    document_inherit_collection_acl: bool,
    document_visibility: Visibility | str,
    document_acl_principals: frozenset[str],
) -> ACLDecision:
    """Evaluate conjunctive CollectionGate AND DocumentGate per RAG-SEC-001 §3.3 truth table."""
    if not ctx_principals:
        return ACLDecision(
            allowed=False,
            collection_gate_passed=False,
            document_gate_passed=False,
            reason="fail_closed_empty_principals",
        )

    if collection_visibility == "tenant":
        collection_gate = True
    elif collection_visibility == "restricted":
        collection_gate = bool(ctx_principals & collection_acl_principals)
    else:
        collection_gate = False

    if not collection_gate:
        return ACLDecision(
            allowed=False,
            collection_gate_passed=False,
            document_gate_passed=False,
            reason="denied_by_collection_gate",
        )

    if document_inherit_collection_acl:
        effective_doc_visibility: str = collection_visibility
        effective_doc_acl = collection_acl_principals
    else:
        effective_doc_visibility = document_visibility
        effective_doc_acl = document_acl_principals

    if effective_doc_visibility == "tenant":
        document_gate = True
    elif effective_doc_visibility == "restricted":
        document_gate = bool(ctx_principals & effective_doc_acl)
    else:
        document_gate = False

    if not document_gate:
        return ACLDecision(
            allowed=False,
            collection_gate_passed=True,
            document_gate_passed=False,
            reason="denied_by_document_gate",
        )

    return ACLDecision(
        allowed=True,
        collection_gate_passed=True,
        document_gate_passed=True,
        reason="allowed",
    )


class RBACAuthorizer:
    """Fail-closed RBAC and collection-scope authorizer (`RAG-COMP-001` §2)."""

    def authorize(
        self,
        ctx: AuthContext,
        permission: Permission | str,
        *,
        collection_id: UUID | None = None,
    ) -> None:
        """Raise AuthorizationError if principal lacks permission or collection scope."""
        if not ctx.is_valid():
            raise AuthorizationError(
                "Authorization context has empty principals or permissions.",
                error_code="AUTHZ_FORBIDDEN",
            )

        required_perm = permission.value if isinstance(permission, Permission) else permission
        if required_perm not in ctx.permissions:
            raise AuthorizationError(
                f"Principal lacks required permission '{required_perm}'.",
                error_code="AUTHZ_FORBIDDEN",
            )

        if (
            collection_id is not None
            and ctx.allowed_collection_ids is not None
            and collection_id not in ctx.allowed_collection_ids
        ):
            raise AuthorizationError(
                "Credential is not authorized for the requested collection scope.",
                error_code="AUTHZ_FORBIDDEN",
            )
