"""IndexConfiguration lifecycle endpoints (`/api/v1/index-configurations`)."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from apps.api.dependencies import get_collection_service, require_permission
from groundline_core import AuthContext, Permission
from groundline_retrieval import (
    CollectionService,
    IndexConfigurationCreate,
    IndexConfigurationView,
)

router = APIRouter(prefix="/index-configurations", tags=["index-configurations"])


class IndexConfigurationListResponse(BaseModel):
    """List response for tenant index configurations."""

    items: list[IndexConfigurationView]


@router.post("", response_model=IndexConfigurationView, status_code=status.HTTP_201_CREATED)
async def create_index_configuration(
    payload: IndexConfigurationCreate,
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.INDEXES_WRITE))],
    svc: Annotated[CollectionService, Depends(get_collection_service)],
) -> IndexConfigurationView:
    """Create a new versioned IndexConfiguration."""
    return await svc.create_index_config(ctx, payload)


@router.get("", response_model=IndexConfigurationListResponse)
async def list_index_configurations(
    ctx: Annotated[AuthContext, Depends(require_permission(Permission.INDEXES_READ))],
    svc: Annotated[CollectionService, Depends(get_collection_service)],
) -> IndexConfigurationListResponse:
    """List IndexConfigurations visible in the caller's tenant."""
    return IndexConfigurationListResponse(items=await svc.list_index_configs(ctx))
