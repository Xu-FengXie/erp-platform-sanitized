"""Small health probes and request timing, independent of source-file imports."""
from __future__ import annotations

import logging
import re
import time
import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_session

STARTED_AT = time.monotonic()
LOGGER = logging.getLogger("platform.requests")


def install_platform_health(app: FastAPI) -> None:
    app.state.platform_ready = False

    @app.get("/health/live", include_in_schema=False)
    async def live() -> dict[str, object]:
        return {"status": "ok", "uptime_seconds": round(time.monotonic() - STARTED_AT, 2)}

    @app.get("/health/ready", include_in_schema=False)
    def ready(request: Request, session: Session = Depends(get_session)) -> JSONResponse:
        if not request.app.state.platform_ready:
            return JSONResponse({"status": "initializing"}, status_code=503)
        try:
            session.execute(text("SELECT 1"))
        except Exception as error:
            LOGGER.warning("readiness database unavailable error_type=%s", type(error).__name__)
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    @app.middleware("http")
    async def trace_request(request: Request, call_next):
        incoming = request.headers.get("x-request-id", "")
        request_id = incoming if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", incoming) else uuid.uuid4().hex
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as error:
            route = request.scope.get("route")
            log_path = getattr(route, "path", request.url.path[:160])
            LOGGER.error("request failed request_id=%s method=%s path=%s error_type=%s", request_id, request.method, log_path, type(error).__name__)
            raise
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        route = request.scope.get("route")
        log_path = getattr(route, "path", request.url.path[:160])
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Response-Time-Ms"] = str(elapsed)
        if request.url.path.startswith("/health/"):
            response.headers["Cache-Control"] = "no-store"
        else:
            LOGGER.info("request_id=%s method=%s path=%s status=%s duration_ms=%s", request_id, request.method, log_path, response.status_code, elapsed)
        return response
