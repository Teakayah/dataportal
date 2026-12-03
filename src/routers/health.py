"""Health endpoints for Kubernetes liveness and readiness probes."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, status

from src.db import check_readiness

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["meta"])


@router.get("/live")
async def liveness() -> dict[str, str]:
    """Kubernetes liveness probe returning HTTP 200 when the ASGI process is responsive."""
    return {"status": "alive"}


@router.get("/ready")
async def readiness() -> dict[str, str]:
    """Kubernetes readiness probe verifying Redis + RO DuckDB snapshot readiness."""
    try:
        check_readiness()
    except Exception as exc:
        logger.error("Readiness check failed (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service not ready",
        ) from exc
    return {"status": "ready"}
