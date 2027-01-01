"""Cross-package repository adapters composed at the FastAPI application edge."""

from uuid import UUID

from sqlalchemy import text

from groundline_core import AuthContext, UnitOfWorkPort
from groundline_ingestion import CollectionIndexSnapshot


class PostgresCollectionLookupAdapter:
    """Implements CollectionLookupPort without coupling `ingestion` to `retrieval` ORM models."""

    def __init__(self, uow: UnitOfWorkPort) -> None:
        self._uow = uow

    async def get_collection_snapshot(
        self,
        ctx: AuthContext,
        collection_id: UUID,
    ) -> CollectionIndexSnapshot | None:
        """Return active IndexConfiguration & namespace for a collection under RLS."""
        async with self._uow.session(ctx) as session:
            row = (
                await session.execute(
                    text(
                        """
                        SELECT c.id AS collection_id,
                               c.active_index_config_id,
                               ic.vector_namespace
                        FROM collections c
                        JOIN index_configurations ic
                          ON ic.id = c.active_index_config_id
                         AND ic.tenant_id = c.tenant_id
                        WHERE c.id = :collection_id
                        """
                    ),
                    {"collection_id": str(collection_id)},
                )
            ).mappings().first()
        if row is None:
            return None
        return CollectionIndexSnapshot(
            collection_id=UUID(str(row["collection_id"])),
            active_index_config_id=UUID(str(row["active_index_config_id"])),
            vector_namespace=str(row["vector_namespace"]),
        )
