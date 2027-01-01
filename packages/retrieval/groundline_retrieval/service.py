"""IndexConfiguration, Collection management, and ACL-revalidated dense retrieval service."""

import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from groundline_core import (
    AuditEventCreate,
    AuditLoggerPort,
    AuthContext,
    ConflictError,
    EmbeddingProviderPort,
    ModelSpec,
    Permission,
    RBACAuthorizer,
    ResourceNotFoundError,
    Settings,
    UnitOfWorkPort,
    ValidationError,
    VectorStorePort,
    evaluate_collection_and_document_acl,
    get_logger,
)
from groundline_retrieval.models import (
    CollectionModel,
    IndexConfigurationModel,
    RetrievalRunModel,
    RetrievedPassageModel,
)

_LOGGER = get_logger(__name__)


class IndexConfigurationCreate(BaseModel):
    """Input payload for `POST /api/v1/index-configurations`."""

    name: str = Field(min_length=2, max_length=120)
    chunking_strategy: str = Field(
        default="recursive", pattern=r"^(fixed|recursive|structure_aware|semantic)$"
    )
    chunking_params: dict[str, Any] = Field(
        default_factory=lambda: {"chunk_size": 800, "chunk_overlap": 120}
    )
    embedding_provider: str = Field(default="deterministic", min_length=2, max_length=64)
    embedding_model: str = Field(default="deterministic-1536", min_length=2, max_length=120)
    embedding_model_version: str = Field(default="v1", min_length=1, max_length=64)
    embedding_dimensions: int = Field(default=1536, ge=64, le=4096)
    sparse_strategy: str = Field(default="none", pattern=r"^(none|qdrant_bm25|opensearch)$")
    vector_namespace: str = Field(default="chunks_1536_cosine", min_length=2, max_length=120)


class IndexConfigurationView(BaseModel):
    """Persisted immutable IndexConfiguration representation."""

    id: UUID
    tenant_id: UUID
    name: str
    version: int
    chunking_strategy: str
    chunking_params: dict[str, Any]
    embedding_provider: str
    embedding_model: str
    embedding_model_version: str
    embedding_dimensions: int
    sparse_strategy: str
    vector_namespace: str
    status: str
    created_at: datetime


