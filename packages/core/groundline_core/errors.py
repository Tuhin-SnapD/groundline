"""Domain exception hierarchy and RFC 9457 Problem Details model."""

from pydantic import BaseModel


class ProblemDetail(BaseModel):
    """RFC 9457 Problem Details payload returned on API errors."""

    type: str
    title: str
    status: int
    detail: str
    instance: str | None = None
    error_code: str
    request_id: str | None = None
    trace_id: str | None = None


class GroundlineError(Exception):
    """Base error for all Groundline domain exceptions."""

    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"
    title: str = "Internal Server Error"

    def __init__(self, detail: str, *, error_code: str | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        if error_code is not None:
            self.error_code = error_code


class AuthenticationError(GroundlineError):
    """Raised when credentials are missing, invalid, or expired."""

    status_code = 401
    error_code = "AUTH_INVALID_CREDENTIAL"
    title = "Unauthorized"


class AuthorizationError(GroundlineError):
    """Raised when an authenticated principal lacks permission or tenant scope."""

    status_code = 403
    error_code = "AUTHZ_FORBIDDEN"
    title = "Forbidden"


class ResourceNotFoundError(GroundlineError):
    """Raised when a resource is missing or outside the caller's tenant scope."""

    status_code = 404
    error_code = "RESOURCE_NOT_FOUND"
    title = "Not Found"


class ConflictError(GroundlineError):
    """Raised on duplicate or conflicting resource state."""

    status_code = 409
    error_code = "CONFLICT"
    title = "Conflict"


class IdempotencyConflictError(ConflictError):
    """Raised when an Idempotency-Key is reused with a mismatched request payload."""

    error_code = "IDEMPOTENCY_CONFLICT"


class ConfigurationError(GroundlineError):
    """Raised on invalid runtime or index/provider configuration."""

    status_code = 400
    error_code = "INVALID_CONFIG"
    title = "Bad Request"


class DimensionMismatchError(ConfigurationError):
    """Raised when returned vector dimensions do not match IndexConfiguration."""

    error_code = "DIMENSION_MISMATCH"


class ValidationError(GroundlineError):
    """Raised on malformed API or domain input."""

    status_code = 400
    error_code = "VALIDATION_ERROR"
    title = "Bad Request"


class PayloadTooLargeError(GroundlineError):
    """Raised when an uploaded file exceeds tenant or platform byte limits."""

    status_code = 413
    error_code = "PAYLOAD_TOO_LARGE"
    title = "Payload Too Large"


class UnsupportedMediaTypeError(GroundlineError):
    """Raised when an uploaded file's MIME type or magic bytes fail validation."""

    status_code = 415
    error_code = "UNSUPPORTED_MEDIA_TYPE"
    title = "Unsupported Media Type"


class RateLimitError(GroundlineError):
    """Raised when tenant or API key request quotas are exceeded."""

    status_code = 429
    error_code = "RATE_LIMIT_EXCEEDED"
    title = "Too Many Requests"


class DependencyUnavailableError(GroundlineError):
    """Raised when a required backing service is unreachable."""

    status_code = 503
    error_code = "SERVICE_UNAVAILABLE"
    title = "Service Unavailable"


class VectorStoreUnavailableError(DependencyUnavailableError):
    """Raised when Qdrant or sparse index storage cannot be reached."""

    error_code = "VECTOR_STORE_UNAVAILABLE"
