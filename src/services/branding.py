"""Company branding service delegating WCAG AA & logo validation to ``platform_ui.tokens``."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import uuid
from typing import Any, Optional

from platform_core.bootstrap import public_bootstrap
from platform_core.config import get_tenant_id
from platform_ui.tokens import (
    ALLOWED_THEME_MODES,
    DEFAULT_DARK_TOKENS,
    DEFAULT_LIGHT_TOKENS,
    MAX_LOGO_BYTES,
    TOKEN_KEYS,
    contrast_ratio,
    normalize_tokens,
    relative_luminance,
    sanitize_logo_url,
    validate_logo_bytes,
    validate_palette_contrast,
)

from src.db import (
    DEFAULT_COMPANY_NAME,
    DEFAULT_LOGO_ALT_EN,
    DEFAULT_LOGO_ALT_FR,
    DEFAULT_LOGO_URL,
    DEFAULT_THEME_MODE,
    _utc_iso,
    get_runtime,
    read_table_merged,
    write_upsert,
)

from src.config import get_environment

_ASSET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


def check_wcag_contrast(
    light_tokens: dict[str, str], dark_tokens: dict[str, str]
) -> tuple[bool, list[dict[str, Any]]]:
    """Evaluate WCAG 2.1 AA contrast ratios via ``platform_ui.tokens.validate_palette_contrast``."""
    return validate_palette_contrast(light_tokens, dark_tokens)


def detect_safe_image_mime(data: bytes) -> str:
    """Verify magic bytes for PNG/JPEG/WEBP via ``platform_ui.tokens.validate_logo_bytes``."""
    return validate_logo_bytes(data, alt_en="logo", alt_fr="logo")


def _row_to_profile(row: dict[str, Any]) -> dict[str, Any]:
    light = row.get("light_tokens")
    if light is None:
        light = json.loads(row.get("light_tokens_json") or "{}")
    dark = row.get("dark_tokens")
    if dark is None:
        dark = json.loads(row.get("dark_tokens_json") or "{}")
    return {
        "version": int(row["version"]),
        "company_name": str(row["company_name"]),
        "logo_url": str(row["logo_url"]),
        "logo_alt_en": str(row["logo_alt_en"]),
        "logo_alt_fr": str(row["logo_alt_fr"]),
        "default_theme_mode": str(row.get("default_theme_mode") or DEFAULT_THEME_MODE),
        "light_tokens": dict(light),
        "dark_tokens": dict(dark),
        "is_active": bool(row.get("is_active", False)),
        "published_by": str(row.get("published_by") or "system"),
        "published_at": str(row.get("published_at") or _utc_iso()),
    }


def _public_profile(profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": profile["version"],
        "company_name": profile["company_name"],
        "logo_url": profile["logo_url"],
        "logo_alt_en": profile["logo_alt_en"],
        "logo_alt_fr": profile["logo_alt_fr"],
        "default_theme_mode": profile["default_theme_mode"],
        "light_tokens": profile["light_tokens"],
        "dark_tokens": profile["dark_tokens"],
        "published_by": profile["published_by"],
        "published_at": profile["published_at"],
    }


def get_active_brand_profile() -> dict[str, Any]:
    """Return the currently active public brand profile, falling back to editorial defaults."""
    profiles = list_brand_profiles()
    active = [p for p in profiles if p["is_active"]]
    if active:
        return _public_profile(active[0])
    if profiles:
        return _public_profile(profiles[0])
    return {
        "version": 1,
        "company_name": DEFAULT_COMPANY_NAME,
        "logo_url": DEFAULT_LOGO_URL,
        "logo_alt_en": DEFAULT_LOGO_ALT_EN,
        "logo_alt_fr": DEFAULT_LOGO_ALT_FR,
        "default_theme_mode": DEFAULT_THEME_MODE,
        "light_tokens": dict(DEFAULT_LIGHT_TOKENS),
        "dark_tokens": dict(DEFAULT_DARK_TOKENS),
        "published_by": "system",
        "published_at": _utc_iso(),
    }


def get_cached_public_brand_profile() -> dict[str, Any]:
    """Prepare the public sign-in brand once for replicas sharing this snapshot."""
    rt = get_runtime()
    namespace = hashlib.sha256(f"{get_environment()}:{get_tenant_id()}".encode()).hexdigest()[:24]

    def revision() -> str:
        # Generation and watermark are durable across replicas. The epoch changes
        # on durable writes, including brand publication and restoration.
        return json.dumps([
            rt.ro_db.snapshot_version[0], rt.ro_db.watermark_iso,
            rt.outbox.get_cache_epoch(),
        ])

    return public_bootstrap(
        rt.redis,
        key=f"portal:bootstrap:public-brand:v1:{namespace}",
        revision=revision,
        build=get_active_brand_profile,
    )


def list_brand_profiles() -> list[dict[str, Any]]:
    """Return all brand profile versions ordered newest first."""
    rows = read_table_merged("brand_profiles")
    profiles = [_row_to_profile(r) for r in rows]
    profiles.sort(key=lambda p: p["version"], reverse=True)
    return profiles


def _has_unsafe_label_chars(value: str) -> bool:
    return any(ch in {"<", ">"} or ord(ch) < 32 or ord(ch) == 127 for ch in value)


def preview_brand_profile(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate candidate brand tokens and contrast without persisting."""
    active = get_active_brand_profile()
    company_name = str(payload.get("company_name") or active["company_name"]).strip()
    if len(company_name) < 1 or len(company_name) > 120 or _has_unsafe_label_chars(company_name):
        raise ValueError("company_name must be 1–120 printable characters without '<' or '>'.")
    logo_url = sanitize_logo_url(str(payload.get("logo_url") or active["logo_url"]))
    logo_alt_en = str(payload.get("logo_alt_en") or active["logo_alt_en"]).strip()
    logo_alt_fr = str(payload.get("logo_alt_fr") or active["logo_alt_fr"]).strip()
    if not logo_alt_en or not logo_alt_fr or _has_unsafe_label_chars(logo_alt_en) or _has_unsafe_label_chars(logo_alt_fr):
        raise ValueError("Both logo_alt_en and logo_alt_fr are required without HTML/control characters.")
    theme_mode = str(payload.get("default_theme_mode") or active["default_theme_mode"]).strip().lower()
    if theme_mode not in ALLOWED_THEME_MODES:
        raise ValueError("default_theme_mode must be 'system', 'light', or 'dark'.")

    light_tokens = normalize_tokens(payload.get("light_tokens"), active["light_tokens"])
    dark_tokens = normalize_tokens(payload.get("dark_tokens"), active["dark_tokens"])
    valid, checks = check_wcag_contrast(light_tokens, dark_tokens)

    return {
        "valid": valid,
        "contrast_checks": checks,
        "profile": {
            "version": active["version"] + 1,
            "company_name": company_name,
            "logo_url": logo_url,
            "logo_alt_en": logo_alt_en,
            "logo_alt_fr": logo_alt_fr,
            "default_theme_mode": theme_mode,
            "light_tokens": light_tokens,
            "dark_tokens": dark_tokens,
            "published_by": active["published_by"],
            "published_at": _utc_iso(),
        },
    }


