"""
Integration tests for Playwright browser framework and diagnostics.
"""
import pytest
from app.browser.browser_manager import BrowserManager

@pytest.mark.asyncio
async def test_browser_initialization_and_close():
    """Verify Chromium launches with persistent profile and closes cleanly."""
    bm = BrowserManager(profile_name="test_runner")
    try:
        page = await bm.initialize()
        assert page is not None
        assert not page.is_closed()
        
        # Test basic navigation to a data URL (offline, no external network needed)
        await page.goto("data:text/html,<html><body><h1>Job App Manager Test</h1></body></html>")
        content = await page.content()
        assert "Job App Manager Test" in content

        # Test diagnostic screenshot capture
        diag_path = await bm.capture_diagnostic("test_snapshot")
        assert diag_path is not None
        assert diag_path.exists()
    finally:
        await bm.close()
        assert bm.page is None
