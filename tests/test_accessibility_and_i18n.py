"""Accessibility (WCAG 2.1 AA / airgapped CSS), EN/FR locale parity, and Streamlit state-preservation tests."""
from __future__ import annotations

import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from platform_ui.theme import (
    DEFAULT_BRAND_PROFILE,
    audit_theme_css_wcag,
    build_theme_css,
    discover_streamlit_widgets,
)
from platform_ui.tokens import (
    DEFAULT_DARK_TOKENS,
    DEFAULT_LIGHT_TOKENS,
    validate_extended_contrast,
    validate_palette_contrast,
)
from src.services.branding import get_active_brand_profile
from src.ui.i18n import (
    PORTAL_LOCALE_DIR,
    check_portal_locale_parity,
    format_date_locale,
    format_department,
    format_domain,
    format_number_locale,
    t,
)
from src.ui.state import PortalThemePreferences

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT / "app.py")


def test_locale_parity_and_completeness():
    """Verify EN and FR translation catalogs match 100% in keys, types, placeholders, and non-empty values."""
    check_portal_locale_parity()

    en = json.loads((PORTAL_LOCALE_DIR / "en.json").read_text(encoding="utf-8"))
    fr = json.loads((PORTAL_LOCALE_DIR / "fr.json").read_text(encoding="utf-8"))

    def _walk(node: object, prefix: str = "") -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if isinstance(node, dict):
            for k, v in node.items():
                out.extend(_walk(v, f"{prefix}.{k}" if prefix else k))
        elif isinstance(node, str):
            out.append((prefix, node))
        return out

    en_leaves = dict(_walk(en))
    fr_leaves = dict(_walk(fr))
    assert set(en_leaves) == set(fr_leaves)
    assert len(en_leaves) >= 120
    for key in en_leaves:
        assert en_leaves[key].strip(), f"Empty EN value at {key}"
        assert fr_leaves[key].strip(), f"Empty FR value at {key}"


def test_bilingual_formatting_and_domain_labels():
    """Verify fr-CA / en-CA number, date, domain, and department helpers produce distinct localized labels."""
    assert format_domain("Finance", locale="en") == "Finance"
    assert format_domain("Research", locale="fr") == "Recherche"
    assert format_domain("Legal", locale="fr") == "Affaires juridiques"
    assert format_department("HR", locale="fr") == "Ressources humaines"
    assert format_department("IT", locale="fr") == "Technologies de l’information"

    num_en = format_number_locale(12345, locale="en")
    num_fr = format_number_locale(12345, locale="fr")
    assert "12" in num_en and "345" in num_en
    assert "12" in num_fr and "345" in num_fr
    assert num_en != num_fr

    date_en = format_date_locale("2026-04-02T12:00:00Z", locale="en")
    date_fr = format_date_locale("2026-04-02T12:00:00Z", locale="fr")
    assert "2026" in date_en and "2026" in date_fr
    assert date_en != date_fr
    assert t("nav.overview", locale="en") == "Home"
    assert t("nav.overview", locale="fr") == "Accueil"


def test_wcag_aa_contrast_and_airgapped_theme_css(monkeypatch):
    """Verify default Light/Dark palettes pass WCAG 2.1 AA and airgapped CSS omits Google Fonts."""
    active_brand = get_active_brand_profile()
    passed, issues = validate_palette_contrast(active_brand["light_tokens"], active_brand["dark_tokens"])
    assert passed is True
    assert [i for i in issues if not i.get("passed", True)] == [], f"Active brand contrast failures: {issues}"

    default_passed, _ = validate_palette_contrast(DEFAULT_LIGHT_TOKENS, DEFAULT_DARK_TOKENS)
    assert default_passed is True

    ext_passed, ext_checks = validate_extended_contrast(DEFAULT_LIGHT_TOKENS, DEFAULT_DARK_TOKENS)
    assert ext_passed is True, [c for c in ext_checks if not c["passed"]]

    discovered = discover_streamlit_widgets([ROOT / "app.py", ROOT / "src" / "ui"])
    assert {"download_button", "dialog", "toggle", "checkbox", "tabs"} <= discovered

    for mode in ("light", "dark", "system"):
        violations = audit_theme_css_wcag(
            build_theme_css(DEFAULT_BRAND_PROFILE, theme_mode=mode, airgapped=True),
            required_widgets=discovered,
        )
        assert violations == [], f"WCAG portal CSS audit failed for {mode}: {violations}"

    bad_passed, bad_issues = validate_palette_contrast(
        {**DEFAULT_LIGHT_TOKENS, "paper": "#FFFFFF", "ink": "#EEEEEE"},
        DEFAULT_DARK_TOKENS,
    )
    assert bad_passed is False
    assert any(not i["passed"] for i in bad_issues), "Low-contrast ink on paper must fail WCAG validation"

    monkeypatch.setenv("AIRGAPPED_MODE", "true")
    airgapped_css = build_theme_css(DEFAULT_BRAND_PROFILE, theme_mode="dark", airgapped=True)
    assert "fonts.googleapis.com" not in airgapped_css
    assert "fonts.gstatic.com" not in airgapped_css
    assert "--paper:" in airgapped_css
    assert "--accent:" in airgapped_css


