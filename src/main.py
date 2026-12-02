"""FastAPI application entry point for Data Portal."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from src.config import BASE_DIR, get_allowed_origins, get_environment
from src.db import get_connection
from src.routers import admin, auth_router, brand, health, portal
from src.services.admin_audit import normalize_correlation_id

_SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"x-xss-protection", b"0"),
    (
        b"content-security-policy",
        b"default-src 'self'; script-src 'self'; "
        b"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        b"font-src 'self' https://fonts.gstatic.com data:; "
        b"img-src 'self' data: https:; connect-src 'self'; "
        b"object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
    ),
    (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
]


class SecurityHeadersMiddleware:
    """ASGI middleware injecting baseline security headers into every HTTP response."""

    def __init__(self, app) -> None:
        """Store the wrapped ASGI application."""
        self._app = app

    async def __call__(self, scope, receive, send) -> None:
        """Intercept HTTP response start messages to append ``_SECURITY_HEADERS`` and ``X-Correlation-ID``."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        path = scope.get("path", "")
        correlation_id: str | None = None
        if path.startswith("/api/v1/admin"):
            raw_cid = None
            for k, v in scope.get("headers", []):
                if k.lower() == b"x-correlation-id":
                    raw_cid = v.decode("latin-1")
                    break
            correlation_id = normalize_correlation_id(raw_cid)
            scope.setdefault("state", {})["correlation_id"] = correlation_id

        async def _patched_send(message) -> None:
            """Append ``_SECURITY_HEADERS`` (and dynamic HSTS in prod) to HTTP responses."""
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing_names = {k.lower() for k, _ in headers}
                for hdr_name, hdr_val in _SECURITY_HEADERS:
                    if hdr_name.lower() not in existing_names:
                        headers.append((hdr_name, hdr_val))
                        existing_names.add(hdr_name.lower())
                if correlation_id and b"x-correlation-id" not in existing_names:
                    headers.append((b"x-correlation-id", correlation_id.encode("ascii")))
                # Evaluate dynamically so runtime env overrides take effect immediately.
                if get_environment() == "production" and b"strict-transport-security" not in existing_names:
                    headers.append(
                        (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
                    )
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, receive, _patched_send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize and seed the DuckDB connection during FastAPI startup."""
    from src.platform_auth import browser_auth

    browser_auth()
    get_connection()
    yield


app = FastAPI(
    title="Data Portal",
    description=(
        "Editorial front-door portal for Power BI workspaces, dashboards, and "
        "the Databricks Business Data Dictionary."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(SecurityHeadersMiddleware)
_allowed_origins = get_allowed_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=bool(_allowed_origins) and "*" not in _allowed_origins,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "X-Simulate-Groups",
        "X-CSRF-Token",
        "X-Correlation-ID",
        "X-Target-Environment",
        "Idempotency-Key",
    ],
)

app.include_router(health.router)
app.include_router(auth_router.router)
app.include_router(brand.router)
app.include_router(portal.router)
app.include_router(admin.router)

FRONTEND_DIST = BASE_DIR / "frontend" / "dist"
FRONTEND_PUBLIC = BASE_DIR / "frontend" / "public"


@app.get("/colors_and_type.css", include_in_schema=False)
async def serve_design_tokens():
    """Serve the editorial design-token stylesheet from ``frontend/dist`` or ``frontend/public``."""
    for candidate in (FRONTEND_DIST / "colors_and_type.css", FRONTEND_PUBLIC / "colors_and_type.css"):
        if candidate.exists():
            return FileResponse(candidate, media_type="text/css")
    return JSONResponse({"detail": "colors_and_type.css not found"}, status_code=404)


if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def spa_fallback(full_path: str):
    """Serve static frontend assets or fall back to ``index.html`` for client-side SPA routes.

    Unknown ``/api/`` and ``/health/`` paths return JSON 404 rather than HTML. Static file
    lookups verify that the resolved path stays inside ``frontend/dist`` or ``frontend/public``
    to prevent directory traversal.
    """
    if (
        full_path == "api"
        or full_path.startswith("api/")
        or full_path == "health"
        or full_path.startswith("health/")
    ):
        return JSONResponse({"detail": "Not found"}, status_code=404)

    for base in (FRONTEND_DIST, FRONTEND_PUBLIC):
        resolved_base = base.resolve()
        candidate = (base / full_path).resolve()
        # Guard against path traversal outside the static directory roots.
        if full_path and candidate.is_relative_to(resolved_base) and candidate.is_file():
            return FileResponse(candidate)

    index_file = FRONTEND_DIST / "index.html"
    if index_file.exists():
        return FileResponse(index_file, media_type="text/html")

    return JSONResponse(
        {"status": "ok", "message": "Data Portal API is running. Build frontend with scripts/build_frontend.mjs."}
    )
