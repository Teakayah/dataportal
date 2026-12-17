"""Public unauthenticated company brand profile and safe logo asset endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status

from src.models import BrandProfileOut
from src.services.branding import get_cached_public_brand_profile, get_brand_logo

router = APIRouter(prefix="/api/v1/brand", tags=["brand"])


@router.get("/active", response_model=BrandProfileOut)
async def get_active_brand():
    """Return the active company brand profile (public read for sign-in and companion apps)."""
    return get_cached_public_brand_profile()


@router.get("/logo/{asset_id}")
async def get_uploaded_logo(asset_id: str):
    """Serve an uploaded PNG/JPEG/WEBP company logo with ``X-Content-Type-Options: nosniff``."""
    asset = get_brand_logo(asset_id)
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brand logo not found.")
    return Response(
        content=asset["data"],
        media_type=asset["content_type"],
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "public, max-age=3600",
        },
    )
