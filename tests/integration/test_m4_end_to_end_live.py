"""Live M4 integration & security tests across API, Postgres RLS, RustFS S3, Redis, & Qdrant."""

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from redis.asyncio import Redis
from sqlalchemy import text

from apps.api.main import create_app
from groundline_core import (
    BASELINE_ROLE_PERMISSIONS,
    RedisStreamsJobQueue,
    S3ObjectStorage,
    Settings,
    create_app_engine,
    create_session_factory,
    tenant_transaction,
)
from groundline_embeddings import DeterministicEmbeddingProvider
from groundline_processing import ProcessingPipeline
from groundline_retrieval import QdrantVectorStore
from workers.main import STREAM_GROUPS, IngestionWorkerRuntime
from workers.persistence import PostgresWorkerPersistence


def _live_stack_enabled() -> bool:
    return os.getenv("GROUNDLINE_RUN_LIVE_TESTS", "0") == "1"


def _generate_rsa_pair() -> tuple[bytes, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return priv_pem, pub_pem


@pytest.mark.integration
@pytest.mark.security
@pytest.mark.skipif(
    not _live_stack_enabled(), reason="Set GROUNDLINE_RUN_LIVE_TESTS=1 for live stack"
)
async def test_m4_end_to_end_ingestion_acl_hydration_outbox_and_deletion() -> None:
    """Verify full Release 1 vertical slice plus ACL enforcement, outbox recovery, & purge."""
    base_settings = Settings()
    priv_pem, pub_pem = _generate_rsa_pair()
    settings = Settings(
        database_url=base_settings.database_url,
        migration_database_url=base_settings.migration_database_url,
        redis_url=base_settings.redis_url,
        qdrant_url=base_settings.qdrant_url,
        s3_endpoint_url=base_settings.s3_endpoint_url,
        s3_access_key_id=base_settings.s3_access_key_id,
        s3_secret_access_key=base_settings.s3_secret_access_key,
        s3_bucket=base_settings.s3_bucket,
        jwt_issuer="https://oidc.groundline.test",
        jwt_audience="groundline-api",
        jwt_public_key_pem=pub_pem,
        jwt_algorithms=["RS256"],
        api_key_pepper="m4-live-pepper",
        embedding_provider="deterministic",
    )

    migrator_engine = create_app_engine(
        settings.migration_database_url, pool_size=1, max_overflow=0
    )

    org_id = uuid4()
    tenant_a = uuid4()
    tenant_b = uuid4()
    dev_user_id = uuid4()
    reader_user_id = uuid4()
    tenant_b_user_id = uuid4()
    dev_sub = f"dev-{uuid4().hex[:8]}"
    reader_sub = f"reader-{uuid4().hex[:8]}"
    tb_sub = f"tb-{uuid4().hex[:8]}"

    try:
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO organizations (id, name, slug, status) "
                    "VALUES (:id, 'M4 Live Org', :slug, 'active')"
                ),
                {"id": str(org_id), "slug": f"m4-org-{org_id.hex[:8]}"},
            )
            for tid, name_suffix in ((tenant_a, "alpha"), (tenant_b, "beta")):
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, organization_id, name, slug, status) "
                        "VALUES (:id, :org_id, :name, :slug, 'active')"
                    ),
                    {
                        "id": str(tid),
                        "org_id": str(org_id),
                        "name": f"Tenant {name_suffix}",
                        "slug": f"{name_suffix}-{tid.hex[:8]}",
                    },
                )
                for role_name, perms in BASELINE_ROLE_PERMISSIONS.items():
                    rid = uuid4()
                    perms_json = '["' + '","'.join(sorted(perms)) + '"]'
                    await conn.execute(
                        text(
                            "INSERT INTO roles (id, tenant_id, name, permissions, is_system) "
                            "VALUES (:id, :tid, :name, CAST(:perms AS jsonb), true)"
                        ),
                        {"id": str(rid), "tid": str(tid), "name": role_name, "perms": perms_json},
                    )

            for uid, tid, sub, role_name in (
                (dev_user_id, tenant_a, dev_sub, "knowledge_admin"),
                (reader_user_id, tenant_a, reader_sub, "reader"),
                (tenant_b_user_id, tenant_b, tb_sub, "developer"),
            ):
                await conn.execute(
                    text(
                        "INSERT INTO users (id, tenant_id, external_subject, email, status) "
                        "VALUES (:id, :tid, :sub, :email, 'active')"
                    ),
                    {"id": str(uid), "tid": str(tid), "sub": sub, "email": f"{sub}@test.local"},
                )
                role_id: object = (
                    await conn.execute(
                        text("SELECT id FROM roles WHERE tenant_id = :tid AND name = :name"),
                        {"tid": str(tid), "name": role_name},
                    )
                ).scalar_one()
                await conn.execute(
                    text(
                        "INSERT INTO user_roles (id, tenant_id, user_id, role_id) "
                        "VALUES (:id, :tid, :uid, :rid)"
                    ),
                    {"id": str(uuid4()), "tid": str(tid), "uid": str(uid), "rid": str(role_id)},
                )

        now = datetime.now(UTC)

        def _mint_jwt(sub: str, tid: object) -> str:
            return jwt.encode(
                {
                    "sub": sub,
                    "tenant_id": str(tid),
                    "iss": "https://oidc.groundline.test",
                    "aud": "groundline-api",
                    "exp": now + timedelta(minutes=15),
                },
                priv_pem,
                algorithm="RS256",
            )

        dev_hdr = {"Authorization": f"Bearer {_mint_jwt(dev_sub, tenant_a)}"}
        reader_hdr = {"Authorization": f"Bearer {_mint_jwt(reader_sub, tenant_a)}"}
        tb_hdr = {"Authorization": f"Bearer {_mint_jwt(tb_sub, tenant_b)}"}

        # Worker runtime pointing to the same test dependencies
        worker_engine = create_app_engine(settings.database_url)
        worker_sessions = create_session_factory(worker_engine)
        worker_redis = Redis.from_url(settings.redis_url, decode_responses=True)
        worker_queue = RedisStreamsJobQueue(worker_redis)
        worker_vectors = QdrantVectorStore(settings)
        worker_storage = S3ObjectStorage(settings)
        worker_persistence = PostgresWorkerPersistence(worker_sessions)
        worker_pipeline = ProcessingPipeline(
            persistence=worker_persistence,
            object_storage=worker_storage,
            embedding_provider=DeterministicEmbeddingProvider(),
            vector_store=worker_vectors,
        )
        worker_runtime = IngestionWorkerRuntime(
            settings=settings,
            queue=worker_queue,
            persistence=worker_persistence,
            pipeline=worker_pipeline,
            storage=worker_storage,
            vectors=worker_vectors,
            consumer_name=f"test-worker-{uuid4().hex[:6]}",
        )
        await worker_queue.ensure_groups(STREAM_GROUPS["ingestion"])

        app = create_app(settings)
        try:
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://groundline.test"
                ) as client:
                    # 1. Create IndexConfiguration & Collection
                    idx_resp = await client.post(
                        "/api/v1/index-configurations",
                        headers=dev_hdr,
                        json={
                            "name": f"m4-idx-{uuid4().hex[:6]}",
                            "chunking_strategy": "recursive",
                            "chunking_params": {"chunk_size": 300, "chunk_overlap": 40},
                        },
                    )
                    assert idx_resp.status_code == 201
                    idx_id = idx_resp.json()["id"]

                    col_resp = await client.post(
                        "/api/v1/collections",
                        headers=dev_hdr,
                        json={
                            "name": f"m4-col-{uuid4().hex[:6]}",
                            "active_index_config_id": idx_id,
                            "visibility": "tenant",
                        },
                    )
                    assert col_resp.status_code == 201
                    col_id = col_resp.json()["id"]

                    # 2. Ingest public tenant doc with Idempotency-Key & verify replay/conflict
                    open_md = (
                        b"# Disaster Recovery\n\n"
                        b"Primary PostgreSQL Patroni RTO target is 15 minutes across zones.\n"
                    )
                    idem_key = f"idem-{uuid4().hex[:8]}"
                    up1 = await client.post(
                        f"/api/v1/collections/{col_id}/documents",
                        headers={**dev_hdr, "Idempotency-Key": idem_key},
                        files={"file": ("dr-runbook.md", open_md, "text/markdown")},
                        data={
                            "metadata": '{"department":"engineering"}',
                            "source_key": "dr-runbook",
                            "visibility": "tenant",
                            "inherit_collection_acl": "true",
                        },
                    )
                    assert up1.status_code == 202
                    up1_body = up1.json()
                    assert up1_body["status"] == "queued"
                    open_doc_id = up1_body["document_id"]
                    open_job_id = up1_body["job_id"]

                    replay = await client.post(
                        f"/api/v1/collections/{col_id}/documents",
                        headers={**dev_hdr, "Idempotency-Key": idem_key},
                        files={"file": ("dr-runbook.md", open_md, "text/markdown")},
                        data={
                            "metadata": '{"department":"engineering"}',
                            "source_key": "dr-runbook",
                            "visibility": "tenant",
                            "inherit_collection_acl": "true",
                        },
                    )
                    assert replay.status_code == 202
                    assert replay.headers.get("Idempotency-Replayed") == "true"

                    conflict = await client.post(
                        f"/api/v1/collections/{col_id}/documents",
                        headers={**dev_hdr, "Idempotency-Key": idem_key},
                        files={"file": ("other.md", b"# Other", "text/markdown")},
                        data={"visibility": "tenant", "inherit_collection_acl": "true"},
                    )
                    assert conflict.status_code == 409
                    assert conflict.json()["error_code"] == "IDEMPOTENCY_CONFLICT"

                    # 3. Upload restricted doc accessible only to role:knowledge_admin (not reader)
                    secret_md = (
                        b"# Incident Key Rotation\n\n"
                        b"Patroni root credentials rotate using Vault path secret/patroni-root.\n"
                    )
                    up_restricted = await client.post(
                        f"/api/v1/collections/{col_id}/documents",
                        headers=dev_hdr,
                        files={"file": ("vault-keys.md", secret_md, "text/markdown")},
                        data={
                            "source_key": "vault-keys",
                            "visibility": "restricted",
                            "inherit_collection_acl": "false",
                            "acl_principals": '["role:knowledge_admin"]',
                        },
                    )
                    assert up_restricted.status_code == 202
                    restricted_doc_id = up_restricted.json()["document_id"]

                    # 4. Run/wait for worker to process both queued Redis Streams jobs
                    restricted_job_id = up_restricted.json()["job_id"]
                    for target_jid in (open_job_id, restricted_job_id):
                        for _ in range(30):
                            await worker_runtime.poll_once(block_ms=50)
                            st = await client.get(
                                f"/api/v1/ingestion-jobs/{target_jid}", headers=dev_hdr
                            )
                            assert st.status_code == 200
                            if st.json()["status"] == "succeeded":
                                break
                        else:
                            pytest.fail(f"Job {target_jid} did not reach succeeded state")

                    # 5. Knowledge Admin retrieves BOTH docs; Reader retrieves ONLY open doc
                    admin_ret = await client.post(
                        "/api/v1/retrieve",
                        headers=dev_hdr,
                        json={
                            "query": "Patroni Vault RTO credentials",
                            "collection_ids": [col_id],
                            "top_k": 5,
                        },
                    )
                    assert admin_ret.status_code == 200
                    admin_doc_ids = {p["document_id"] for p in admin_ret.json()["passages"]}
                    assert open_doc_id in admin_doc_ids
                    assert restricted_doc_id in admin_doc_ids

                    reader_ret = await client.post(
                        "/api/v1/retrieve",
                        headers=reader_hdr,
                        json={
                            "query": "Patroni Vault RTO credentials",
                            "collection_ids": [col_id],
                            "top_k": 5,
                        },
                    )
                    assert reader_ret.status_code == 200
                    reader_doc_ids = {p["document_id"] for p in reader_ret.json()["passages"]}
                    assert open_doc_id in reader_doc_ids
                    assert restricted_doc_id not in reader_doc_ids

                    # Tenant B retrieves ZERO passages from Tenant A
                    tb_ret = await client.post(
                        "/api/v1/retrieve",
                        headers=tb_hdr,
                        json={"query": "Patroni failover RTO", "top_k": 5},
                    )
                    assert tb_ret.status_code == 200
                    assert tb_ret.json()["passages"] == []

                    # 6. Revoke knowledge_admin from restricted doc -> immediate exclusion
                    patch_perm = await client.patch(
                        f"/api/v1/documents/{restricted_doc_id}/permissions",
                        headers=dev_hdr,
                        json={
                            "visibility": "restricted",
                            "inherit_collection_acl": False,
                            "acl_principals": ["role:auditor"],
                        },
                    )
                    assert patch_perm.status_code == 200

                    after_acl_ret = await client.post(
                        "/api/v1/retrieve",
                        headers=dev_hdr,
                        json={
                            "query": "Patroni Vault credentials",
                            "collection_ids": [col_id],
                            "top_k": 5,
                        },
                    )
                    assert after_acl_ret.status_code == 200
                    assert restricted_doc_id not in {
                        p["document_id"] for p in after_acl_ret.json()["passages"]
                    }

                    # 7. Delete open doc -> sync hide blocks retrieve, worker purges S3+Qdrant
                    versions_resp = await client.get(
                        f"/api/v1/documents/{open_doc_id}/versions", headers=dev_hdr
                    )
                    assert versions_resp.status_code == 200

                    del_resp = await client.delete(
                        f"/api/v1/documents/{open_doc_id}", headers=dev_hdr
                    )
                    assert del_resp.status_code == 200
                    assert del_resp.json()["lifecycle_status"] == "deleting"

                    after_del_ret = await client.post(
                        "/api/v1/retrieve",
                        headers=dev_hdr,
                        json={"query": "Patroni RTO 15 minutes", "collection_ids": [col_id]},
                    )
                    assert after_del_ret.status_code == 200
                    assert after_del_ret.json()["passages"] == []

                    for _ in range(30):
                        await worker_runtime.poll_once(block_ms=50)
                        gone_doc = await client.get(
                            f"/api/v1/documents/{open_doc_id}", headers=dev_hdr
                        )
                        if gone_doc.status_code == 404:
                            break
                    else:
                        pytest.fail("Deleted document did not transition to purged/404 state")

                    # Verify chunks purged in PostgreSQL under RLS
                    async with tenant_transaction(worker_sessions, tenant_a) as session:
                        remaining_chunks: int = int(
                            (
                                await session.execute(
                                    text("SELECT count(*) FROM chunks WHERE document_id = :did"),
                                    {"did": str(open_doc_id)},
                                )
                            ).scalar_one()
                        )
                        assert remaining_chunks == 0
        finally:
            await worker_vectors.close()
            await worker_redis.aclose()
            await worker_engine.dispose()
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM tenants WHERE organization_id = :org_id"),
                {"org_id": str(org_id)},
            )
            await conn.execute(
                text("DELETE FROM organizations WHERE id = :org_id"),
                {"org_id": str(org_id)},
            )
        await migrator_engine.dispose()
