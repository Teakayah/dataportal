"""WCAG 2.1 AA accessibility, keyboard/focus, reduced-motion, and i18n key parity tests."""
from __future__ import annotations

import json
import re
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlparse

import pytest
from axe_playwright_python.sync_playwright import Axe
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from src.db import delete_preference, reset_connections, upsert_preference
from src.main import app

ROOT = Path(__file__).resolve().parent.parent
AXE_TAGS = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}


# ---------------------------------------------------------------------------
# Locale & CSS token parity (no browser required)
# ---------------------------------------------------------------------------


def _flatten_json(obj: dict, prefix: str = "") -> dict[str, str]:
    """Flatten nested locale JSON dictionaries into dot-delimited keys."""
    out: dict[str, str] = {}
    for key, val in obj.items():
        full = f"{prefix}.{key}" if prefix else key
        if isinstance(val, dict):
            out.update(_flatten_json(val, full))
        else:
            out[full] = str(val)
    return out


def _extract_ts_locale_messages(ts_source: str, locale: str) -> dict[str, str]:
    """Extract key/value string entries for ``locale`` from ``frontend/src/i18n.ts``."""
    block_match = re.search(
        rf"\b{locale}:\s*\{{(?P<body>.*?)\n\s*\}},",
        ts_source,
        flags=re.DOTALL,
    )
    assert block_match, f"Could not find '{locale}: {{ ... }}' block in frontend/src/i18n.ts"
    body = block_match.group("body")
    entries = re.findall(
        r'"([^"]+)"\s*:\s*(?:\n\s*)?"((?:[^"\\]|\\.)*)"',
        body,
    )
    return {k: v for k, v in entries}


def test_locale_key_parity_across_json_and_typescript():
    """Verify 100% key parity and non-empty values across ``locale/en.json``, ``locale/fr.json``, and ``i18n.ts``."""
    en_json = _flatten_json(json.loads((ROOT / "locale" / "en.json").read_text(encoding="utf-8")))
    fr_json = _flatten_json(json.loads((ROOT / "locale" / "fr.json").read_text(encoding="utf-8")))

    ts_src = (ROOT / "frontend" / "src" / "i18n.ts").read_text(encoding="utf-8")
    en_ts = _extract_ts_locale_messages(ts_src, "en")
    fr_ts = _extract_ts_locale_messages(ts_src, "fr")

    assert set(en_json) == set(fr_json), (
        f"Mismatch between locale/en.json and locale/fr.json: {set(en_json) ^ set(fr_json)}"
    )
    assert set(en_json) == set(en_ts), (
        f"Mismatch between locale/en.json and i18n.ts[en]: {set(en_json) ^ set(en_ts)}"
    )
    assert set(fr_json) == set(fr_ts), (
        f"Mismatch between locale/fr.json and i18n.ts[fr]: {set(fr_json) ^ set(fr_ts)}"
    )

    for source_name, mapping in [
        ("locale/en.json", en_json),
        ("locale/fr.json", fr_json),
        ("i18n.ts[en]", en_ts),
        ("i18n.ts[fr]", fr_ts),
    ]:
        empty_keys = [k for k, v in mapping.items() if not v.strip()]
        assert not empty_keys, f"Empty translation values in {source_name}: {empty_keys}"

    expected_a11y_keys = {
        "a11y.skip_to_main",
        "a11y.primary_nav",
        "a11y.opens_new_tab",
        "a11y.search_overview_label",
        "a11y.search_scope",
        "a11y.filter_by_domain",
        "a11y.loading_portal",
        "a11y.reference_shelf",
        "a11y.recommended_path",
        "a11y.intent_group",
        "a11y.domain_group",
        "a11y.catalog_tabs",
        "a11y.role_preview",
        "a11y.search_results_none",
        "a11y.searching",
    }
    assert expected_a11y_keys <= set(en_json)


def test_css_contrast_tokens_and_reduced_motion_rules():
    """Verify WCAG contrast tokens, focus outlines, skip-link styles, and reduced-motion rules."""
    tokens_css = (ROOT / "frontend" / "public" / "colors_and_type.css").read_text(encoding="utf-8")
    portal_css = (ROOT / "frontend" / "public" / "portal.css").read_text(encoding="utf-8")

    assert "--ink-40:       #6E675C;" in tokens_css
    assert "--border-control: #857D72;" in tokens_css
    assert ":focus-visible" in tokens_css

    assert ".skip-link" in portal_css
    assert ".sr-only" in portal_css
    assert ".search-box:focus-within" in portal_css
    assert "@media (prefers-reduced-motion: reduce)" in portal_css


