from __future__ import annotations

import os
import pytest


pytestmark = pytest.mark.skipif(
    not os.getenv("ARH_E2E_BASE_URL"),
    reason="Set ARH_E2E_BASE_URL (e.g. http://localhost:8080) to execute Playwright browser E2E tests.",
)


def test_frontend_loads_and_renders_responsive_layout():
    from playwright.sync_api import sync_playwright

    base_url = os.environ["ARH_E2E_BASE_URL"].rstrip("/")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(base_url, wait_until="networkidle")
        assert "Academic Repository Harvester" in page.title()
        # Verify no horizontal overflow on mobile viewport
        page.set_viewport_size({"width": 390, "height": 844})
        overflow = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
        assert overflow is True
        browser.close()
