from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def live_server(tmp_path_factory: pytest.TempPathFactory):
    tmp_dir = tmp_path_factory.mktemp("e2e")
    port = _free_port()
    env = os.environ.copy()
    env.update(
        {
            "ENVIRONMENT": "development",
            "ENABLE_MOCK_AUTH": "true",
            "DEMO_DATA": "true",
            "USER_DATA_PATH": str(tmp_dir / "e2e_portal.duckdb"),
            "DUCKDB_CATALOG_PATH": str(tmp_dir / "missing_dict.duckdb"),
            "DD_API_URL": "",
        }
    )
    root = str(Path(__file__).resolve().parent.parent)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "src.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 15
    import urllib.request

    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/health/ready", timeout=1) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.25)
    else:
        proc.terminate()
        raise RuntimeError("Live server did not become ready in time.")

    yield url
    proc.terminate()
    proc.wait(timeout=5)


def test_portal_editorial_ui_end_to_end(live_server: str):
    console_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        page.goto(live_server, wait_until="networkidle")

        # Verify editorial warm paper background (#FAF7F0 -> rgb(250, 247, 240))
        bg = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
        assert bg == "rgb(250, 247, 240)"

        # Verify dynamic background animation, product description, and clean non-technical Sign-In copy
        assert page.locator(".bg-canvas").is_visible()
        page.wait_for_selector("text=Everything you need to work with data confidently")
        signin_text = page.locator("body").inner_text().lower()
        for forbidden in ("kubernetes", "push-down entra rbac", "data-platform"):
            assert forbidden not in signin_text, f"Found unexpected technical term '{forbidden}' on Sign-In page"

        # Sign in as Portal Administrator via SSO button
        page.get_by_role("button", name="Sign in with Single Sign-On").click()
        page.wait_for_selector("text=Find the right report or metric definition.")
        assert page.locator(".bg-canvas").is_visible()
        page.wait_for_selector("text=Everything you need to work with data confidently")
        home_text = page.locator("body").inner_text().lower()
        for forbidden in ("kubernetes", "push-down entra rbac", "data-platform"):
            assert forbidden not in home_text, f"Found unexpected technical term '{forbidden}' on Home page"

        # Inspect a linked dataset definition in native <dialog>
        page.locator("button.table-pill", has_text="Grant Awards").first.click()
        page.wait_for_selector("dialog[open] >> text=award_amount_cad")
        assert page.locator("dialog[open]").inner_text().find("award_amount_cad") >= 0
        page.get_by_role("button", name="Close table preview").click()

        # Activate Role Preview Simulator and preview HR view
        page.get_by_role("button", name="Simulate access").click()
        page.locator(".simulator-bar").get_by_role("button", name="HR", exact=True).click()
        page.wait_for_selector("text=Workforce Headcount & Positions")

        # Verify Dashboards tab shows HR workspace only by default, and discoverable toggle shows Finance
        page.locator(".portal-nav button", has_text="Dashboards").click()
        page.wait_for_selector("text=People & Culture (Confidential HR)")
        page.get_by_label("Include other teams' workspaces to request access").check()
        page.wait_for_selector("text=Finance & Grant Administration")

        # Reset back to full role view
        page.get_by_role("button", name="Reset view", exact=True).click()
        page.wait_for_selector("text=Platform FinOps & Reliability")

        # Navigate to Search and search "grant"
        page.locator(".portal-nav button", has_text="Search").click()
        search_input = page.get_by_label("Unified search query")
        search_input.fill("grant")
        page.locator("form.search-box button[type='submit']").click()
        page.wait_for_selector("text=Grant Budget & Encumbrance Variance")
        page.wait_for_selector("text=Grant Awards")

        # Navigate to Guided Helper
        page.locator(".portal-nav button", has_text="Guided Helper").click()
        page.locator("#assistant-question").fill("grant budget encumbrance variance")
        page.get_by_role("button", name="Find matching resources").click()
        page.wait_for_selector("text=Grant Budget & Encumbrance Variance")

        # Verify dark theme toggle updates data-theme and background
        page.get_by_role("button", name="Dark").click()
        page.wait_for_function("() => document.documentElement.dataset.theme === 'dark'")
        page.get_by_role("button", name="System").click()
        page.wait_for_function("() => document.documentElement.dataset.theme === 'system'")

        # Toggle French locale and verify active tab + form input preserved across EN -> FR -> EN
        page.get_by_role("button", name="Toggle language").click()
        page.wait_for_selector("text=Où trouver une information ?")
        assert page.locator("#assistant-question").input_value() == "grant budget encumbrance variance"
        page.get_by_role("button", name="Changer de langue").click()
        page.wait_for_selector("text=Where are you trying to look?")
        assert page.locator("#assistant-question").input_value() == "grant budget encumbrance variance"

        # Open Stewardship & Insights (Analytics + Catalog Manager + Company Branding)
        page.locator(".portal-nav button", has_text="Stewardship").click()
        page.wait_for_selector("text=Adoption, handoffs & search coverage")
        page.get_by_role("button", name="Queue Databricks sync").click()
        page.wait_for_selector("text=Queued util-")

        page.get_by_role("button", name="Catalog & access manager").click()
        page.wait_for_selector("text=Registered Power BI dashboards")

        page.get_by_role("button", name="Company branding").click()
        page.wait_for_selector("text=Company branding & WCAG AA contrast")

        # Verify Admin French localization
        page.get_by_role("button", name="Toggle language").click()
        page.wait_for_selector("text=Image de marque et contraste WCAG AA")
        page.get_by_role("button", name="Catalogue et accès").click()
        page.wait_for_selector("text=Tableaux de bord Power BI enregistrés")
        page.get_by_role("button", name="Changer de langue").click()

        browser.close()

    assert page_errors == [], f"Uncaught page errors: {page_errors}"
    assert console_errors == [], f"Console errors: {console_errors}"
