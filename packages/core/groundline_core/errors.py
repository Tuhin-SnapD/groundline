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


class ConfigurationError(GroundlineError):
    """Raised on invalid runtime or index/provider configuration."""

    status_code = 400
    error_code = "INVALID_CONFIG"
    title = "Bad Request"


class DependencyUnavailableError(GroundlineError):
    """Raised when a required backing service is unreachable."""

    status_code = 503
    error_code = "SERVICE_UNAVAILABLE"
    title = "Service Unavailable"
