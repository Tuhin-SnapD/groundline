"""Mandatory server-side Qdrant pre-filter construction (`RAG-SEC-001` §§3.3, 8)."""

from typing import Any
from uuid import UUID

from qdrant_client import models

from groundline_core import AuthContext, AuthorizationError, ValidationError

RESERVED_SECURITY_KEYS: frozenset[str] = frozenset(
    {
        "tenant_id",
        "collection_id",
        "document_id",
        "document_version_id",
        "index_config_id",
        "collection_visibility",
        "collection_acl_principals",
        "visibility",
        "acl_principals",
        "acl_version",
        "status",
    }
)


class RetrievalFilterBuilder:
    """Builds single-stage Qdrant filters enforcing tenant, active status, and ACL gates."""

    @staticmethod
    def build(
        ctx: AuthContext,
        *,
        collection_ids: list[UUID] | None = None,
        metadata_filters: dict[str, Any] | None = None,
    ) -> models.Filter:
        """Construct fail-closed Qdrant Filter enforcing `CollectionGate AND DocumentGate`."""
        if not ctx.is_valid():
            raise AuthorizationError(
                "Retrieval requires a valid authenticated context with non-empty principals.",
                error_code="AUTHZ_FORBIDDEN",
            )

        principal_list = sorted(ctx.principals)
        must: list[models.Condition] = [
            models.FieldCondition(
                key="tenant_id",
                match=models.MatchValue(value=str(ctx.tenant_id)),
            ),
            models.FieldCondition(
                key="status",
                match=models.MatchValue(value="active"),
            ),
            # Conjunctive CollectionGate: tenant-visible OR principal matches collection ACL
            models.Filter(
                should=[
                    models.FieldCondition(
                        key="collection_visibility",
                        match=models.MatchValue(value="tenant"),
                    ),
                    models.FieldCondition(
                        key="collection_acl_principals",
                        match=models.MatchAny(any=principal_list),
                    ),
                ]
            ),
            # Conjunctive DocumentGate: tenant-visible OR principal matches effective document ACL
            models.Filter(
                should=[
                    models.FieldCondition(
                        key="visibility",
                        match=models.MatchValue(value="tenant"),
                    ),
                    models.FieldCondition(
                        key="acl_principals",
                        match=models.MatchAny(any=principal_list),
                    ),
                ]
            ),
        ]

        # Enforce collection filter & API key allowed_collection_ids boundaries
        effective_collection_ids: list[UUID] | None = collection_ids
        if ctx.allowed_collection_ids is not None:
            if collection_ids:
                unauthorized = [
                    cid for cid in collection_ids if cid not in ctx.allowed_collection_ids
                ]
                if unauthorized:
                    raise AuthorizationError(
                        "Requested collection_ids exceed API key allowed_collection_ids scope.",
                        error_code="AUTHZ_FORBIDDEN",
                    )
            else:
                effective_collection_ids = sorted(ctx.allowed_collection_ids)

        if effective_collection_ids:
            must.append(
                models.FieldCondition(
                    key="collection_id",
                    match=models.MatchAny(any=[str(cid) for cid in effective_collection_ids]),
                )
            )

        # Namespace and validate user metadata filters cleanly
        if metadata_filters:
            for key, raw_value in metadata_filters.items():
                clean_key = key.strip()
                base_key = clean_key.removeprefix("metadata.")
                if base_key in RESERVED_SECURITY_KEYS or not base_key:
                    raise ValidationError(
                        f"Metadata filter key '{key}' is reserved and cannot be supplied.",
                        error_code="VALIDATION_ERROR",
                    )
                if isinstance(raw_value, (str, int, bool)):
                    must.append(
                        models.FieldCondition(
                            key=f"metadata.{base_key}",
                            match=models.MatchValue(value=raw_value),
                        )
                    )
                elif isinstance(raw_value, list):
                    must.append(
                        models.FieldCondition(
                            key=f"metadata.{base_key}",
                            match=models.MatchAny(any=raw_value),
                        )
                    )
                else:
                    raise ValidationError(
                        f"Unsupported filter value type for metadata key '{base_key}'.",
                        error_code="VALIDATION_ERROR",
                    )

        return models.Filter(must=must)
