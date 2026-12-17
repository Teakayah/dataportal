"""FastAPI application factory with ``platform_core.middleware`` and Portal v1 API."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from platform_core.config import validate_auth_config
from platform_core.middleware import register_brand_asset_routes, register_platform_middleware
from platform_ui.icons import FAVICON_PATH, LOGO_MARK_RAW_SVG

from src.config import get_allowed_origins, get_environment, platform_auth_enabled
from src.db import check_readiness, get_runtime
from src.services.branding import get_cached_public_brand_profile
from src.services.dd_client import dictionary_pool
from src.routers import admin, auth_router, brand, health, portal


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize Redis write-behind + RO DuckDB snapshot runtime during FastAPI startup."""
    from src.platform_auth import browser_auth

    if platform_auth_enabled() or get_environment() != "development":
        validate_auth_config()
    browser_auth()
    get_runtime()
    app.openapi()
    try:
        await asyncio.to_thread(check_readiness)
        await asyncio.to_thread(get_cached_public_brand_profile)
    except Exception as exc:
        # The readiness endpoint still checks required storage while a snapshot starts.
        logger.warning("Portal bootstrap will retry on access (%s).", type(exc).__name__)
    async with dictionary_pool.lifespan():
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

register_platform_middleware(app, allowed_origins=get_allowed_origins())
register_brand_asset_routes(app, favicon_path=FAVICON_PATH, logo_svg=LOGO_MARK_RAW_SVG)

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