def _persist_new_active_version(prof: dict[str, Any], actor_email: str) -> dict[str, Any]:
    now_iso = _utc_iso()
    existing = list_brand_profiles()
    max_ver = max((p["version"] for p in existing), default=0)
    next_ver = max_ver + 1

    for old in existing:
        if old["is_active"]:
            write_upsert(
                "brand_profiles",
                {
                    "version": old["version"],
                    "company_name": old["company_name"],
                    "logo_url": old["logo_url"],
                    "logo_alt_en": old["logo_alt_en"],
                    "logo_alt_fr": old["logo_alt_fr"],
                    "default_theme_mode": old["default_theme_mode"],
                    "light_tokens_json": json.dumps(old["light_tokens"]),
                    "dark_tokens_json": json.dumps(old["dark_tokens"]),
                    "is_active": False,
                    "published_by": old["published_by"],
                    "published_at": old["published_at"],
                },
                actor=actor_email,
            )

    write_upsert(
        "brand_profiles",
        {
            "version": next_ver,
            "company_name": prof["company_name"],
            "logo_url": prof["logo_url"],
            "logo_alt_en": prof["logo_alt_en"],
            "logo_alt_fr": prof["logo_alt_fr"],
            "default_theme_mode": prof["default_theme_mode"],
            "light_tokens_json": json.dumps(prof["light_tokens"]),
            "dark_tokens_json": json.dumps(prof["dark_tokens"]),
            "is_active": True,
            "published_by": actor_email,
            "published_at": now_iso,
        },
        actor=actor_email,
    )
    return {
        "version": next_ver,
        "company_name": prof["company_name"],
        "logo_url": prof["logo_url"],
        "logo_alt_en": prof["logo_alt_en"],
        "logo_alt_fr": prof["logo_alt_fr"],
        "default_theme_mode": prof["default_theme_mode"],
        "light_tokens": prof["light_tokens"],
        "dark_tokens": prof["dark_tokens"],
        "published_by": actor_email,
        "published_at": now_iso,
    }


