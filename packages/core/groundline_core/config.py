"""Application settings loaded from environment variables."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime configuration for Groundline API and workers."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    groundline_env: str = "development"
    groundline_log_level: str = "INFO"
    groundline_log_json: bool = True
    groundline_api_host: str = "127.0.0.1"
    groundline_api_port: int = 8000

    # PostgreSQL (runtime role must be non-superuser, NOBYPASSRLS)
    database_url: str = Field(
        default="postgresql+asyncpg://groundline_app@localhost:5432/groundline"
    )
    migration_database_url: str = Field(
        default="postgresql+asyncpg://groundline_migrator@localhost:5432/groundline"
    )

    # Qdrant
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str | None = None
    qdrant_default_collection: str = "chunks_1536_cosine"
    qdrant_vector_dimensions: int = 1536

    # Redis & Worker Streams
    redis_url: str = "redis://localhost:6379/0"
    worker_claim_idle_ms: int = 60_000
    worker_max_attempts: int = 5

    # Object storage (S3 / RustFS / MinIO-compatible)
    s3_endpoint_url: str = "http://localhost:9000"
    s3_region: str = "us-east-1"
    s3_bucket: str = "groundline-documents"
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_use_ssl: bool = False

    # Ingestion & Upload Guardrails
    max_upload_bytes: int = 50 * 1024 * 1024
    max_docx_uncompressed_bytes: int = 100 * 1024 * 1024
    max_pdf_pages: int = 2000

    # Embedding provider configuration
    embedding_provider: str = "deterministic"
    embedding_api_base: str | None = None
    embedding_api_key: str | None = None
    embedding_default_model: str = "deterministic-1536"

    # OpenTelemetry
    otel_service_name: str = "groundline-api"
    otel_exporter_otlp_endpoint: str | None = None
    otel_enabled: bool = False

    # Auth & Security (RAG-SEC-001)
    jwt_issuer: str = "https://groundline.local"
    jwt_audience: str = "groundline-api"
    jwt_public_key_pem: str | None = None
    jwt_jwks_url: str | None = None
    jwt_algorithms: list[str] = Field(default_factory=lambda: ["RS256", "ES256"])
    api_key_pepper: str = ""
    auth_cache_ttl_seconds: int = 45
    audit_retention_days: int = 365


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime settings instance."""
    return Settings()
