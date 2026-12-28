"""Idempotent S3-compatible bucket bootstrapper using boto3 (ADR-006)."""

import sys

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from groundline_core import configure_logging, get_logger, get_settings


def init_s3_bucket() -> None:
    """Create the configured private S3 bucket if it does not already exist."""
    settings = get_settings()
    configure_logging(level=settings.groundline_log_level, json_logs=settings.groundline_log_json)
    logger = get_logger(__name__)

    client = boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key_id,
        aws_secret_access_key=settings.s3_secret_access_key,
        region_name=settings.s3_region,
        use_ssl=settings.s3_use_ssl,
        config=BotoConfig(connect_timeout=5, read_timeout=5, retries={"max_attempts": 2}),
    )

    bucket = settings.s3_bucket
    try:
        client.head_bucket(Bucket=bucket)
        logger.info("s3_bucket_exists", bucket=bucket)
    except ClientError:
        client.create_bucket(Bucket=bucket)
        logger.info("s3_bucket_created", bucket=bucket)


if __name__ == "__main__":
    try:
        init_s3_bucket()
    except Exception as exc:
        print(f"S3 bucket bootstrap failed: {exc}", file=sys.stderr)
        sys.exit(1)
