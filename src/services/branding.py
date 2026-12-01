"""Company branding service: default editorial palettes, WCAG 2.1 AA contrast checks, and logo validation."""
from __future__ import annotations

import json
import re
import uuid
from typing import Any, Optional
from urllib.parse import urlparse

from src.db import _DB_LOCK, _utc_iso, get_connection

MAX_LOGO_BYTES = 256 * 1024  # 256 KB

ALLOWED_THEME_MODES = frozenset({"system", "light", "dark"})

TOKEN_KEYS = (
    "paper",
    "paper_deep",
    "paper_ink",
    "ink",
    "ink_90",
    "ink_80",
    "ink_60",
    "ink_40",
    "ink_20",
    "ink_10",
    "border_control",
    "accent",
    "accent_ink",
    "accent_wash",
    "forest",
    "forest_wash",
    "ochre",
    "ochre_wash",
    "deepblue",
    "deepblue_wash",
)

DEFAULT_LIGHT_TOKENS: dict[str, str] = {
    "paper": "#FAF7F0",
    "paper_deep": "#F2EDE1",
    "paper_ink": "#E8E1D0",
    "ink": "#14110C",
    "ink_90": "#2A2620",
    "ink_80": "#3D3830",
    "ink_60": "#6B645A",
    "ink_40": "#6E675C",
    "ink_20": "#C9C2B4",
    "ink_10": "#DCD6C8",
    "border_control": "#857D72",
    "accent": "#B8362A",
    "accent_ink": "#8C271E",
    "accent_wash": "#F3DFD9",
    "forest": "#3F5E3A",
    "forest_wash": "#E3E9DE",
    "ochre": "#9A6D1C",
    "ochre_wash": "#F0E5CC",
    "deepblue": "#2B4A6B",
    "deepblue_wash": "#DDE4EC",
}

DEFAULT_DARK_TOKENS: dict[str, str] = {
    "paper": "#161412",
    "paper_deep": "#201D19",
    "paper_ink": "#2D2923",
    "ink": "#F5F1E8",
    "ink_90": "#E5DFD3",
    "ink_80": "#D3CBBF",
    "ink_60": "#B2A99B",
    "ink_40": "#9E9587",
    "ink_20": "#474139",
    "ink_10": "#332E28",
    "border_control": "#8A8175",
    "accent": "#E36B5E",
    "accent_ink": "#F08C81",
    "accent_wash": "#3B201D",
    "forest": "#7FB377",
    "forest_wash": "#1F2E1D",
    "ochre": "#E0B256",
    "ochre_wash": "#332917",
    "deepblue": "#7FA6CC",
    "deepblue_wash": "#1D2A38",
}

DEFAULT_COMPANY_NAME = "Data Platform"
DEFAULT_LOGO_URL = "/logo-mark.svg"
DEFAULT_LOGO_ALT_EN = "Company logo"
DEFAULT_LOGO_ALT_FR = "Logo de l'entreprise"
DEFAULT_THEME_MODE = "system"

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_ASSET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


def _srgb_channel(byte_val: int) -> float:
    c = byte_val / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    """Compute WCAG 2.1 relative luminance for a ``#RRGGBB`` hex color."""
    if not _HEX_COLOR_RE.fullmatch(hex_color or ""):
        raise ValueError(f"Invalid hex color: {hex_color!r}")
    r = _srgb_channel(int(hex_color[1:3], 16))
    g = _srgb_channel(int(hex_color[3:5], 16))
    b = _srgb_channel(int(hex_color[5:7], 16))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: str, bg: str) -> float:
    """Return the WCAG 2.1 contrast ratio (1.0–21.0) between two ``#RRGGBB`` hex colors."""
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    lighter, darker = max(l1, l2), min(l1, l2)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def normalize_tokens(raw: Optional[dict[str, Any]], defaults: dict[str, str]) -> dict[str, str]:
    """Merge partial/candidate token overrides onto ``defaults`` and validate ``#RRGGBB`` syntax."""
    merged = dict(defaults)
    if raw:
        unknown = set(raw) - set(TOKEN_KEYS)
        if unknown:
            raise ValueError(f"Unsupported brand token keys: {', '.join(sorted(unknown))}")
        for key, val in raw.items():
            if not isinstance(val, str) or not _HEX_COLOR_RE.fullmatch(val.strip()):
                raise ValueError(f"Token '{key}' must be a 6-digit hex color (#RRGGBB).")
            merged[key] = val.strip().upper()
    return merged