class CollectionCreate(BaseModel):
    """Input payload for `POST /api/v1/collections`."""

    name: str = Field(min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    active_index_config_id: UUID
    visibility: str = Field(default="tenant", pattern=r"^(tenant|restricted)$")
    acl_principals: list[str] = Field(default_factory=list)


class CollectionUpdate(BaseModel):
    """Input payload for `PATCH /api/v1/collections/{collection_id}`."""

    description: str | None = None
    visibility: str | None = Field(default=None, pattern=r"^(tenant|restricted)$")
    acl_principals: list[str] | None = None
    active_index_config_id: UUID | None = None


class CollectionView(BaseModel):
    """Knowledge collection view."""

    id: UUID
    tenant_id: UUID
    active_index_config_id: UUID
    name: str
    description: str | None
    visibility: str
    acl_principals: list[str]
    acl_version: int
    created_at: datetime
    updated_at: datetime


class RetrievedPassageDTO(BaseModel):
    """Authorized retrieved chunk returned by `POST /api/v1/search` and `/api/v1/retrieve`."""

    retrieved_passage_id: UUID
    chunk_id: UUID
    document_id: UUID
    document_version_id: UUID
    collection_id: UUID
    content: str
    source_location: dict[str, Any]
    metadata: dict[str, Any]
    scores: dict[str, float]
    rank: int


class RetrievalDiagnosticsDTO(BaseModel):
    """Latency and candidate hygiene telemetry for a retrieval run."""

    total_latency_ms: int
    embedding_latency_ms: int
    dense_latency_ms: int
    hydration_latency_ms: int
    candidates_evaluated: int
    stale_filtered_count: int


class RetrievalResult(BaseModel):
    """Full response returned by `/api/v1/search` and `/api/v1/retrieve`."""

    retrieval_run_id: UUID
    mode_used: str
    degraded: bool
    passages: list[RetrievedPassageDTO]
    diagnostics: RetrievalDiagnosticsDTO


class CollectionService:
    """Manages IndexConfigurations and Collections under tenant isolation & ACL rules."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkPort,
        rbac: RBACAuthorizer,
        audit_logger: AuditLoggerPort,
        vector_store: VectorStorePort,
    ) -> None:
        self._uow = uow
        self._rbac = rbac
        self._audit = audit_logger
        self._vectors = vector_store

    async def create_index_config(
        self, ctx: AuthContext, payload: IndexConfigurationCreate
    ) -> IndexConfigurationView:
        """Create a new versioned IndexConfiguration under PostgreSQL RLS."""
        self._rbac.authorize(ctx, Permission.INDEXES_WRITE)
        async with self._uow.session(ctx) as session:
            existing = (
                await session.execute(
                    select(IndexConfigurationModel)
                    .where(IndexConfigurationModel.name == payload.name.strip())
                    .order_by(IndexConfigurationModel.version.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            next_version = (existing.version + 1) if existing is not None else 1
            model = IndexConfigurationModel(
                id=uuid4(),
                tenant_id=ctx.tenant_id,
                name=payload.name.strip(),
                version=next_version,
                chunking_strategy=payload.chunking_strategy,
                chunking_params=dict(payload.chunking_params),
                embedding_provider=payload.embedding_provider,
                embedding_model=payload.embedding_model,
                embedding_model_version=payload.embedding_model_version,
                embedding_dimensions=payload.embedding_dimensions,
                sparse_strategy=payload.sparse_strategy,
                vector_namespace=payload.vector_namespace,
                status="active",
            )
            session.add(model)
            await session.flush()
            await self._audit.record(
                session,
                ctx,
                AuditEventCreate(
                    action="index_configuration.created",
                    resource_type="index_configuration",
                    resource_id=str(model.id),
                    outcome="success",
                    details={"name": model.name, "version": model.version},
                ),
            )
            return self._to_index_view(model)

    async def list_index_configs(self, ctx: AuthContext) -> list[IndexConfigurationView]:
        """List IndexConfigurations visible to the authenticated tenant."""
        self._rbac.authorize(ctx, Permission.INDEXES_READ)
        async with self._uow.session(ctx) as session:
            rows = (
                await session.execute(
                    select(IndexConfigurationModel).order_by(
                        IndexConfigurationModel.created_at.desc()
                    )
                )
            ).scalars().all()
        return [self._to_index_view(r) for r in rows]

    async def create_collection(
        self, ctx: AuthContext, payload: CollectionCreate
    ) -> CollectionView:
        """Create a Collection bound to an existing tenant IndexConfiguration."""
        self._rbac.authorize(ctx, Permission.COLLECTIONS_WRITE)
        try:
            async with self._uow.session(ctx) as session:
                idx = (
                    await session.execute(
                        select(IndexConfigurationModel).where(
                            IndexConfigurationModel.id == payload.active_index_config_id
                        )
                    )
                ).scalar_one_or_none()
                if idx is None:
                    raise ResourceNotFoundError("IndexConfiguration not found.")

                col = CollectionModel(
                    id=uuid4(),
                    tenant_id=ctx.tenant_id,
                    active_index_config_id=idx.id,
                    name=payload.name.strip(),
                    description=payload.description,
                    visibility=payload.visibility,
                    acl_principals=sorted(set(payload.acl_principals)),
                    acl_version=1,
                )
                session.add(col)
                await session.flush()
                await self._audit.record(
                    session,
                    ctx,
                    AuditEventCreate(
                        action="collection.created",
                        resource_type="collection",
                        resource_id=str(col.id),
                        outcome="success",
                        details={"name": col.name, "visibility": col.visibility},
                    ),
                )
                return self._to_col_view(col)
        except IntegrityError as exc:
            raise ConflictError(
                f"Collection '{payload.name}' already exists in tenant.",
                error_code="DUPLICATE_COLLECTION",
            ) from exc

    async def list_collections(self, ctx: AuthContext) -> list[CollectionView]:
        """List collections the caller is authorized to see (`CollectionGate`)."""
        self._rbac.authorize(ctx, Permission.COLLECTIONS_READ)
        async with self._uow.session(ctx) as session:
            rows = (
                await session.execute(
                    select(CollectionModel).order_by(CollectionModel.created_at.desc())
                )
            ).scalars().all()
        visible: list[CollectionView] = []
        for col in rows:
            if (
                ctx.allowed_collection_ids is not None
                and col.id not in ctx.allowed_collection_ids
            ):
                continue
            if col.visibility == "tenant" or (ctx.principals & set(col.acl_principals)):
                visible.append(self._to_col_view(col))
        return visible

    async def get_collection(self, ctx: AuthContext, collection_id: UUID) -> CollectionView:
        """Fetch a collection after verifying existence and `CollectionGate`."""
        self._rbac.authorize(ctx, Permission.COLLECTIONS_READ, collection_id=collection_id)
        async with self._uow.session(ctx) as session:
            col = (
                await session.execute(
                    select(CollectionModel).where(CollectionModel.id == collection_id)
                )
            ).scalar_one_or_none()
        if col is None:
            raise ResourceNotFoundError("Collection not found.")
        if col.visibility != "tenant" and not (ctx.principals & set(col.acl_principals)):
            raise ResourceNotFoundError("Collection not found.")
        return self._to_col_view(col)

    async def update_collection(
        self, ctx: AuthContext, collection_id: UUID, payload: CollectionUpdate
    ) -> CollectionView:
        """Update collection ACLs/description/index config and sync Qdrant ACL fields."""
        self._rbac.authorize(ctx, Permission.COLLECTIONS_WRITE, collection_id=collection_id)
        vector_namespace: str | None = None
        async with self._uow.session(ctx) as session:
            col = (
                await session.execute(
                    select(CollectionModel).where(CollectionModel.id == collection_id)
                )
            ).scalar_one_or_none()
            if col is None:
                raise ResourceNotFoundError("Collection not found.")

            acl_changed = False
            if payload.description is not None:
                col.description = payload.description
            if payload.visibility is not None and payload.visibility != col.visibility:
                col.visibility = payload.visibility
                acl_changed = True
            if payload.acl_principals is not None:
                col.acl_principals = sorted(set(payload.acl_principals))
                acl_changed = True
            if payload.active_index_config_id is not None:
                idx = (
                    await session.execute(
                        select(IndexConfigurationModel).where(
                            IndexConfigurationModel.id == payload.active_index_config_id
                        )
                    )
                ).scalar_one_or_none()
                if idx is None:
                    raise ResourceNotFoundError("Target IndexConfiguration not found.")
                col.active_index_config_id = idx.id
                vector_namespace = idx.vector_namespace
            else:
                idx = (
                    await session.execute(
                        select(IndexConfigurationModel).where(
                            IndexConfigurationModel.id == col.active_index_config_id
                        )
                    )
                ).scalar_one_or_none()
                if idx is not None:
                    vector_namespace = idx.vector_namespace

            if acl_changed:
                col.acl_version += 1
            col.updated_at = datetime.now(UTC)

            await self._audit.record(
                session,
                ctx,
                AuditEventCreate(
                    action="collection.updated",
                    resource_type="collection",
                    resource_id=str(col.id),
                    outcome="success",
                    details={"acl_changed": acl_changed, "acl_version": col.acl_version},
                ),
            )
            view = self._to_col_view(col)

        if acl_changed and vector_namespace:
            try:
                await self._vectors.sync_collection_acl(
                    vector_namespace,
                    tenant_id=ctx.tenant_id,
                    collection_id=view.id,
                    collection_visibility=view.visibility,
                    collection_acl_principals=view.acl_principals,
                    acl_version=view.acl_version,
                )
            except Exception as exc:
                _LOGGER.warning("qdrant_collection_acl_sync_deferred", error=type(exc).__name__)
        return view

    async def delete_collection(self, ctx: AuthContext, collection_id: UUID) -> None:
        """Delete a collection after audit logging (cascades documents/chunks)."""
        self._rbac.authorize(ctx, Permission.COLLECTIONS_DELETE, collection_id=collection_id)
        async with self._uow.session(ctx) as session:
            col = (
                await session.execute(
                    select(CollectionModel).where(CollectionModel.id == collection_id)
                )
            ).scalar_one_or_none()
            if col is None:
                raise ResourceNotFoundError("Collection not found.")
            await self._audit.record(
                session,
                ctx,
                AuditEventCreate(
                    action="collection.deleted",
                    resource_type="collection",
                    resource_id=str(col.id),
                    outcome="success",
                ),
            )
            await session.delete(col)

    @staticmethod
    def _to_index_view(m: IndexConfigurationModel) -> IndexConfigurationView:
        return IndexConfigurationView(
            id=m.id,
            tenant_id=m.tenant_id,
            name=m.name,
            version=m.version,
            chunking_strategy=m.chunking_strategy,
            chunking_params=dict(m.chunking_params),
            embedding_provider=m.embedding_provider,
            embedding_model=m.embedding_model,
            embedding_model_version=m.embedding_model_version,
            embedding_dimensions=m.embedding_dimensions,
            sparse_strategy=m.sparse_strategy,
            vector_namespace=m.vector_namespace,
            status=m.status,
            created_at=m.created_at,
        )

    @staticmethod
    def _to_col_view(c: CollectionModel) -> CollectionView:
        return CollectionView(
            id=c.id,
            tenant_id=c.tenant_id,
            active_index_config_id=c.active_index_config_id,
            name=c.name,
            description=c.description,
            visibility=c.visibility,
            acl_principals=list(c.acl_principals or []),
            acl_version=c.acl_version,
            created_at=c.created_at,
            updated_at=c.updated_at,
        )


class RetrievalService:
    """Executes dense ACL-prefiltered retrieval + PostgreSQL hydration revalidation."""

    def __init__(
        self,
        *,
        uow: UnitOfWorkPort,
        rbac: RBACAuthorizer,
        embedding_provider: EmbeddingProviderPort,
        vector_store: VectorStorePort,
        settings: Settings,
    ) -> None:
        self._uow = uow
        self._rbac = rbac
        self._embeddings = embedding_provider
        self._vectors = vector_store
        self._settings = settings

    async def retrieve(
        self,
        ctx: AuthContext,
        *,
        query: str,
        collection_ids: list[UUID] | None = None,
        mode: str = "dense",
        top_k: int = 5,
        candidate_top_n: int | None = None,
        metadata_filters: dict[str, Any] | None = None,
    ) -> RetrievalResult:
        """Execute dense retrieval with dual Qdrant pre-filter and Postgres ACL revalidation."""
        total_start = time.perf_counter()
        self._rbac.authorize(ctx, Permission.RETRIEVE_EXECUTE)
        if not query.strip():
            raise ValidationError("Query text must not be empty.")
        if mode != "dense":
            raise ValidationError(
                f"Mode '{mode}' is not enabled in Release 1; use 'dense'."
            )

        target_namespace = self._settings.qdrant_default_collection
        model_spec = ModelSpec(
            provider=self._settings.embedding_provider,
            model=self._settings.embedding_default_model,
            model_version="v1",
            dimensions=self._settings.qdrant_vector_dimensions,
        )

        # Resolve collection IndexConfiguration if collection_ids provided
        if collection_ids:
            for cid in collection_ids:
                self._rbac.authorize(ctx, Permission.RETRIEVE_EXECUTE, collection_id=cid)
            async with self._uow.session(ctx) as session:
                row = (
                    await session.execute(
                        select(IndexConfigurationModel)
                        .join(
                            CollectionModel,
                            CollectionModel.active_index_config_id == IndexConfigurationModel.id,
                        )
                        .where(CollectionModel.id.in_(collection_ids))
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if row is not None:
                    target_namespace = row.vector_namespace
                    model_spec = ModelSpec(
                        provider=row.embedding_provider,
                        model=row.embedding_model,
                        model_version=row.embedding_model_version,
                        dimensions=row.embedding_dimensions,
                    )

        emb_start = time.perf_counter()
        emb_res = await self._embeddings.embed_query(query, model_spec, tenant_id=ctx.tenant_id)
        emb_ms = max(1, int((time.perf_counter() - emb_start) * 1000))

        fetch_limit = max(top_k, candidate_top_n or max(top_k * 3, 20))
        dense_start = time.perf_counter()
        candidates = await self._vectors.query_dense(
            target_namespace,
            ctx=ctx,
            query_vector=emb_res.vector,
            collection_ids=collection_ids,
            metadata_filters=metadata_filters,
            limit=fetch_limit,
        )
        dense_ms = max(1, int((time.perf_counter() - dense_start) * 1000))

        hyd_start = time.perf_counter()
        authorized_passages: list[RetrievedPassageDTO] = []
        stale_filtered = 0
        run_id = uuid4()

        async with self._uow.session(ctx) as session:
            if candidates:
                chunk_ids = [str(c.chunk_id) for c in candidates]
                rows = (
                    await session.execute(
                        text(
                            """
                            SELECT
                                ch.id AS chunk_id,
                                ch.content,
                                ch.source_location,
                                ch.metadata AS chunk_metadata,
                                ch.document_version_id,
                                d.id AS document_id,
                                d.current_version_id,
                                d.lifecycle_status,
                                d.visibility AS doc_visibility,
                                d.inherit_collection_acl,
                                d.acl_principals AS doc_acl_principals,
                                c.id AS collection_id,
                                c.visibility AS col_visibility,
                                c.acl_principals AS col_acl_principals
                            FROM chunks ch
                            JOIN documents d
                              ON d.id = ch.document_id AND d.tenant_id = ch.tenant_id
                            JOIN collections c
                              ON c.id = d.collection_id AND c.tenant_id = d.tenant_id
                            WHERE ch.id = ANY(CAST(:chunk_ids AS uuid[]))
                            """
                        ),
                        {"chunk_ids": chunk_ids},
                    )
                ).mappings().all()
                by_chunk_id = {UUID(str(r["chunk_id"])): r for r in rows}

                for cand in candidates:
                    auth_row = by_chunk_id.get(cand.chunk_id)
                    if auth_row is None:
                        stale_filtered += 1
                        continue
                    if auth_row["lifecycle_status"] != "active":
                        stale_filtered += 1
                        continue
                    if (
                        auth_row["current_version_id"] is None
                        or UUID(str(auth_row["current_version_id"])) != cand.document_version_id
                    ):
                        stale_filtered += 1
                        continue

                    acl = evaluate_collection_and_document_acl(
                        ctx_principals=ctx.principals,
                        collection_visibility=str(auth_row["col_visibility"]),
                        collection_acl_principals=frozenset(
                            str(p) for p in (auth_row["col_acl_principals"] or [])
                        ),
                        document_inherit_collection_acl=bool(auth_row["inherit_collection_acl"]),
                        document_visibility=str(auth_row["doc_visibility"]),
                        document_acl_principals=frozenset(
                            str(p) for p in (auth_row["doc_acl_principals"] or [])
                        ),
                    )
                    if not acl.allowed:
                        stale_filtered += 1
                        continue

                    if len(authorized_passages) < top_k:
                        rank = len(authorized_passages) + 1
                        passage_id = uuid4()
                        authorized_passages.append(
                            RetrievedPassageDTO(
                                retrieved_passage_id=passage_id,
                                chunk_id=cand.chunk_id,
                                document_id=cand.document_id,
                                document_version_id=cand.document_version_id,
                                collection_id=cand.collection_id,
                                content=str(auth_row["content"]),
                                source_location=dict(auth_row["source_location"] or {}),
                                metadata=dict(auth_row["chunk_metadata"] or {}),
                                scores={"dense_score": round(cand.score, 6)},
                                rank=rank,
                            )
                        )

            hyd_ms = max(1, int((time.perf_counter() - hyd_start) * 1000))
            total_ms = max(1, int((time.perf_counter() - total_start) * 1000))
            diagnostics = RetrievalDiagnosticsDTO(
                total_latency_ms=total_ms,
                embedding_latency_ms=emb_ms,
                dense_latency_ms=dense_ms,
                hydration_latency_ms=hyd_ms,
                candidates_evaluated=len(candidates),
                stale_filtered_count=stale_filtered,
            )

            session.add(
                RetrievalRunModel(
                    id=run_id,
                    tenant_id=ctx.tenant_id,
                    principal_id=ctx.actor_id,
                    query_text=query,
                    collection_ids=[str(cid) for cid in (collection_ids or [])],
                    mode_used="dense",
                    candidates_evaluated=len(candidates),
                    stale_filtered_count=stale_filtered,
                    latency_ms=total_ms,
                    diagnostics=diagnostics.model_dump(),
                )
            )
            await session.flush()

            for p in authorized_passages:
                session.add(
                    RetrievedPassageModel(
                        id=p.retrieved_passage_id,
                        tenant_id=ctx.tenant_id,
                        retrieval_run_id=run_id,
                        chunk_id=p.chunk_id,
                        document_id=p.document_id,
                        document_version_id=p.document_version_id,
                        rank=p.rank,
                        score=p.scores["dense_score"],
                        scores=p.scores,
                    )
                )

        return RetrievalResult(
            retrieval_run_id=run_id,
            mode_used="dense",
            degraded=False,
            passages=authorized_passages,
            diagnostics=diagnostics,
        )

    async def get_retrieval_run(self, ctx: AuthContext, run_id: UUID) -> dict[str, Any]:
        """Inspect persisted RetrievalRun diagnostics & ranked chunk IDs under RLS."""
        self._rbac.authorize(ctx, Permission.DIAGNOSTICS_READ)
        async with self._uow.session(ctx) as session:
            run = (
                await session.execute(
                    select(RetrievalRunModel).where(RetrievalRunModel.id == run_id)
                )
            ).scalar_one_or_none()
            if run is None:
                raise ResourceNotFoundError("RetrievalRun not found.")
            passages = (
                await session.execute(
                    select(RetrievedPassageModel)
                    .where(RetrievedPassageModel.retrieval_run_id == run_id)
                    .order_by(RetrievedPassageModel.rank.asc())
                )
            ).scalars().all()

        return {
            "id": str(run.id),
            "tenant_id": str(run.tenant_id),
            "principal_id": str(run.principal_id),
            "query_text": run.query_text,
            "mode_used": run.mode_used,
            "candidates_evaluated": run.candidates_evaluated,
            "stale_filtered_count": run.stale_filtered_count,
            "latency_ms": run.latency_ms,
            "diagnostics": dict(run.diagnostics),
            "created_at": run.created_at.isoformat(),
            "passages": [
                {
                    "id": str(p.id),
                    "chunk_id": str(p.chunk_id),
                    "document_id": str(p.document_id),
                    "document_version_id": str(p.document_version_id),
                    "rank": p.rank,
                    "score": p.score,
                    "scores": dict(p.scores),
                }
                for p in passages
            ],
        }
