"""Collection management and reindex trigger endpoints (`/api/v1/collections`)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel

from apps.api.dependencies import (
    get_collection_service,
    get_ingestion_service,
    require_permission,
)
from groundline_core import AuthContext, Permission
from groundline_ingestion import IngestionService, ReindexAcceptedResult
from groundline_retrieval import (
    CollectionCreate,
    CollectionService,
    CollectionUpdate,
    CollectionView,
)

router = APIRouter(prefix="/collections", tags=["collections"])


class CollectionListResponse(BaseModel):
    """List response for collections authorized to the caller."""

    items: list[CollectionView]


class ReindexRequest(BaseModel):
    """Request payload for `POST /api/v1/collections/{collection_id}/reindex`."""

    target_index_config_id: UUID


@router.post("", response_model=CollectionView, status_code=status.HTTP_201_CREATED)
async def create_collection(
    payload: CollectionCreate,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.COLLECTIONS_WRITE))],
    svc: Annotated[CollectionService, Depends(get_collection_service)],
) -> CollectionView:
    """Create a knowledge collection bound to an IndexConfiguration."""
    return await svc.create_collection(ctx, payload)


@router.get("", response_model=CollectionListResponse)
async def list_collections(
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.COLLECTIONS_READ))],
    svc: Annotated[CollectionService, Depends(get_collection_service)],
) -> CollectionListResponse:
    """List collections authorized under CollectionGate and API key collection scope."""
    return CollectionListResponse(items=await svc.list_collections(ctx))


@router.get("/{collection_id}", response_model=CollectionView)
async def get_collection(
    collection_id: UUID,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.COLLECTIONS_READ))],
    svc: Annotated[CollectionService, Depends(get_collection_service)],
) -> CollectionView:
    """Get collection details after verifying existence and ACLs."""
    return await svc.get_collection(ctx, collection_id)


@router.patch("/{collection_id}", response_model=CollectionView)
async def update_collection(
    collection_id: UUID,
    payload: CollectionUpdate,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.COLLECTIONS_WRITE))],
    svc: Annotated[CollectionService, Depends(get_collection_service)],
) -> CollectionView:
    """Update collection ACLs, metadata, or active index configuration."""
    return await svc.update_collection(ctx, collection_id, payload)


@router.delete("/{collection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_collection(
    collection_id: UUID,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.COLLECTIONS_DELETE))],
    svc: Annotated[CollectionService, Depends(get_collection_service)],
) -> Response:
    """Delete a collection and cascade its documents."""
    await svc.delete_collection(ctx, collection_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{collection_id}/reindex",
    response_model=ReindexAcceptedResult,
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_reindex(
    collection_id: UUID,
    payload: ReindexRequest,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.INDEXES_WRITE))],
    ingestion_svc: Annotated[IngestionService, Depends(get_ingestion_service)],
) -> ReindexAcceptedResult:
    """Trigger async reindexing of collection documents into target IndexConfiguration."""
    return await ingestion_svc.trigger_reindex(
        ctx,
        collection_id=collection_id,
        target_index_config_id=payload.target_index_config_id,
    )