# ---------------------------------------------------------------------------
# In-process Playwright fixture (routes HTTP to FastAPI TestClient; no port bind)
# ---------------------------------------------------------------------------


@pytest.fixture()
def portal_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Yield ``(page, context)`` wired to an isolated in-process FastAPI ``TestClient``."""
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ENABLE_MOCK_AUTH", "true")
    monkeypatch.setenv("DEMO_DATA", "true")
    monkeypatch.setenv("USER_DATA_PATH", str(tmp_path / "a11y_portal.duckdb"))
    monkeypatch.setenv("DUCKDB_CATALOG_PATH", str(tmp_path / "missing_dict.duckdb"))
    monkeypatch.setenv("DD_API_URL", "")
    reset_connections()

    with TestClient(app) as tc:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            def _route_to_asgi(route):
                req = route.request
                parsed = urlparse(req.url)
                if parsed.netloc != "portal.test":
                    route.fulfill(status=200, content_type="text/css", body="")
                    return
                target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
                headers = {
                    k: v
                    for k, v in req.headers.items()
                    if k.lower() not in ("host", "content-length")
                }
                resp = tc.request(
                    req.method,
                    target,
                    headers=headers,
                    content=req.post_data_buffer or b"",
                )
                tc.cookies.clear()
                for raw_cookie in resp.headers.get_list("set-cookie"):
                    parsed_cookie = SimpleCookie()
                    parsed_cookie.load(raw_cookie)
                    for name, morsel in parsed_cookie.items():
                        max_age = str(morsel["max-age"] or "").strip()
                        expires = str(morsel["expires"] or "").lower()
                        if max_age == "0" or "1970" in expires:
                            context.clear_cookies(name=name)
                            continue
                        same_site = str(morsel["samesite"] or "Lax").capitalize()
                        if same_site not in ("Strict", "Lax", "None"):
                            same_site = "Lax"
                        context.add_cookies(
                            [
                                {
                                    "name": name,
                                    "value": morsel.value,
                                    "domain": "portal.test",
                                    "path": str(morsel["path"] or "/"),
                                    "httpOnly": bool(morsel["httponly"]),
                                    "secure": bool(morsel["secure"]),
                                    "sameSite": same_site,
                                }
                            ]
                        )
                resp_headers = {
                    k: v
                    for k, v in resp.headers.multi_items()
                    if k.lower() not in ("content-encoding", "transfer-encoding", "content-length", "set-cookie")
                }
                route.fulfill(status=resp.status_code, headers=resp_headers, body=resp.content)

            page.route("**/*", _route_to_asgi)
            yield page, context
            browser.close()
    reset_connections()


def _assert_clean_heading_hierarchy(page) -> None:
    """Assert page has exactly one visible ``h1`` and no skipped heading levels (e.g., h1 -> h3)."""
    levels = page.evaluate(
        """() => Array.from(document.querySelectorAll('h1, h2, h3, h4, h5, h6'))
            .filter(el => el.offsetParent !== null)
            .map(el => Number(el.tagName[1]))"""
    )
    assert levels, "Expected at least one visible heading"
    assert levels[0] == 1, f"First heading should be h1, got: {levels}"
    assert levels.count(1) == 1, f"Expected a single h1 per view, got: {levels}"
    for prev, curr in zip(levels, levels[1:]):
        assert curr <= prev + 1, f"Skipped heading level in {levels}: h{prev} -> h{curr}"


def _assert_zero_axe_violations(page, context_label: str) -> None:
    """Run ``axe-core`` WCAG 2.1 AA audit and assert zero violations."""
    result = Axe().run(page, options=AXE_TAGS)
    violations = result.response.get("violations", [])
    assert not violations, (
        f"WCAG 2.1 AA violations on {context_label}: "
        + "; ".join(f"{v['id']} ({v['impact']}, {len(v['nodes'])} nodes)" for v in violations)
    )


# ---------------------------------------------------------------------------
# Browser WCAG 2.1 AA tests
# ---------------------------------------------------------------------------


def test_signin_landmarks_skip_link_headings_locale_and_axe(portal_browser):
    """Verify SignInView landmarks, skip link focus, heading order, lang toggle, and 0 Axe violations."""
    page, _ = portal_browser
    page.goto("http://portal.test/", wait_until="networkidle")
    page.wait_for_selector("text=Sign in with Single Sign-On")

    # Document lang & title
    assert page.evaluate("() => document.documentElement.lang") == "en"
    assert "Data Portal" in page.title()

    # Landmarks
    assert page.locator("header.portal-header").count() == 1
    assert page.locator("main#main-content[tabindex='-1']").count() == 1
    assert page.locator("aside").count() == 1
    assert page.locator("footer.portal-footer").count() == 1

    # Skip link moves focus to #main-content
    skip = page.locator("a.skip-link[href='#main-content']")
    assert skip.count() == 1
    page.keyboard.press("Tab")
    assert page.evaluate("() => document.activeElement?.className") == "skip-link"
    page.keyboard.press("Enter")
    assert page.evaluate("() => document.activeElement?.id") == "main-content"

    _assert_clean_heading_hierarchy(page)
    _assert_zero_axe_violations(page, "SignInView (EN)")

    # Locale toggle updates <html lang> and translated copy
    page.get_by_role("button", name="Toggle language").click()
    assert page.evaluate("() => document.documentElement.lang") == "fr"
    page.wait_for_selector("text=Connexion unique (SSO)")
    _assert_zero_axe_violations(page, "SignInView (FR)")

    page.get_by_role("button", name="Toggle language").click()
    assert page.evaluate("() => document.documentElement.lang") == "en"


def test_reference_shelf_switches_language_with_the_portal(portal_browser):
    page, _ = portal_browser
    admin = "mock-oid-admin"
    table = "research_org.finance.grant_awards"
    upsert_preference(admin, "table", table, "recent")

    page.goto("http://portal.test/")
    page.get_by_role("button", name="Sign in with Single Sign-On").click()
    english = page.get_by_role("complementary", name="Reference shelf and quick links")
    expect(english.get_by_role("heading", name="My reference shelf")).to_be_visible()
    expect(english.get_by_role("button", name="Open", exact=True).first).to_be_visible()

    page.get_by_role("button", name="Toggle language").click()
    french = page.get_by_role("complementary", name="Étagère de référence et accès rapides")
    expect(french.get_by_role("heading", name="Mon étagère de référence")).to_be_visible()
    expect(french.get_by_role("heading", name="Définitions métier · Gouvernance des données")).to_be_visible()
    expect(french.get_by_role("button", name="Ouvrir", exact=True).first).to_be_visible()
    expect(french.get_by_text("Jeu de données", exact=True)).to_be_visible()
    remove = french.get_by_role("button", name="Retirer Grant Awards de l’étagère")
    expect(remove).to_be_visible()

    # The next shelf update reloads its content with the pinned table removed.
    delete_preference(admin, "dashboard", "db-company-okr", "pin")
    delete_preference(admin, "dashboard", "db-budget-variance", "pin")
    remove.click()
    expect(french.get_by_text("Épinglez vos tableaux de bord", exact=False)).to_be_visible()
    expect(page.get_by_text("Retiré de votre étagère.", exact=True)).to_be_visible()
    expect(french.get_by_role("button", name=re.compile(r"^Épingler ")).first).to_be_visible()

    page.get_by_role("button", name="Toggle language").click()
    expect(english.get_by_text("Pin any Power BI dashboard", exact=False)).to_be_visible()


def test_authenticated_tabs_landmarks_headings_live_regions_and_axe(portal_browser):
    """Verify landmarks, aria-current, heading hierarchy, live regions, and Axe across all tabs."""
    page, _ = portal_browser
    page.goto("http://portal.test/", wait_until="networkidle")
    page.get_by_role("button", name="Sign in with Single Sign-On").click()
    page.wait_for_selector("text=Find the right report or metric definition.")

    # Landmarks & primary nav aria-current
    assert page.locator("header.portal-header").count() == 1
    assert page.locator("nav.portal-nav[aria-label='Primary navigation']").count() == 1
    assert page.locator("main#main-content[tabindex='-1']").count() == 1
    assert page.locator("footer.portal-footer").count() == 1
    assert page.locator("nav.portal-nav button[aria-current='page']").inner_text().endswith("Home")

    # Simulator toggle aria-expanded
    sim_btn = page.get_by_role("button", name="Simulate access")
    assert sim_btn.get_attribute("aria-expanded") == "false"
    assert sim_btn.get_attribute("aria-controls") is None

    # Toast live region is present
    assert page.locator("main [role='status'][aria-live='polite']").count() >= 1

    # Audit every primary tab
    _assert_clean_heading_hierarchy(page)
    _assert_zero_axe_violations(page, "Overview tab")

    page.locator(".portal-nav button", has_text="Dashboards").click()
    page.wait_for_selector("text=Dashboards & workspaces")
    _assert_clean_heading_hierarchy(page)
    _assert_zero_axe_violations(page, "Dashboards tab")

    page.locator(".portal-nav button", has_text="Search").click()
    page.wait_for_selector("input[aria-label='Unified search query']")
    assert page.locator("main [role='status'][aria-live='polite']").count() >= 2
    _assert_clean_heading_hierarchy(page)
    _assert_zero_axe_violations(page, "Search tab")

    page.locator(".portal-nav button", has_text="Guided Helper").click()
    page.wait_for_selector("text=Where do I find X?")
    assert page.locator("aside[aria-live='polite']").count() == 1
    _assert_clean_heading_hierarchy(page)
    _assert_zero_axe_violations(page, "Guided Helper tab")

    page.locator(".portal-nav button", has_text="Stewardship").click()
    page.wait_for_selector("text=Adoption, handoffs & search coverage")
    assert page.locator("[role='progressbar'][aria-valuenow][aria-valuemin='0'][aria-valuemax='100']").count() >= 1
    _assert_clean_heading_hierarchy(page)
    _assert_zero_axe_violations(page, "Stewardship Insights tab")


def test_modals_aria_escape_and_focus_restoration(portal_browser):
    """Verify native ``<dialog>`` modals expose ARIA modal attrs, close on Escape, and restore focus."""
    page, _ = portal_browser
    page.goto("http://portal.test/", wait_until="networkidle")
    page.get_by_role("button", name="Sign in with Single Sign-On").click()
    page.wait_for_selector("text=Find the right report or metric definition.")

    # 1. Dataset Definition modal
    trigger_pill = page.locator("button.table-pill", has_text="Grant Awards").first
    trigger_pill.focus()
    trigger_pill.click()

    table_dialog = page.locator("dialog[open]")
    table_dialog.wait_for()
    assert table_dialog.get_attribute("aria-modal") == "true"
    assert table_dialog.get_attribute("aria-labelledby") == "table-dialog-title"
    page.wait_for_selector("dialog[open] >> text=award_amount_cad")
    assert table_dialog.locator("caption.sr-only").count() == 1
    assert table_dialog.locator("th[scope='col']").count() == 3

    # Initial focus placed on close button; Escape closes and restores focus to trigger pill
    page.wait_for_function("() => document.activeElement?.getAttribute('aria-label') === 'Close table preview'")
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('dialog[open]')")
    page.wait_for_function("() => document.activeElement?.classList.contains('table-pill')")

    # 2. Access Request modal (via simulator -> HR -> discoverable Finance workspace)
    page.get_by_role("button", name="Simulate access").click()
    page.locator(".simulator-bar").get_by_role("button", name="HR", exact=True).click()
    page.locator(".portal-nav button", has_text="Dashboards").click()
    page.get_by_label("Include other teams' workspaces to request access").check()
    req_btn = page.get_by_role("button", name="Request access").first
    req_btn.wait_for()
    req_btn.focus()
    req_btn.click()

    acc_dialog = page.locator("dialog[open]")
    acc_dialog.wait_for()
    assert acc_dialog.get_attribute("aria-modal") == "true"
    assert acc_dialog.get_attribute("aria-labelledby") == "access-dialog-title"
    page.wait_for_function("() => document.activeElement?.id === 'access-justification'")

    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('dialog[open]')")
    page.wait_for_function("() => document.activeElement?.textContent?.includes('Request access')")


def test_cmd_k_shortcut_focuses_search_and_respects_open_modals(portal_browser):
    """Pressing ``Control+k`` switches to Search and focuses the input unless a modal is open."""
    page, _ = portal_browser
    page.goto("http://portal.test/", wait_until="networkidle")
    page.get_by_role("button", name="Sign in with Single Sign-On").click()
    page.wait_for_selector("text=Find the right report or metric definition.")

    # When a modal dialog is open, Ctrl+K must NOT dismiss/hijack navigation
    page.locator("button.table-pill", has_text="Grant Awards").first.click()
    page.locator("dialog[open]").wait_for()
    page.keyboard.press("Control+k")
    assert page.locator("dialog[open]").count() == 1
    assert page.locator("nav.portal-nav button[aria-current='page']").inner_text().endswith("Home")
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('dialog[open]')")

    # Outside modals, Ctrl+K switches to Search and focuses Unified search query input
    page.keyboard.press("Control+k")
    search_input = page.get_by_label("Unified search query")
    search_input.wait_for()
    assert search_input.get_attribute("aria-keyshortcuts") == "Meta+k Control+k"
    page.wait_for_function(
        "() => document.activeElement?.getAttribute('aria-label') === 'Unified search query'"
    )


def test_admin_catalog_tablist_arrow_navigation_and_axe(portal_browser):
    """Verify WAI-ARIA tablist arrow/Home/End navigation, form labels, and Axe compliance in Admin Catalog."""
    page, _ = portal_browser
    page.goto("http://portal.test/", wait_until="networkidle")
    page.get_by_role("button", name="Sign in with Single Sign-On").click()
    page.locator(".portal-nav button", has_text="Stewardship").click()
    page.get_by_role("button", name="Catalog & access manager").click()
    page.wait_for_selector("text=Registered Power BI dashboards")

    tablist = page.locator("[role='tablist'][aria-label='Catalog management sections']")
    assert tablist.count() == 1
    tabs = tablist.locator("[role='tab']")
    assert tabs.count() == 4
    assert page.locator("#catalog-tab-dashboards").get_attribute("aria-selected") == "true"
    assert page.locator("#catalog-tab-dashboards").get_attribute("aria-controls") == "catalog-panel-dashboards"
    assert page.locator("[role='tabpanel']#catalog-panel-dashboards[aria-labelledby='catalog-tab-dashboards']").count() == 1

    # Explicit <label for> associations
    assert page.locator("label[for='db-name']").count() == 1
    assert page.locator("label[for='db-workspace']").count() == 1
    _assert_zero_axe_violations(page, "Admin Catalog tab")

    # ArrowRight -> Workspaces
    page.locator("#catalog-tab-dashboards").focus()
    page.keyboard.press("ArrowRight")
    assert page.locator("#catalog-tab-workspaces").get_attribute("aria-selected") == "true"
    assert page.evaluate("() => document.activeElement?.id") == "catalog-tab-workspaces"
    assert page.locator("#catalog-panel-workspaces").is_visible()

    # End -> Notices
    page.keyboard.press("End")
    assert page.locator("#catalog-tab-announcements").get_attribute("aria-selected") == "true"
    assert page.evaluate("() => document.activeElement?.id") == "catalog-tab-announcements"

    # Home -> Dashboards
    page.keyboard.press("Home")
    assert page.locator("#catalog-tab-dashboards").get_attribute("aria-selected") == "true"
    assert page.evaluate("() => document.activeElement?.id") == "catalog-tab-dashboards"

    # ArrowLeft from first tab wraps to Notices
    page.keyboard.press("ArrowLeft")
    assert page.locator("#catalog-tab-announcements").get_attribute("aria-selected") == "true"
    assert page.evaluate("() => document.activeElement?.id") == "catalog-tab-announcements"


def test_prefers_reduced_motion_css_and_canvas_loop(portal_browser):
    """Verify CSS animations disable and ``BackgroundAnimation`` stops rAF under ``prefers-reduced-motion: reduce``."""
    page, _ = portal_browser
    page.add_init_script(
        """
        window.__rafCount = 0;
        const origRaf = window.requestAnimationFrame.bind(window);
        window.requestAnimationFrame = (cb) => {
            window.__rafCount += 1;
            return origRaf(cb);
        };
        """
    )

    page.emulate_media(reduced_motion="reduce")
    page.goto("http://portal.test/", wait_until="networkidle")
    page.wait_for_selector("text=Sign in with Single Sign-On")

    assert page.evaluate("() => window.matchMedia('(prefers-reduced-motion: reduce)').matches") is True
    wash_anim = page.evaluate("() => getComputedStyle(document.querySelector('.bg-wash-1')).animationName")
    contour_anim = page.evaluate(
        "() => getComputedStyle(document.querySelector('.bg-contour-line')).animationName"
    )
    assert wash_anim == "none"
    assert contour_anim == "none"

    # Wait briefly and confirm canvas loop is NOT ticking under reduced-motion
    page.wait_for_timeout(150)
    count_reduced = page.evaluate("() => window.__rafCount")
    page.wait_for_timeout(150)
    count_reduced_later = page.evaluate("() => window.__rafCount")
    assert count_reduced == count_reduced_later == 0

    # Switching back to no-preference starts the rAF loop; switching back to reduce stops it
    page.emulate_media(reduced_motion="no-preference")
    page.wait_for_timeout(150)
    count_active = page.evaluate("() => window.__rafCount")
    assert count_active > 0

    page.emulate_media(reduced_motion="reduce")
    page.wait_for_timeout(80)
    settled = page.evaluate("() => window.__rafCount")
    page.wait_for_timeout(150)
    after_stop = page.evaluate("() => window.__rafCount")
    assert after_stop == settled