def publish_brand_profile(payload: dict[str, Any], actor_email: str) -> dict[str, Any]:
    """Validate WCAG contrast and persist a new active brand profile version."""
    preview = preview_brand_profile(payload)
    if not preview["valid"]:
        failed = [
            c["pair"] + f" ({c['mode']}: {c['ratio']}:1 < {c['required']}:1)"
            for c in preview["contrast_checks"]
            if not c["passed"]
        ]
        raise ValueError("WCAG 2.1 AA contrast check failed: " + "; ".join(failed[:5]))
    return _persist_new_active_version(preview["profile"], actor_email)


def restore_brand_profile(version: int, actor_email: str) -> Optional[dict[str, Any]]:
    """Restore an existing brand profile version as a new active version."""
    prior = next((p for p in list_brand_profiles() if p["version"] == version), None)
    if not prior:
        return None
    return _persist_new_active_version(prior, actor_email)


def reset_brand_profile(actor_email: str) -> dict[str, Any]:
    """Publish a new active brand profile reset to editorial defaults."""
    return publish_brand_profile(
        {
            "company_name": DEFAULT_COMPANY_NAME,
            "logo_url": DEFAULT_LOGO_URL,
            "logo_alt_en": DEFAULT_LOGO_ALT_EN,
            "logo_alt_fr": DEFAULT_LOGO_ALT_FR,
            "default_theme_mode": DEFAULT_THEME_MODE,
            "light_tokens": dict(DEFAULT_LIGHT_TOKENS),
            "dark_tokens": dict(DEFAULT_DARK_TOKENS),
        },
        actor_email=actor_email,
    )


def save_brand_logo(
    data: bytes,
    alt_en: str,
    alt_fr: str,
    actor_email: str,
) -> dict[str, Any]:
    """Validate and persist an uploaded logo image via ``platform_ui.tokens.validate_logo_bytes``."""
    clean_alt_en = (alt_en or "").strip()
    clean_alt_fr = (alt_fr or "").strip()
    mime = validate_logo_bytes(data, alt_en=clean_alt_en, alt_fr=clean_alt_fr)
    asset_id = f"logo-{uuid.uuid4().hex[:12]}"
    now_iso = _utc_iso()
    write_upsert(
        "brand_logos",
        {
            "asset_id": asset_id,
            "content_type": mime,
            "data_b64": base64.b64encode(data).decode("ascii"),
            "alt_en": clean_alt_en,
            "alt_fr": clean_alt_fr,
            "uploaded_by": actor_email,
            "created_at": now_iso,
        },
        actor=actor_email,
    )
    return {
        "asset_id": asset_id,
        "logo_url": f"/api/v1/brand/logo/{asset_id}",
        "content_type": mime,
        "size_bytes": len(data),
        "alt_en": clean_alt_en,
        "alt_fr": clean_alt_fr,
    }


def get_brand_logo(asset_id: str) -> Optional[dict[str, Any]]:
    """Fetch a stored logo asset by ID, or ``None`` if invalid/missing."""
    if not _ASSET_ID_RE.fullmatch(asset_id or ""):
        return None
    row = next((r for r in read_table_merged("brand_logos") if r.get("asset_id") == asset_id), None)
    if not row:
        return None
    raw_bytes = base64.b64decode(row["data_b64"]) if row.get("data_b64") else bytes(row.get("data") or b"")
    return {
        "asset_id": str(row["asset_id"]),
        "content_type": str(row["content_type"]),
        "data": raw_bytes,
        "alt_en": str(row["alt_en"]),
        "alt_fr": str(row["alt_fr"]),
    }


__all__ = [
    "ALLOWED_THEME_MODES",
    "DEFAULT_COMPANY_NAME",
    "DEFAULT_DARK_TOKENS",
    "DEFAULT_LIGHT_TOKENS",
    "DEFAULT_LOGO_ALT_EN",
    "DEFAULT_LOGO_ALT_FR",
    "DEFAULT_LOGO_URL",
    "DEFAULT_THEME_MODE",
    "MAX_LOGO_BYTES",
    "TOKEN_KEYS",
    "check_wcag_contrast",
    "contrast_ratio",
    "detect_safe_image_mime",
    "get_active_brand_profile",
    "get_brand_logo",
    "list_brand_profiles",
    "normalize_tokens",
    "preview_brand_profile",
    "publish_brand_profile",
    "relative_luminance",
    "reset_brand_profile",
    "restore_brand_profile",
    "sanitize_logo_url",
    "save_brand_logo",
]
