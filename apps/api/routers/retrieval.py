"""Search, dense retrieval, and diagnostic inspection endpoints."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from apps.api.dependencies import get_retrieval_service, require_permission
from groundline_core import AuthContext, Permission
from groundline_retrieval import RetrievalResult, RetrievalService

router = APIRouter(tags=["retrieval"])


class RetrievalFiltersRequest(BaseModel):
    """Client metadata filter envelope isolated under Qdrant `metadata.*`."""

    metadata: dict[str, Any] = Field(default_factory=dict)


class SearchOrRetrieveRequest(BaseModel):
    """Request contract for `POST /api/v1/search` and `POST /api/v1/retrieve`."""

    query: str = Field(min_length=1, max_length=4000)
    collection_ids: list[UUID] | None = None
    mode: str = Field(default="dense")
    candidate_top_n: int | None = Field(default=None, ge=1, le=200)
    top_k: int = Field(default=5, ge=1, le=50)
    filters: RetrievalFiltersRequest | None = None


@router.post("/search", response_model=RetrievalResult)
async def search_passages(
    payload: SearchOrRetrieveRequest,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.RETRIEVE_EXECUTE))],
    svc: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> RetrievalResult:
    """Execute direct ACL-aware dense search."""
    return await svc.retrieve(
        ctx,
        query=payload.query,
        collection_ids=payload.collection_ids,
        mode=payload.mode,
        top_k=payload.top_k,
        candidate_top_n=payload.candidate_top_n,
        metadata_filters=payload.filters.metadata if payload.filters else None,
    )


@router.post("/retrieve", response_model=RetrievalResult)
async def retrieve_passages(
    payload: SearchOrRetrieveRequest,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.RETRIEVE_EXECUTE))],
    svc: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> RetrievalResult:
    """Execute configurable retrieval with diagnostics."""
    return await svc.retrieve(
        ctx,
        query=payload.query,
        collection_ids=payload.collection_ids,
        mode=payload.mode,
        top_k=payload.top_k,
        candidate_top_n=payload.candidate_top_n,
        metadata_filters=payload.filters.metadata if payload.filters else None,
    )


@router.get("/retrieval-runs/{run_id}")
async def get_retrieval_run(
    run_id: UUID,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.DIAGNOSTICS_READ))],
    svc: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> dict[str, Any]:
    """Inspect persisted RetrievalRun candidates, stale-filter counts, and latency."""
    return await svc.get_retrieval_run(ctx, run_id)
