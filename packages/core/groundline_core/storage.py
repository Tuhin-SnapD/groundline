"""S3-compatible object storage adapter implementing ObjectStoragePort (`ADR-006`)."""

import asyncio
from typing import Any

import boto3
from botocore.client import BaseClient
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from groundline_core.config import Settings
from groundline_core.errors import DependencyUnavailableError, ResourceNotFoundError


class S3ObjectStorage:
    """Async wrapper over S3/RustFS boto3 client using server-generated keys."""

    def __init__(self, settings: Settings) -> None:
        self._bucket = settings.s3_bucket
        self._client: BaseClient = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key,
            region_name=settings.s3_region,
            use_ssl=settings.s3_use_ssl,
            config=BotoConfig(
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=10,
                retries={"max_attempts": 2},
            ),
        )

    async def put_object(self, key: str, data: bytes, *, content_type: str) -> None:
        """Upload raw document bytes under tenant-prefixed key."""
        def _put() -> None:
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
            )

        try:
            await asyncio.to_thread(_put)
        except Exception as exc:
            raise DependencyUnavailableError(
                f"Object storage write failed: {type(exc).__name__}"
            ) from exc

    async def get_object_bytes(self, key: str) -> bytes:
        """Download object bytes by key."""
        def _get() -> bytes:
            resp: dict[str, Any] = self._client.get_object(Bucket=self._bucket, Key=key)
            body = resp["Body"]
            raw: bytes = body.read()
            return raw

        try:
            return await asyncio.to_thread(_get)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404", "NotFound"}:
                raise ResourceNotFoundError("Stored document blob was not found.") from exc
            raise DependencyUnavailableError(
                f"Object storage read failed: {code or type(exc).__name__}"
            ) from exc
        except Exception as exc:
            raise DependencyUnavailableError(
                f"Object storage read failed: {type(exc).__name__}"
            ) from exc

    async def delete_object(self, key: str) -> None:
        """Idempotently delete object (treats missing keys as deleted)."""
        def _delete() -> None:
            self._client.delete_object(Bucket=self._bucket, Key=key)

        try:
            await asyncio.to_thread(_delete)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404", "NotFound"}:
                return
            raise DependencyUnavailableError(
                f"Object storage delete failed: {code or type(exc).__name__}"
            ) from exc
        except Exception as exc:
            raise DependencyUnavailableError(
                f"Object storage delete failed: {type(exc).__name__}"
            ) from exc

    async def head_object(self, key: str) -> bool:
        """Check object existence without downloading payload."""
        def _head() -> bool:
            try:
                self._client.head_object(Bucket=self._bucket, Key=key)
                return True
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                if code in {"404", "NoSuchKey", "NotFound"}:
                    return False
                raise

        try:
            return await asyncio.to_thread(_head)
        except Exception as exc:
            raise DependencyUnavailableError(
                f"Object storage head check failed: {type(exc).__name__}"
            ) from exc
