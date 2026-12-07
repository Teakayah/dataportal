"""Portal i18n wrapper delegating catalog loading, formatting, and parity checks to ``platform_ui.i18n``."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from platform_ui.i18n import (
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    LocaleCatalog,
    assert_locale_parity,
    format_date_locale,
    format_number_locale,
    format_percent_locale,
    format_table_title,
)

PORTAL_LOCALE_DIR = Path(__file__).resolve().parent.parent.parent / "locale"
_CATALOG = LocaleCatalog(PORTAL_LOCALE_DIR)


def t(key: str, *, locale: str = DEFAULT_LOCALE, **kwargs: Any) -> str:
    """Translate ``key`` from the Data Portal ``locale/{en,fr}.json`` catalog."""
    return _CATALOG.t(key, locale=locale, **kwargs)


def format_domain(domain: str, *, locale: str = DEFAULT_LOCALE) -> str:
    """Return a localized business domain label."""
    slug = (domain or "").strip().lower().replace(" ", "_")
    candidate = f"workspaces.domain.{slug}"
    translated = t(candidate, locale=locale)
    return domain if translated == candidate else translated


def format_department(department: str, *, locale: str = DEFAULT_LOCALE) -> str:
    """Return a localized department label for the reference shelf & footer."""
    slug = (
        (department or "general")
        .strip()
        .lower()
        .replace("&", "")
        .replace("  ", " ")
        .replace(" ", "_")
    )
    candidate = f"shelf.department.{slug}"
    translated = t(candidate, locale=locale)
    return department if translated == candidate else translated


def format_report_type(report_type: str, *, locale: str = DEFAULT_LOCALE) -> str:
    """Return a localized Power BI asset type label (Dashboard / Report)."""
    slug = (report_type or "report").strip().lower().replace(" ", "_")
    candidate = f"workspaces.report_type.{slug}"
    translated = t(candidate, locale=locale)
    return report_type if translated == candidate else translated


def format_group_name(group: str, *, locale: str = DEFAULT_LOCALE) -> str:
    """Return a localized human-friendly label for an Entra group slug."""
    slug = (group or "").strip().lower().replace("-", "_").replace(" ", "_")
    candidate = f"groups.{slug}"
    translated = t(candidate, locale=locale)
    return group if translated == candidate else translated


def format_group_list(groups: Sequence[str], *, locale: str = DEFAULT_LOCALE) -> str:
    """Return a formatted comma-separated list of localized Entra group names."""
    return ", ".join(format_group_name(str(g), locale=locale) for g in groups if str(g).strip())


def check_portal_locale_parity() -> None:
    """Assert 100% key and placeholder parity between Portal's EN and FR catalogs."""
    assert_locale_parity(PORTAL_LOCALE_DIR / "en.json", PORTAL_LOCALE_DIR / "fr.json")


__all__ = [
    "DEFAULT_LOCALE",
    "PORTAL_LOCALE_DIR",
    "SUPPORTED_LOCALES",
    "assert_locale_parity",
    "check_portal_locale_parity",
    "format_date_locale",
    "format_department",
    "format_domain",
    "format_group_list",
    "format_group_name",
    "format_number_locale",
    "format_percent_locale",
    "format_report_type",
    "format_table_title",
    "t",
]
