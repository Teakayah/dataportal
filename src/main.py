"""FastAPI application factory with ``platform_core.middleware`` and Portal v1 API."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from platform_core.middleware import CorrelationIDMiddleware, SecurityHeadersMiddleware

from src.config import get_allowed_origins, get_environment
from src.db import get_runtime
from src.routers import admin, auth_router, brand, health, portal


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize Redis write-behind + RO DuckDB snapshot runtime during FastAPI startup."""
    from src.platform_auth import browser_auth

    browser_auth()
    get_runtime()
    yield


app = FastAPI(
    title="Data Portal",
    description=(
        "Editorial front-door portal API for Power BI workspaces, dashboards, branding, "
        "and the Databricks Business Data Dictionary."
    ),
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(CorrelationIDMiddleware)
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


@app.get("/", include_in_schema=False)
async def root_status():
    """Return stateless Portal API metadata (Streamlit UI runs separately via ``app.py``)."""
    return JSONResponse(
        {
            "service": "data-portal-api",
            "status": "ok",
            "environment": get_environment(),
            "ui": "streamlit",
        }
    )
