"""Cross-cutting HTTP middleware: request IDs and idempotent writes."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .errors import ApiError, error_response
from .ids import new_request_id
from .models import (
    AppRequestLog,
    ApplicationDelegation,
    IdempotencyRecord,
    Person,
)
from .security import (
    application_from_key,
    application_key_from_headers,
    hash_token,
    resolve_session,
)
from .services import delegation
from .services.cache import invalidate_cache
from .timeutil import now_utc

logger = logging.getLogger("easyhub.request")

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
SKIP_PREFIXES = (
    "/api/v1/auth/",
    "/api/v1/usage-events",
)
PENDING_TAKEOVER_SECONDS = 120
PENDING_WAIT_ATTEMPTS = 40


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or new_request_id()
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        response.headers.setdefault("X-Request-Id", request_id)
        settings = request.app.state.settings
        if settings.log_requests:
            logger.info(
                json.dumps(
                    {
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code,
                        "duration_ms": round(
                            (time.perf_counter() - started) * 1000, 2
                        ),
                    },
                    ensure_ascii=False,
                )
            )
        return response


class AppRequestLogMiddleware(BaseHTTPMiddleware):
    """Record requests made with an application key.

    Session-based browser traffic is intentionally not logged here; this table
    is the source for the application workbench's request/success/P95 metrics.
    """

    async def dispatch(self, request: Request, call_next):
        key = application_key_from_headers(request.headers)
        if not key or not request.url.path.startswith("/api/v1") and request.url.path.rstrip("/") != "/mcp":
            return await call_next(request)
        factory = request.app.state.session_factory
        db = factory()
        try:
            app = application_from_key(db, key)
            app_id = app.id if app is not None else None
            org_id = app.org_id if app is not None else None
        finally:
            db.close()
        if app_id is None:
            return await call_next(request)
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = int((time.perf_counter() - started) * 1000)
        is_mcp = request.url.path.rstrip("/") == "/mcp"
        # MCP transport errors and business errors are different: an HTTP 200
        # JSON-RPC result with isError must not count as a successful business
        # response for application metrics.
        business_error = response.headers.get("X-MCP-Business-Error") == "1"
        db = factory()
        try:
            person_id = (
                delegation.verified_person_id(
                    db,
                    app=app,
                    headers=request.headers,
                    settings=request.app.state.settings,
                )
                if app is not None
                else None
            )
            db.add(
                AppRequestLog(
                    org_id=org_id,
                    app_id=app_id,
                    method=request.method,
                    path=request.url.path[:400],
                    channel="MCP" if is_mcp else "REST",
                    status_code=response.status_code,
                    success=response.status_code < 400 and not business_error,
                    duration_ms=duration_ms,
                    person_id=person_id,
                )
            )
            db.commit()
            invalidate_cache(request.app)
        except Exception:  # noqa: BLE001 - logging must never break the request
            db.rollback()
            logger.exception("failed to persist application request log")
        finally:
            db.close()
        return response


class IdempotencyMiddleware(BaseHTTPMiddleware):
    """Require, serialize and replay ``Idempotency-Key`` on writes.

    A PENDING row is inserted before the route runs. Two concurrent requests
    with the same key therefore cannot both execute: the loser waits for the
    winner's stored response (or receives ``IDEMPOTENCY_IN_PROGRESS`` after a
    short wait). Crashed pending rows are taken over after a timeout.
    """

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if (
            request.method not in MUTATING
            or not path.startswith("/api/v1")
            or path.startswith(SKIP_PREFIXES)
        ):
            if request.method in MUTATING and path.startswith("/api/v1"):
                invalidate_cache(request.app)
            return await call_next(request)

        key = request.headers.get("Idempotency-Key")
        if not key:
            return error_response(
                ApiError(
                    400,
                    "IDEMPOTENCY_KEY_REQUIRED",
                    "写操作必须携带 Idempotency-Key，且每次用户操作生成新值。",
                ),
                request,
            )

        settings = request.app.state.settings
        factory = request.app.state.session_factory
        db = factory()
        try:
            principal = self._principal(request, db, settings)
            if principal is None:
                if application_key_from_headers(request.headers):
                    return await call_next(request)
                return error_response(
                    ApiError(401, "UNAUTHENTICATED", "登录已失效，请重新登录。"),
                    request,
                )
        finally:
            db.close()

        body = await request.body()
        assignment_id = (request.headers.get("X-Assignment-Id") or "").strip()
        request_context = (
            assignment_id.encode("utf-8")
            + b"\n"
            + request.url.query.encode("utf-8")
            + b"\n"
            + body
        )
        body_hash = sha256(request_context).hexdigest()
        snapshot = self._snapshot(factory, key, principal)
        if snapshot is not None:
            resolved = await self._existing_response(
                request,
                snapshot,
                factory,
                key,
                principal,
                request.method,
                path,
                body_hash,
                settings,
            )
            if resolved is not None:
                return resolved

        if not self._claim(factory, key, principal, request.method, path, body_hash):
            snapshot = self._snapshot(factory, key, principal)
            if snapshot is not None:
                resolved = await self._existing_response(
                    request,
                    snapshot,
                    factory,
                    key,
                    principal,
                    request.method,
                    path,
                    body_hash,
                    settings,
                )
                if resolved is not None:
                    return resolved
            return error_response(
                ApiError(
                    409,
                    "IDEMPOTENCY_IN_PROGRESS",
                    "相同幂等键的请求正在处理中，请稍后重试。",
                ),
                request,
            )

        try:
            response = await call_next(request)
        except Exception:
            self._delete(factory, key, principal)
            raise

        if response.status_code >= 500:
            self._delete(factory, key, principal)
            return response
        invalidate_cache(request.app)

        content_type = response.headers.get("content-type", "")
        stored_headers = {
            name: value
            for name, value in response.headers.items()
            if name.lower() in {"etag", "location"}
        }
        if content_type.startswith("application/json"):
            body_bytes = b"".join([chunk async for chunk in response.body_iterator])
            try:
                payload = json.loads(body_bytes) if body_bytes else {}
            except json.JSONDecodeError:
                payload = None
            redact_fields = tuple(
                getattr(request.state, "idempotency_redact_fields", ()) or ()
            )
            if isinstance(payload, dict) and redact_fields:
                payload = dict(payload)
                for field in redact_fields:
                    payload.pop(field, None)
                payload["_secret_delivered_once"] = True
            if payload is not None:
                self._finish(
                    factory,
                    key,
                    principal,
                    response.status_code,
                    "application/json",
                    payload,
                    stored_headers,
                )
            headers = {
                name: value
                for name, value in response.headers.items()
                if name.lower()
                not in {"content-length", "content-type", "transfer-encoding"}
            }
            headers["Idempotency-Replayed"] = "false"
            return Response(
                content=body_bytes,
                status_code=response.status_code,
                headers=headers,
                media_type="application/json",
            )

        self._finish(
            factory,
            key,
            principal,
            response.status_code,
            content_type,
            {},
            stored_headers,
        )
        response.headers["Idempotency-Replayed"] = "false"
        return response

    # --- helpers -------------------------------------------------------

    @staticmethod
    def _snapshot(factory, key: str, person_id: str) -> dict | None:
        db = factory()
        try:
            row = db.get(IdempotencyRecord, (key, person_id))
            if row is None:
                return None
            return {
                "method": row.method,
                "path": row.path,
                "body_hash": row.body_hash,
                "state": row.state,
                "status_code": row.status_code,
                "content_type": row.content_type,
                "response_body": row.response_body or {},
                "response_headers": row.response_headers or {},
                "created_at": row.created_at,
            }
        finally:
            db.close()

    @staticmethod
    def _claim(
        factory,
        key: str,
        person_id: str,
        method: str,
        path: str,
        body_hash: str,
    ) -> bool:
        db = factory()
        try:
            db.add(
                IdempotencyRecord(
                    key=key,
                    person_id=person_id,
                    method=method,
                    path=path,
                    body_hash=body_hash,
                    state="PENDING",
                    status_code=0,
                    content_type="",
                    response_body={},
                    response_headers={},
                )
            )
            db.commit()
            return True
        except IntegrityError:
            db.rollback()
            return False
        finally:
            db.close()

    @staticmethod
    def _finish(
        factory,
        key: str,
        person_id: str,
        status_code: int,
        content_type: str,
        payload: dict,
        headers: dict,
    ) -> None:
        db = factory()
        try:
            row = db.get(IdempotencyRecord, (key, person_id))
            if row is None:
                row = IdempotencyRecord(
                    key=key,
                    person_id=person_id,
                    method="",
                    path="",
                    body_hash="",
                )
                db.add(row)
            row.state = "DONE"
            row.status_code = status_code
            row.content_type = content_type or ""
            row.response_body = payload
            row.response_headers = headers
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _delete(factory, key: str, person_id: str) -> None:
        db = factory()
        try:
            row = db.get(IdempotencyRecord, (key, person_id))
            if row is not None:
                db.delete(row)
                db.commit()
        finally:
            db.close()

    async def _existing_response(
        self,
        request: Request,
        snapshot: dict,
        factory,
        key: str,
        person_id: str,
        method: str,
        path: str,
        body_hash: str,
        settings,
    ):
        created = snapshot["created_at"]
        expires = created + timedelta(hours=settings.idempotency_ttl_hours)
        if expires <= now_utc():
            self._delete(factory, key, person_id)
            return None
        if (
            snapshot["method"] != method
            or snapshot["path"] != path
            or snapshot["body_hash"] != body_hash
        ):
            return error_response(
                ApiError(
                    409,
                    "IDEMPOTENCY_KEY_REUSED",
                    "该幂等键已用于不同内容的请求，请为新的用户操作生成新键。",
                ),
                request,
            )
        if snapshot["state"] == "DONE":
            return self._replay(snapshot, request)

        # PENDING: wait briefly for the winner to finish.
        for _ in range(PENDING_WAIT_ATTEMPTS):
            await asyncio.sleep(0.05)
            current = self._snapshot(factory, key, person_id)
            if current is None:
                return None
            if current["state"] == "DONE":
                return self._replay(current, request)
            if (now_utc() - current["created_at"]).total_seconds() > PENDING_TAKEOVER_SECONDS:
                self._delete(factory, key, person_id)
                return None
        return error_response(
            ApiError(
                409,
                "IDEMPOTENCY_IN_PROGRESS",
                "相同幂等键的请求正在处理中，请稍后重试。",
            ),
            request,
        )

    @staticmethod
    def _replay(snapshot: dict, request: Request) -> Response:
        if (snapshot.get("response_body") or {}).get("_secret_delivered_once"):
            return error_response(
                ApiError(
                    409,
                    "IDEMPOTENCY_SECRET_NOT_REPLAYED",
                    "一次性凭据仅在首次响应返回；如需重新签发，请使用新的幂等键。",
                ),
                request,
            )
        headers = dict(snapshot.get("response_headers") or {})
        headers["Idempotency-Replayed"] = "true"
        status = snapshot.get("status_code") or 200
        if status == 204 or not (snapshot.get("content_type") or "").startswith(
            "application/json"
        ):
            return Response(status_code=status, headers=headers)
        return JSONResponse(
            content=snapshot.get("response_body") or {},
            status_code=status,
            headers=headers,
        )

    @staticmethod
    def _principal(request: Request, db, settings) -> str | None:
        app_key = application_key_from_headers(request.headers)
        if app_key:
            app = application_from_key(db, app_key)
            if app is not None:
                token = (request.headers.get("X-Delegation-Token") or "").strip()
                legacy_person = (
                    request.headers.get("X-Delegated-Person") or ""
                ).strip()
                if token:
                    row = db.scalars(
                        select(ApplicationDelegation).where(
                            ApplicationDelegation.org_id == app.org_id,
                            ApplicationDelegation.app_id == app.id,
                            ApplicationDelegation.token_hash == hash_token(token),
                        )
                    ).first()
                    identity = (
                        f"delegation:{row.id}"
                        if row is not None
                        else f"token:{hash_token(token)}"
                    )
                elif legacy_person:
                    identity = f"legacy:{legacy_person}"
                else:
                    return app.id
                # Idempotency records are capped at 40 characters. Binding the
                # application, credential identity and raw claim digest keeps
                # different delegated users isolated without storing a token.
                digest = sha256(
                    f"{app.id}\n{identity}".encode("utf-8")
                ).hexdigest()[:32]
                return f"app:{digest}"
        person = resolve_session(db, request.cookies.get(settings.cookie_name), settings)
        if person is not None:
            return person.id
        if settings.dev_mode:
            dev_person = request.headers.get("X-Dev-Person")
            if dev_person:
                person = db.get(Person, dev_person)
                return person.id if person is not None else None
        return None
