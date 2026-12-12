"""
Browser automation manager using Playwright and Browser Use conventions.
Manages isolated persistent profiles, bounded retries, diagnostic captures, and human-in-the-loop gates.
"""
from pathlib import Path
from typing import Optional, Dict, Any
from datetime import datetime, timezone
import asyncio
try:
    from patchright.async_api import async_playwright, Browser, BrowserContext, Page
except ImportError:  # pragma: no cover
    from playwright.async_api import async_playwright, Browser, BrowserContext, Page
from playwright.async_api import async_playwright as pw_async_playwright

from app.config import settings
from app.core.logging_config import logger

class BrowserManager:
    def __init__(self, profile_name: str = "default"):
        self.profile_name = profile_name
        profile_folder = "naukri_gulf_ff" if profile_name == "naukri_gulf" else profile_name
        self.profile_dir = settings.BROWSER_PROFILES_DIR / profile_folder
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.playwright = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self.screenshot_dir = settings.LOG_DIR / "diagnostics"
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

    async def initialize(self, headless: Optional[bool] = None) -> Page:
        """Launch browser context using persistent storage for session preservation."""
        if self.page and not self.page.is_closed():
            return self.page

        use_headless = settings.BROWSER_HEADLESS if headless is None else headless

        if self.profile_name == "naukri_gulf":
            # Proven GitHub/Playwright fix for NaukriGulf HTTP/2 Akamai blocks: use Playwright Firefox
            logger.info("Initializing Playwright Firefox persistent context for profile '%s' in %s", self.profile_name, self.profile_dir)
            self.playwright = await pw_async_playwright().start()
            ff_kwargs: Dict[str, Any] = {
                "user_data_dir": str(self.profile_dir),
                "headless": use_headless,
                "timeout": settings.BROWSER_TIMEOUT_MS,
            }
            if use_headless:
                ff_kwargs["viewport"] = {"width": 1280, "height": 800}
            else:
                ff_kwargs["no_viewport"] = True
            self.context = await self.playwright.firefox.launch_persistent_context(**ff_kwargs)
            self.context.set_default_timeout(settings.BROWSER_TIMEOUT_MS)
            pages = self.context.pages
            self.page = pages[0] if pages else await self.context.new_page()
            return self.page

        launch_args = ["--disable-blink-features=AutomationControlled"]

        chrome_exe = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        launch_kwargs: Dict[str, Any] = {
            "user_data_dir": str(self.profile_dir),
            "headless": use_headless,
            "args": launch_args,
            "ignore_default_args": ["--enable-automation"],
            "timeout": settings.BROWSER_TIMEOUT_MS,
        }
        if chrome_exe.exists():
            launch_kwargs["channel"] = "chrome"
        else:
            launch_kwargs["user_agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )

        if use_headless:
            launch_kwargs["viewport"] = {"width": 1280, "height": 800}
        else:
            launch_kwargs["no_viewport"] = True

        logger.info("Initializing Playwright persistent context for profile '%s' in %s", self.profile_name, self.profile_dir)
        self.playwright = await async_playwright().start()

        self.context = await self.playwright.chromium.launch_persistent_context(**launch_kwargs)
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
        """Inspect page for visible CAPTCHA, Cloudflare Turnstile, or human verification barriers."""
        if not self.page or self.page.is_closed():
            return {"challenge_detected": False}

        current_url = (self.page.url or "").lower()
        title = (await self.page.title() or "").lower()
        try:
            visible_text = (await self.page.inner_text("body") or "").lower()
        except Exception:
            visible_text = ""

        # Check URL/title/visible text rather than raw HTML <script> tags (avoids false positives on LinkedIn)
        url_indicators = ["/checkpoint/challenge", "cf-chl", "captcha"]
        text_indicators = [
            "verify you are human",
            "additional verification required",
            "security check",
            "unusual traffic",
            "bot detection",
            "press & hold",
            "just a moment...",
        ]

        detected = [ind for ind in url_indicators if ind in current_url]
        detected.extend(ind for ind in text_indicators if ind in title or ind in visible_text)

        # Also check for visible challenge iframes/widgets
        for selector in ("iframe[src*='recaptcha']", "iframe[src*='hcaptcha']", "iframe[src*='turnstile']", "#challenge-running"):
            try:
                el = await self.page.query_selector(selector)
                if el and await el.is_visible():
                    detected.append(selector)
            except Exception:
                pass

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