def sanitize_logo_url(url: str) -> str:
    """Allow safe relative paths (``/...``) or ``http(s)://`` URLs; reject ``javascript:``, ``data:``, etc."""
    stripped = (url or "").strip()
    if not stripped or any(ch in stripped for ch in ("\r", "\n", "\x00")):
        raise ValueError("Logo URL must not be empty or contain control characters.")
    if stripped.startswith("/") and not stripped.startswith("//"):
        return stripped
    parsed = urlparse(stripped)
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return stripped
    raise ValueError("Logo URL must be a relative path (/...) or http(s):// URL.")


def check_wcag_contrast(light_tokens: dict[str, str], dark_tokens: dict[str, str]) -> tuple[bool, list[dict[str, Any]]]:
    """Evaluate WCAG 2.1 AA contrast ratios for light and dark token palettes."""
    checks: list[dict[str, Any]] = []
    text_fg_keys = ("ink", "ink_90", "ink_80", "ink_60", "ink_40", "accent")
    surfaces = ("paper", "paper_deep")

    for mode, tokens in (("light", light_tokens), ("dark", dark_tokens)):
        for bg_key in surfaces:
            bg = tokens[bg_key]
            for fg_key in text_fg_keys:
                fg = tokens[fg_key]
                ratio = contrast_ratio(fg, bg)
                required = 4.5
                checks.append(
                    {
                        "mode": mode,
                        "pair": f"{fg_key} on {bg_key}",
                        "fg": fg,
                        "bg": bg,
                        "ratio": ratio,
                        "required": required,
                        "passed": ratio >= required,
                    }
                )
            border_fg = tokens["border_control"]
            border_ratio = contrast_ratio(border_fg, bg)
            checks.append(
                {
                    "mode": mode,
                    "pair": f"border_control on {bg_key}",
                    "fg": border_fg,
                    "bg": bg,
                    "ratio": border_ratio,
                    "required": 3.0,
                    "passed": border_ratio >= 3.0,
                }
            )

    all_passed = all(c["passed"] for c in checks)
    return all_passed, checks


def detect_safe_image_mime(data: bytes) -> str:
    """Verify magic bytes for PNG, JPEG, or WEBP and reject SVG, HTML, or unknown payloads."""
    if not data:
        raise ValueError("Uploaded logo file is empty.")
    if len(data) > MAX_LOGO_BYTES:
        raise ValueError(f"Logo exceeds maximum size of {MAX_LOGO_BYTES // 1024} KB.")

    head = data[:512].lstrip().lower()
    if head.startswith(b"<svg") or head.startswith(b"<?xml") or head.startswith(b"<!doctype") or head.startswith(b"<html") or b"<script" in head:
        raise ValueError("SVG and HTML uploads are not permitted for company logos.")

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"

    raise ValueError("Unsupported logo format. Only PNG, JPEG, and WEBP images are allowed.")


