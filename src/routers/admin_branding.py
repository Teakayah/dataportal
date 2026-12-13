"""Admin brand governance and logo asset endpoints."""
from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status

from src.auth import AuthenticatedUser
from src.models import BrandPreviewResponse, BrandProfileOut, BrandProfilePayload, BrandVersionOut
from src.routers.admin_common import (
    _check_target_environment,
    _require_brand_admin,
    _run_idempotent_mutation,
)
from src.services.branding import (
    MAX_LOGO_BYTES,
    list_brand_profiles,
    preview_brand_profile,
    publish_brand_profile,
    reset_brand_profile,
    restore_brand_profile,
    save_brand_logo,
)

router = APIRouter()


@router.get("/brand/profiles", response_model=list[BrandVersionOut])
async def admin_list_brand_profiles(
    request: Request,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """List all versioned company brand profiles, newest first."""
    _check_target_environment(request, actor, "brand_profiles_read", "brand:profiles")
    return list_brand_profiles()


@router.post("/brand/preview", response_model=BrandPreviewResponse)
async def admin_preview_brand_profile(
    request: Request,
    payload: BrandProfilePayload,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Validate candidate brand tokens and WCAG 2.1 AA contrast ratios without persisting."""
    _check_target_environment(request, actor, "brand_preview", "brand:preview")
    try:
        return preview_brand_profile(payload.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.post("/brand/publish", response_model=BrandProfileOut)
async def admin_publish_brand_profile(
    request: Request,
    payload: BrandProfilePayload,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Validate WCAG 2.1 AA contrast and persist a new active company brand profile version."""
    action = "brand_publish"
    resource = "brand:active"
    _check_target_environment(request, actor, action, resource)
    raw_payload = payload.model_dump(exclude_none=True)

    def _publish() -> dict[str, Any]:
        try:
            return publish_brand_profile(raw_payload, actor_email=actor.email)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash=raw_payload,
        fn=_publish,
        resource_fn=lambda published: f"brand:v{published['version']}",
        details_fn=lambda published: {"version": published["version"], "company_name": published["company_name"]},
    )


@router.post("/brand/restore/{version}", response_model=BrandProfileOut)
async def admin_restore_brand_profile(
    request: Request,
    version: int,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Restore a prior brand profile version as a new active version."""
    action = "brand_restore"
    resource = f"brand:v{version}"
    _check_target_environment(request, actor, action, resource)

    def _restore() -> dict[str, Any]:
        restored = restore_brand_profile(version, actor_email=actor.email)
        if not restored:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Brand version {version} not found.")
        return restored

    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash={"version": version},
        fn=_restore,
        resource_fn=lambda restored: f"brand:v{restored['version']}",
        details_fn=lambda restored: {"restored_from": version, "new_version": restored["version"]},
    )


@router.post("/brand/reset", response_model=BrandProfileOut)
async def admin_reset_brand_profile(
    request: Request,
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Reset the active company brand profile to default editorial tokens."""
    action = "brand_reset"
    resource = "brand:active"
    _check_target_environment(request, actor, action, resource)
    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash={},
        fn=lambda: reset_brand_profile(actor_email=actor.email),
        resource_fn=lambda reset: f"brand:v{reset['version']}",
        details_fn=lambda reset: {"version": reset["version"]},
    )


@router.post("/brand/logo")
async def admin_upload_brand_logo(
    request: Request,
    file: UploadFile = File(...),
    alt_en: str = Form(...),
    alt_fr: str = Form(...),
    actor: AuthenticatedUser = Depends(_require_brand_admin),
):
    """Upload and validate a PNG/JPEG/WEBP company logo (<= 256 KB, magic-byte checked)."""
    action = "brand_logo_upload"
    resource = "brand:logo"
    _check_target_environment(request, actor, action, resource)

    raw_bytes = await file.read(MAX_LOGO_BYTES + 1)
    if len(raw_bytes) > MAX_LOGO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Logo exceeds maximum size of {MAX_LOGO_BYTES // 1024} KB.",
        )

    def _upload() -> dict[str, Any]:
        try:
            return save_brand_logo(raw_bytes, alt_en=alt_en, alt_fr=alt_fr, actor_email=actor.email)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    digest = hashlib.sha256(raw_bytes).hexdigest()
    return _run_idempotent_mutation(
        request=request,
        actor=actor,
        action=action,
        payload_for_hash={"sha256": digest, "alt_en": alt_en, "alt_fr": alt_fr},
        fn=_upload,
        resource_fn=lambda saved: f"brand:logo:{saved['asset_id']}",
        details_fn=lambda saved: {
            "asset_id": saved["asset_id"],
            "content_type": saved["content_type"],
            "size_bytes": saved["size_bytes"],
        },
    )
