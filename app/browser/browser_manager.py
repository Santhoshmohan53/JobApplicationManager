"""
Browser automation manager using Playwright and Browser Use conventions.
Manages isolated persistent profiles, bounded retries, diagnostic captures, and human-in-the-loop gates.
"""
from pathlib import Path
from typing import Optional, Dict, Any
from datetime import datetime, timezone
import asyncio
from playwright.async_api import async_playwright, Browser, BrowserContext, Page

from app.config import settings
from app.core.logging_config import logger

class BrowserManager:
    def __init__(self, profile_name: str = "default"):
        self.profile_name = profile_name
        self.profile_dir = settings.BROWSER_PROFILES_DIR / profile_name
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.playwright = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self.screenshot_dir = settings.LOG_DIR / "diagnostics"
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

    async def initialize(self) -> Page:
        """Launch browser context using persistent storage for session preservation."""
        if self.page and not self.page.is_closed():
            return self.page

        logger.info("Initializing Playwright persistent context for profile '%s' in %s", self.profile_name, self.profile_dir)
        self.playwright = await async_playwright().start()

        self.context = await self.playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            headless=settings.BROWSER_HEADLESS,
            viewport={"width": 1280, "height": 800},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            timeout=settings.BROWSER_TIMEOUT_MS
        )
        self.context.set_default_timeout(settings.BROWSER_TIMEOUT_MS)

        pages = self.context.pages
        self.page = pages[0] if pages else await self.context.new_page()
        return self.page

    async def capture_diagnostic(self, action_name: str) -> Optional[Path]:
        """Capture screenshot and DOM snapshot upon failure for diagnostics."""
        if not self.page or self.page.is_closed():
            return None
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        screenshot_path = self.screenshot_dir / f"{self.profile_name}_{action_name}_{timestamp}.png"
        try:
            await self.page.screenshot(path=str(screenshot_path), full_page=True)
            logger.info("Diagnostic screenshot saved to %s", screenshot_path)
            return screenshot_path
        except Exception as e:
            logger.warning("Failed to capture diagnostic screenshot: %s", e)
            return None

    async def check_for_captcha_or_challenge(self) -> Dict[str, Any]:
        """Inspect page for CAPTCHA, Cloudflare Turnstile, or human verification barriers."""
        if not self.page or self.page.is_closed():
            return {"challenge_detected": False}

        content = (await self.page.content()).lower()
        captcha_indicators = [
            "recaptcha", "hcaptcha", "cf-turnstile", "challenge-platform",
            "verify you are human", "security check", "unusual traffic",
            "bot detection", "press & hold", "arkoselabs"
        ]
        detected = [ind for ind in captcha_indicators if ind in content]
        if detected:
            diag_file = await self.capture_diagnostic("captcha_detected")
            logger.warning("Human verification challenge detected: %s. Halting for user intervention.", detected)
            return {
                "challenge_detected": True,
                "indicators": detected,
                "screenshot": str(diag_file) if diag_file else None,
                "manual_intervention_required": True
            }
        return {"challenge_detected": False}

    async def close(self):
        """Cleanly close context and Playwright instance."""
        try:
            if self.context:
                await self.context.close()
            if self.playwright:
                await self.playwright.stop()
        except Exception as e:
            logger.warning("Error during browser close: %s", e)
        finally:
            self.page = None
            self.context = None
            self.playwright = None
