"""FastAPI application factory, lifespan wiring, and operational health endpoints."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from redis.asyncio import Redis

from apps.api.health import ReadinessResponse, run_readiness_checks
from groundline_core import (
    GroundlineError,
    ProblemDetail,
    Settings,
    configure_logging,
    configure_telemetry,
    create_app_engine,
    get_settings,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the Groundline FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(level=cfg.groundline_log_level, json_logs=cfg.groundline_log_json)
    configure_telemetry(
        service_name=cfg.otel_service_name,
        otlp_endpoint=cfg.otel_exporter_otlp_endpoint,
        enabled=cfg.otel_enabled,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_app_engine(cfg.database_url)
        redis_client = Redis.from_url(cfg.redis_url, decode_responses=True)
        app.state.settings = cfg
        app.state.db_engine = engine
        app.state.redis_client = redis_client
        try:
            yield
        finally:
            await redis_client.aclose()
            await engine.dispose()

    app = FastAPI(
        title="Groundline API",
        version="0.1.0",
        description="Enterprise RAG & Knowledge Intelligence Platform",
        lifespan=lifespan,
    )

    if cfg.otel_enabled:
        FastAPIInstrumentor.instrument_app(app)

    @app.middleware("http")
    async def correlation_id_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        request.state.request_id = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id, path=request.url.path)
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(GroundlineError)
    async def groundline_error_handler(request: Request, exc: GroundlineError) -> JSONResponse:
        span_ctx = trace.get_current_span().get_span_context()
        trace_id = format(span_ctx.trace_id, "032x") if span_ctx.is_valid else None
        problem = ProblemDetail(
            type=f"https://groundline.dev/errors/{exc.error_code.lower()}",
            title=exc.title,
            status=exc.status_code,
            detail=exc.detail,
            instance=request.url.path,
            error_code=exc.error_code,
            request_id=getattr(request.state, "request_id", None),
            trace_id=trace_id,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=problem.model_dump(),
            media_type="application/problem+json",
        )

    @app.get("/health/live", tags=["health"])
    async def health_live() -> dict[str, object]:
        return {"status": "alive", "checks": {}}

    @app.get("/health/ready", response_model=ReadinessResponse, tags=["health"])
    async def health_ready(request: Request) -> JSONResponse:
        result = await run_readiness_checks(
            engine=request.app.state.db_engine,
            redis_client=request.app.state.redis_client,
            settings=request.app.state.settings,
        )
        status_code = 200 if result.status == "ready" else 503
        return JSONResponse(status_code=status_code, content=result.model_dump())

    return app


app = create_app()