def test_streamlit_locale_and_theme_toggle_preserves_state(client):
    """Toggling EN/FR and Light/Dark preserves active route, filters, simulator group, and persists theme."""
    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    assert not at.exception

    # Sign in as Admin persona in dev mode
    admin_btn = next(b for b in at.button if b.key == "platform_persona_admin")
    admin_btn.click().run()
    assert not at.exception
    assert at.session_state["portal_tab"] == "overview"

    # Navigate to Search, type a query, flip discoverable & select Research simulator preset
    sim_box = next(s for s in at.selectbox if s.key == "portal_sim_select")
    sim_box.select("research_group").run()
    at.session_state["portal_tab"] = "search"
    at.session_state["portal_search_query"] = "budget"
    at.session_state["portal_include_discoverable"] = True
    at.run()
    assert not at.exception
    expected_sim = ["research_group", "all_employees", "SELECT_ALL_USERS"]
    assert at.session_state["portal_simulated_groups"] == expected_sim

    # Toggle French -> verify label switches without resetting route, search query, or simulator
    fr_btn = next(b for b in at.button if b.key == "platform_lang_fr")
    fr_btn.click().run()
    assert not at.exception
    assert at.session_state["portal_locale"] == "fr"
    assert at.session_state["portal_tab"] == "search"
    assert at.session_state["portal_search_query"] == "budget"
    assert at.session_state["portal_include_discoverable"] is True
    assert at.session_state["portal_simulated_groups"] == expected_sim
    overview_btn = next(b for b in at.button if b.key == "platform_nav_overview")
    assert overview_btn.label == t("nav.overview", locale="fr")

    # Toggle Dark theme -> preserves state and persists via ThemePreferenceStore
    dark_btn = next(b for b in at.button if b.key == "platform_theme_dark")
    dark_btn.click().run()
    assert not at.exception
    assert at.session_state["portal_tab"] == "search"
    assert at.session_state["portal_search_query"] == "budget"
    assert at.session_state["portal_locale"] == "fr"
    assert PortalThemePreferences("default:mock-oid-admin").load() == "dark"

    # Toggle back to EN & Light cleanly
    en_btn = next(b for b in at.button if b.key == "platform_lang_en")
    en_btn.click().run()
    light_btn = next(b for b in at.button if b.key == "platform_theme_light")
    assert all(b.key != "platform_theme_system" for b in at.button)
    light_btn.click().run()
    assert not at.exception
    assert at.session_state["portal_locale"] == "en"
    assert at.session_state["portal_tab"] == "search"
    assert PortalThemePreferences("default:mock-oid-admin").load() == "light"

    # A different app can update Redis for the same account while Portal is open.
    from src.db import shared_theme_preferences

    prefs = shared_theme_preferences("mock-oid-admin")
    assert prefs.load() == "light"
    prefs.save("system")
    at.run()
    assert at.session_state["_platform_theme_mode"] == "system"
    assert at.session_state["portal_tab"] == "search"


def test_business_definition_dialog_wcag_portal_styling(client):
    """Opening Business data definition in Light mode mounts portal dialog CSS without black-on-black trap."""
    at = AppTest.from_file(APP_PATH, default_timeout=15).run()
    assert not at.exception
    at.button(key="platform_persona_it").click().run()
    at.button(key="platform_theme_light").click().run()

    def_btn = next(
        b for b in at.button
        if b.key and b.key == "ov_definition_research_org.it.cloud_resources"
    )
    def_btn.click().run()
    assert not at.exception

    assert any(h.value == "research_org.it.cloud_resources" for h in at.subheader)
    html_dump = "\n".join(str(getattr(h.proto, "body", "")) for h in at.get("html"))
    assert 'class="platform-editorial-table"' in html_dump

    styles = "\n".join(m.value for m in at.markdown if "platform-ui-theme" in m.value)
    assert audit_theme_css_wcag(styles) == []
