"""Loopback-hardened FastAPI application factory with CSRF/session enforcement and static UI serving."""

from __future__ import annotations

import hmac
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from forge_core import __version__
from forge_core.api.routes import router
from forge_core.config import resolve_web_dist_dir
from forge_core.errors import ForgeError, SecurityError
from forge_core.services import ForgeService

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _extract_hostname(raw_host: str) -> str:
    value = raw_host.strip()
    if not value:
        return ""
    target = value if "://" in value else f"http://{value}"
    parsed = urlsplit(target)
    return (parsed.hostname or "").lower().rstrip(".")


def _is_loopback_origin(origin: str) -> bool:
    parsed = urlsplit(origin.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    hostname = (parsed.hostname or "").lower().rstrip(".")
    return hostname in _LOOPBACK_HOSTS


def _is_allowed_client_and_host(request: Request) -> bool:
    client_host = (request.client.host if request.client else "").lower().rstrip(".")
    if client_host and client_host not in _LOOPBACK_HOSTS and client_host != "testclient":
        return False
    raw_host = request.headers.get("host", "")
    if not raw_host:
        return False
    hostname = _extract_hostname(raw_host)
    if hostname in _LOOPBACK_HOSTS:
        return True
    if hostname == "testserver" and client_host in ("", "testclient"):
        return True
    return False


def create_app(
    service: ForgeService | None = None,
    *,
    forge_home: Path | str | None = None,
    static_dist_dir: Path | str | None = None,
) -> FastAPI:
    """Create a configured FastAPI application bound to a ForgeService instance."""
    svc = service if service is not None else ForgeService(forge_home=forge_home)

    app = FastAPI(
        title="FORGE Local API",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.service = svc
    app.state.session_token = secrets.token_urlsafe(32)
    app.state.csrf_token = secrets.token_urlsafe(32)

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Forge-CSRF", "X-Forge-Session"],
    )

    @app.middleware("http")
    async def loopback_and_csrf_guard(request: Request, call_next: Any) -> Response:
        if not _is_allowed_client_and_host(request):
            err = SecurityError("FORGE API accepts requests only from loopback hosts.")
            return JSONResponse(status_code=err.status_code, content=err.to_dict())

        origin = request.headers.get("origin")
        if origin is not None and not _is_loopback_origin(origin):
            err = SecurityError(f"Rejected non-loopback Origin header: '{origin}'.")
            return JSONResponse(status_code=err.status_code, content=err.to_dict())

        if request.method in _STATE_CHANGING_METHODS:
            supplied_session = request.headers.get("x-forge-session", "")
            supplied_csrf = request.headers.get("x-forge-csrf", "")
            session_ok = bool(supplied_session) and hmac.compare_digest(
                supplied_session, app.state.session_token
            )
            csrf_ok = bool(supplied_csrf) and hmac.compare_digest(
                supplied_csrf, app.state.csrf_token
            )
            if not (session_ok and csrf_ok):
                err = SecurityError(
                    "Missing or invalid X-Forge-Session / X-Forge-CSRF token. "
                    "Fetch tokens via GET /api/v1/session/bootstrap."
                )
                return JSONResponse(status_code=err.status_code, content=err.to_dict())

        return await call_next(request)

    @app.exception_handler(ForgeError)
    async def forge_error_handler(_request: Request, exc: ForgeError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "FORGE_VALIDATION_ERROR",
                    "message": "Request validation failed.",
                    "details": {"errors": exc.errors()},
                }
            },
        )

    app.include_router(router)

    dist_dir = (
        Path(static_dist_dir).resolve()
        if static_dist_dir is not None
        else resolve_web_dist_dir(svc.repo_root)
    )
    if dist_dir is not None and dist_dir.is_dir() and (dist_dir / "index.html").is_file():
        index_html = dist_dir / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> Response:
            if full_path == "api" or full_path.startswith("api/"):
                return JSONResponse(
                    status_code=404,
                    content={
                        "error": {
                            "code": "FORGE_NOT_FOUND",
                            "message": f"Unknown API endpoint '/{full_path}'.",
                            "details": {},
                        }
                    },
                )
            if full_path and "\\" not in full_path and ".." not in Path(full_path).parts:
                candidate = (dist_dir / full_path).resolve()
                if candidate.is_relative_to(dist_dir) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(index_html)

    return app
