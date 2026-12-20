"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Settings
from .database import init_db, make_engine, make_session_factory
from .deps import get_db, validate_query_params
from .errors import ApiError, error_response
from .limits import BodyLimitMiddleware, RateLimitMiddleware
from .middleware import (
    AppRequestLogMiddleware,
    IdempotencyMiddleware,
    RequestContextMiddleware,
)
from .seed import seed_all
from .services.cache import build_cache

logger = logging.getLogger("easyhub")

STATUS_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    410: "GONE",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    428: "PRECONDITION_REQUIRED",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    503: "SERVICE_UNAVAILABLE",
}


def create_app(settings: Settings | None = None, *, seed: bool | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate()
    engine = make_engine(settings)
    session_factory = make_session_factory(engine)
    do_seed = settings.seed_on_start if seed is None else seed

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if settings.auto_create:
            init_db(engine)
        settings.storage_dir.mkdir(parents=True, exist_ok=True)
        try:
            from anyio import to_thread

            to_thread.current_default_thread_limiter().total_tokens = (
                settings.threadpool_tokens
            )
        except Exception:  # pragma: no cover - anyio always present with FastAPI
            logger.exception("could not resize anyio thread limiter")
        if do_seed:
            db = session_factory()
            try:
                seed_all(db, settings)
            finally:
                db.close()
        yield
        app.state.cache.close()
        engine.dispose()

    app = FastAPI(
        title="Easy Hub API",
        version="1.0.0",
        description=(
            "Easy Hub 员工端 /api/v1 后端。字段与错误码见《前端接口文档.md》；"
            "本地开发用 POST /api/v1/auth/dev-login 建立会话。"
        ),
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url="/docs",
        redoc_url=None,
        dependencies=[Depends(validate_query_params)],
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.cache = build_cache(settings)

    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(AppRequestLogMiddleware)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["ETag", "X-Request-Id", "Idempotency-Replayed", "X-Content-Sha256"],
    )

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return error_response(exc, request)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = []
        for error in exc.errors():
            location = [str(part) for part in error.get("loc", ()) if part not in {"body", "query", "path"}]
            fields.append(
                {
                    "path": ".".join(location) if location else "body",
                    "message": str(error.get("msg", "参数不合法")),
                }
            )
        return error_response(
            ApiError(422, "VALIDATION_ERROR", "请求参数不合法。", fields), request
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = STATUS_CODES.get(exc.status_code, "HTTP_ERROR")
        message = str(exc.detail) if exc.detail else "请求失败。"
        return error_response(ApiError(exc.status_code, code, message), request)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return error_response(
            ApiError(500, "INTERNAL_ERROR", "服务暂时不可用，请稍后重试。"), request
        )

    from .routers import (
        applications,
        approvals,
        audits,
        auth,
        dashboards,
        domains,
        downloads,
        mcp,
        me,
        org,
        publishing,
        rankings,
        roles,
        statistics,
        tools,
        usage,
    )

    for module in (
        auth,
        me,
        tools,
        downloads,
        domains,
        applications,
        org,
        roles,
        audits,
        publishing,
        approvals,
        dashboards,
        rankings,
        statistics,
        usage,
    ):
        app.include_router(module.router, prefix="/api/v1")
    app.include_router(applications.grants_router, prefix="/api/v1")
    app.include_router(applications.grant_requests_router, prefix="/api/v1")
    app.include_router(mcp.router)

    @app.get("/api/v1/health", tags=["meta"])
    def health():
        return {"status": "ok", "service": "easyhub-api", "version": "1.0.0"}

    @app.get("/api/v1/ready", tags=["meta"], include_in_schema=False)
    def ready(db=Depends(get_db)):
        try:
            db.execute(text("SELECT 1"))
        except Exception:  # noqa: BLE001 - readiness must never raise
            logger.exception("readiness check failed")
            return JSONResponse(
                status_code=503,
                content={
                    "status": "unavailable",
                    "service": "easyhub-api",
                    "database": "unavailable",
                    "request_id": "ready",
                },
            )
        return {
            "status": "ready",
            "service": "easyhub-api",
            "version": "1.0.0",
            "database": "ok",
            "cache": app.state.cache.status(),
        }

    return app


app = create_app()