def _row_to_profile(row: tuple) -> dict[str, Any]:
    return {
        "version": int(row[0]),
        "company_name": row[1],
        "logo_url": row[2],
        "logo_alt_en": row[3],
        "logo_alt_fr": row[4],
        "default_theme_mode": row[5],
        "light_tokens": json.loads(row[6]),
        "dark_tokens": json.loads(row[7]),
        "is_active": bool(row[8]),
        "published_by": row[9],
        "published_at": row[10],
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
    conn = get_connection()
    with _DB_LOCK:
        row = conn.execute(
            """
            SELECT version, company_name, logo_url, logo_alt_en, logo_alt_fr,
                   default_theme_mode, light_tokens_json, dark_tokens_json,
                   is_active, published_by, published_at
            FROM user_data.brand_profiles
            WHERE is_active = TRUE
            ORDER BY version DESC
            LIMIT 1
            """
        ).fetchone()
    if row:
        return _public_profile(_row_to_profile(row))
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


def list_brand_profiles() -> list[dict[str, Any]]:
    """Return all brand profile versions ordered newest first."""
    conn = get_connection()
    with _DB_LOCK:
        rows = conn.execute(
            """
            SELECT version, company_name, logo_url, logo_alt_en, logo_alt_fr,
                   default_theme_mode, light_tokens_json, dark_tokens_json,
                   is_active, published_by, published_at
            FROM user_data.brand_profiles
            ORDER BY version DESC
            """
        ).fetchall()
    return [_row_to_profile(r) for r in rows]


def preview_brand_profile(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate candidate brand tokens and contrast without persisting."""
    active = get_active_brand_profile()
    company_name = str(payload.get("company_name") or active["company_name"]).strip()
    if len(company_name) < 1 or len(company_name) > 120:
        raise ValueError("company_name must be between 1 and 120 characters.")
    logo_url = sanitize_logo_url(str(payload.get("logo_url") or active["logo_url"]))
    logo_alt_en = str(payload.get("logo_alt_en") or active["logo_alt_en"]).strip()
    logo_alt_fr = str(payload.get("logo_alt_fr") or active["logo_alt_fr"]).strip()
    if not logo_alt_en or not logo_alt_fr:
        raise ValueError("Both logo_alt_en and logo_alt_fr are required.")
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


def publish_brand_profile(payload: dict[str, Any], actor_email: str) -> dict[str, Any]:
    """Validate WCAG contrast and persist a new active brand profile version."""
    preview = preview_brand_profile(payload)
    if not preview["valid"]:
        failed = [c["pair"] + f" ({c['mode']}: {c['ratio']}:1 < {c['required']}:1)" for c in preview["contrast_checks"] if not c["passed"]]
        raise ValueError("WCAG 2.1 AA contrast check failed: " + "; ".join(failed[:5]))

    prof = preview["profile"]
    now_iso = _utc_iso()
    conn = get_connection()
    with _DB_LOCK:
        max_ver = conn.execute("SELECT COALESCE(MAX(version), 0) FROM user_data.brand_profiles").fetchone()[0]
        next_ver = int(max_ver) + 1
        conn.execute("UPDATE user_data.brand_profiles SET is_active = FALSE WHERE is_active = TRUE")
        conn.execute(
            """
            INSERT INTO user_data.brand_profiles
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, TRUE, ?, ?)
            """,
            [
                next_ver,
                prof["company_name"],
                prof["logo_url"],
                prof["logo_alt_en"],
                prof["logo_alt_fr"],
                prof["default_theme_mode"],
                json.dumps(prof["light_tokens"]),
                json.dumps(prof["dark_tokens"]),
                actor_email,
                now_iso,
            ],
        )
    return {
        **prof,
        "version": next_ver,
        "published_by": actor_email,
        "published_at": now_iso,
    }


def restore_brand_profile(version: int, actor_email: str) -> Optional[dict[str, Any]]:
    """Restore an existing brand profile version as a new active version."""
    conn = get_connection()
    now_iso = _utc_iso()
    with _DB_LOCK:
        row = conn.execute(
            """
            SELECT version, company_name, logo_url, logo_alt_en, logo_alt_fr,
                   default_theme_mode, light_tokens_json, dark_tokens_json,
                   is_active, published_by, published_at
            FROM user_data.brand_profiles
            WHERE version = ?
            """,
            [version],
        ).fetchone()
        if not row:
            return None
        prior = _row_to_profile(row)
        max_ver = conn.execute("SELECT COALESCE(MAX(version), 0) FROM user_data.brand_profiles").fetchone()[0]
        next_ver = int(max_ver) + 1
        conn.execute("UPDATE user_data.brand_profiles SET is_active = FALSE WHERE is_active = TRUE")
        conn.execute(
            """
            INSERT INTO user_data.brand_profiles
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, TRUE, ?, ?)
            """,
            [
                next_ver,
                prior["company_name"],
                prior["logo_url"],
                prior["logo_alt_en"],
                prior["logo_alt_fr"],
                prior["default_theme_mode"],
                json.dumps(prior["light_tokens"]),
                json.dumps(prior["dark_tokens"]),
                actor_email,
                now_iso,
            ],
        )
    return {
        "version": next_ver,
        "company_name": prior["company_name"],
        "logo_url": prior["logo_url"],
        "logo_alt_en": prior["logo_alt_en"],
        "logo_alt_fr": prior["logo_alt_fr"],
        "default_theme_mode": prior["default_theme_mode"],
        "light_tokens": prior["light_tokens"],
        "dark_tokens": prior["dark_tokens"],
        "published_by": actor_email,
        "published_at": now_iso,
    }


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
    """Validate and persist an uploaded logo image in ``user_data.brand_logos``."""
    clean_alt_en = (alt_en or "").strip()
    clean_alt_fr = (alt_fr or "").strip()
    if not clean_alt_en or not clean_alt_fr:
        raise ValueError("Both alt_en and alt_fr text are required for accessibility.")

    mime = detect_safe_image_mime(data)
    asset_id = f"logo-{uuid.uuid4().hex[:12]}"
    now_iso = _utc_iso()
    conn = get_connection()
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO user_data.brand_logos
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [asset_id, mime, data, clean_alt_en, clean_alt_fr, actor_email, now_iso],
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
    conn = get_connection()
    with _DB_LOCK:
        row = conn.execute(
            """
            SELECT asset_id, content_type, data, alt_en, alt_fr
            FROM user_data.brand_logos
            WHERE asset_id = ?
            """,
            [asset_id],
        ).fetchone()
    if not row:
        return None
    return {
        "asset_id": row[0],
        "content_type": row[1],
        "data": bytes(row[2]),
        "alt_en": row[3],
        "alt_fr": row[4],
    }
