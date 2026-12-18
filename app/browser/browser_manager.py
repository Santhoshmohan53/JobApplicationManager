"""
Browser automation manager using Playwright and Browser Use conventions.
Manages isolated persistent profiles, profile ownership, run-lease locking,
bounded retries, diagnostic captures, and human-in-the-loop gates.
"""
from pathlib import Path
from typing import Optional, Dict, Any, List
from datetime import datetime, timezone
import asyncio
import json
import os
import threading
import time
import uuid

try:
    import msvcrt
except ImportError:  # pragma: no cover
    msvcrt = None  # type: ignore[assignment]

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

try:
    from patchright.async_api import async_playwright, Browser, BrowserContext, Page
except ImportError:  # pragma: no cover
    from playwright.async_api import async_playwright, Browser, BrowserContext, Page
from playwright.async_api import async_playwright as pw_async_playwright

from app.config import settings
from app.core.logging_config import logger


class ProfileIsolationError(RuntimeError):
    """Base error for browser profile isolation and lease violations."""


class ProfileOwnershipError(ProfileIsolationError):
    """Raised when a browser profile directory belongs to a different platform/owner."""


class ProfileLockError(ProfileIsolationError):
    """Raised when a browser profile is already locked by an active run."""


def resolve_profile_dir(profile_name: str) -> Path:
    """Resolve the canonical, isolated profile directory for a platform/profile."""
    cleaned = (profile_name or "").strip()
    if not cleaned or any(part in cleaned for part in ("..", "/", "\\")):
        raise ProfileIsolationError(f"Invalid browser profile name: {profile_name!r}")
    profile_folder = "naukri_gulf_ff" if cleaned == "naukri_gulf" else cleaned
    return (settings.BROWSER_PROFILES_DIR / profile_folder).resolve()


class ProfileLease:
    """
    Exclusive in-process and cross-process run lease for a browser profile directory.
    Verifies profile ownership via .profile_owner.json and prevents concurrent access.
    """

    _registry_guard = threading.Lock()
    _active_leases: Dict[str, Dict[str, Any]] = {}

    def __init__(
        self,
        profile_name: str,
        profile_dir: Optional[Path] = None,
        owner_id: Optional[str] = None,
        timeout: float = 0.0,
    ):
        self.profile_name = profile_name
        self.profile_dir = (profile_dir or resolve_profile_dir(profile_name)).resolve()
        self.owner_id = owner_id or profile_name
        self.timeout = max(0.0, float(timeout))
        self.lease_id = str(uuid.uuid4())
        self._lock_file = None
        self._acquired = False

    @property
    def is_acquired(self) -> bool:
        return self._acquired

    @property
    def _key(self) -> str:
        return str(self.profile_dir).lower()

    def _verify_or_claim_ownership(self) -> None:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        owner_file = self.profile_dir / ".profile_owner.json"
        if owner_file.exists():
            try:
                data = json.loads(owner_file.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ProfileOwnershipError(
                    f"Corrupted profile ownership marker in {self.profile_dir}: {exc}"
                ) from exc
            existing_profile = data.get("profile_name")
            existing_owner = data.get("owner_id")
            if existing_profile and existing_profile != self.profile_name:
                raise ProfileOwnershipError(
                    f"Profile directory {self.profile_dir} is owned by '{existing_profile}', "
                    f"cannot be used by '{self.profile_name}'."
                )
            if existing_owner and self.owner_id and existing_owner != self.owner_id:
                raise ProfileOwnershipError(
                    f"Profile directory {self.profile_dir} is owned by '{existing_owner}', "
                    f"cannot be used by '{self.owner_id}'."
                )
        else:
            payload = {
                "profile_name": self.profile_name,
                "owner_id": self.owner_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            owner_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _try_acquire_sync(self) -> bool:
        key = self._key
        with self._registry_guard:
            if key in self._active_leases:
                return False
            self._active_leases[key] = {
                "lease_id": self.lease_id,
                "profile_name": self.profile_name,
                "pid": os.getpid(),
                "acquired_at": datetime.now(timezone.utc).isoformat(),
            }

        lock_path = self.profile_dir / ".session.lock"
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        fh = None
        try:
            fh = open(lock_path, "a+b")
            fh.seek(0)
            if fh.tell() == 0 and lock_path.stat().st_size == 0:
                fh.write(b" ")
                fh.flush()
            fh.seek(0)
            if msvcrt is not None:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            elif fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            self._verify_or_claim_ownership()

            meta = json.dumps({
                "lease_id": self.lease_id,
                "profile_name": self.profile_name,
                "owner_id": self.owner_id,
                "pid": os.getpid(),
                "acquired_at": datetime.now(timezone.utc).isoformat(),
            }).encode("utf-8")
            fh.seek(1)
            fh.truncate()
            fh.write(meta)
            fh.flush()

            self._lock_file = fh
            self._acquired = True
            return True
        except ProfileOwnershipError:
            if fh is not None:
                self._unlock_fh(fh)
            with self._registry_guard:
                if self._active_leases.get(key, {}).get("lease_id") == self.lease_id:
                    self._active_leases.pop(key, None)
            raise
        except OSError:
            if fh is not None:
                try:
                    fh.close()
                except Exception:
                    pass
            with self._registry_guard:
                if self._active_leases.get(key, {}).get("lease_id") == self.lease_id:
                    self._active_leases.pop(key, None)
            return False

    @staticmethod
    def _unlock_fh(fh) -> None:
        try:
            fh.seek(0)
            if msvcrt is not None:
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            elif fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            fh.close()
        except Exception:
            pass

    async def acquire(self) -> "ProfileLease":
        if self._acquired:
            return self
        deadline = time.monotonic() + self.timeout
        while True:
            if self._try_acquire_sync():
                return self
            if time.monotonic() >= deadline:
                raise ProfileLockError(
                    f"Browser profile '{self.profile_name}' ({self.profile_dir}) is already locked by another active session."
                )
            await asyncio.sleep(0.05)

    def release(self) -> None:
        if not self._acquired and self._lock_file is None:
            return
        if self._lock_file is not None:
            self._unlock_fh(self._lock_file)
            self._lock_file = None
        key = self._key
        with self._registry_guard:
            if self._active_leases.get(key, {}).get("lease_id") == self.lease_id:
                self._active_leases.pop(key, None)
        self._acquired = False

    async def __aenter__(self) -> "ProfileLease":
        return await self.acquire()

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self.release()


_COOLDOWN_GUARD = threading.Lock()
_PLATFORM_COOLDOWNS: Dict[str, Dict[str, Any]] = {}

_GENERIC_REFUSAL_MARKERS = (
    "access denied",
    "attention required! | cloudflare",
    "cf-error-details",
    "error 1020",
    "error 1015",
    "too many requests",
    "rate limit exceeded",
    "temporarily blocked",
    "unusual traffic from your computer",
    "incapsula incident",
    "datadome",
    "px-captcha",
    "you have been blocked",
)

_PLATFORM_REFUSAL_MARKERS: Dict[str, tuple[str, ...]] = {
    "linkedin": (
        "commercial use limit",
        "request was denied",
        "you've reached the monthly limit",
        "linkedin.com/checkpoint/lg/login-submit",
    ),
    "indeed": (
        "additional verification required",
        "cloudflare",
        "ray id",
        "enable javascript and cookies to continue",
    ),
    "naukri_gulf": (
        "edgesuite.net",
        "reference #",
        "akamai",
    ),
    "foundit": (
        "incapsula",
        "request unsuccessful",
        "cloudflare",
    ),
    "monster": (
        "perimeterx",
        "datadome",
        "cloudflare",
    ),
}


def detect_platform_refusal(
    platform: str,
    url: str = "",
    status: Optional[int] = None,
    title: str = "",
    body_text: str = "",
) -> Dict[str, Any]:
    """Classify HTTP/WAF/rate-limit refusals using generic and platform-specific rules."""
    plat = (platform or "").lower().strip()
    low_url = (url or "").lower()
    low_title = (title or "").lower()
    low_body = (body_text or "").lower()
    combined = f"{low_url}\n{low_title}\n{low_body}"

    indicators: List[str] = []
    if status in (403, 429, 999):
        indicators.append(f"http_{status}")

    for marker in _GENERIC_REFUSAL_MARKERS:
        if marker in combined:
            indicators.append(marker)

    for marker in _PLATFORM_REFUSAL_MARKERS.get(plat, ()):
        if marker in combined:
            indicators.append(marker)

    # HTTP 503 counts as refusal when accompanied by WAF/rate-limit/Cloudflare text
    if status == 503 and (indicators or "service unavailable" in low_title or "just a moment" in combined):
        indicators.append("http_503")

    refused = bool(indicators)
    cooldown_seconds = 900 if status == 429 or "too many requests" in combined or "rate limit" in combined else 600
    reason = ""
    if refused:
        status_part = f"HTTP {status}" if status else "DOM/WAF"
        reason = f"Platform refusal on '{plat or 'unknown'}' ({status_part}: {', '.join(indicators[:4])})"

    return {
        "refused": refused,
        "platform": plat,
        "status_code": status,
        "indicators": indicators,
        "reason": reason,
        "cooldown_seconds": cooldown_seconds if refused else 0,
        "screenshot": None,
    }


def record_platform_refusal(platform: str, reason: str, cooldown_seconds: int = 600) -> None:
    """Place a platform in cooldown so repeated automated attempts stop immediately."""
    plat = (platform or "").lower().strip()
    if not plat:
        return
    with _COOLDOWN_GUARD:
        _PLATFORM_COOLDOWNS[plat] = {
            "platform": plat,
            "reason": reason,
            "until": time.monotonic() + max(1, int(cooldown_seconds)),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }


def is_platform_in_cooldown(platform: str) -> Optional[Dict[str, Any]]:
    """Return active cooldown info if platform is currently in refusal cooldown, else None."""
    plat = (platform or "").lower().strip()
    if not plat:
        return None
    with _COOLDOWN_GUARD:
        entry = _PLATFORM_COOLDOWNS.get(plat)
        if not entry:
            return None
        remaining = entry["until"] - time.monotonic()
        if remaining <= 0:
            _PLATFORM_COOLDOWNS.pop(plat, None)
            return None
        return {
            "platform": plat,
            "reason": entry["reason"],
            "remaining_seconds": int(remaining),
            "recorded_at": entry["recorded_at"],
        }


def clear_platform_cooldown(platform: Optional[str] = None) -> None:
    """Clear refusal cooldown for one platform or all platforms."""
    with _COOLDOWN_GUARD:
        if platform is None:
            _PLATFORM_COOLDOWNS.clear()
        else:
            _PLATFORM_COOLDOWNS.pop((platform or "").lower().strip(), None)


class BrowserManager:
    def __init__(
        self,
        profile_name: str = "default",
        owner_id: Optional[str] = None,
        lock_timeout: float = 0.0,
    ):
        self.profile_name = profile_name
        self.owner_id = owner_id or profile_name
        self.lock_timeout = lock_timeout
        self.profile_dir = resolve_profile_dir(profile_name)
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.playwright = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self._lease: Optional[ProfileLease] = None
        self.screenshot_dir = settings.LOG_DIR / "diagnostics"
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

    async def initialize(self, headless: Optional[bool] = None) -> Page:
        """Launch browser context using persistent storage for session preservation."""
        if self.page and not self.page.is_closed():
            return self.page

        if self._lease is None or not self._lease.is_acquired:
            self._lease = ProfileLease(
                profile_name=self.profile_name,
                profile_dir=self.profile_dir,
                owner_id=self.owner_id,
                timeout=self.lock_timeout,
            )
            await self._lease.acquire()

        use_headless = settings.BROWSER_HEADLESS if headless is None else headless

        try:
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
        except Exception:
            await self.close()
            raise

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

    async def check_for_platform_refusal(self, response_status: Optional[int] = None) -> Dict[str, Any]:
        """Detect platform-specific HTTP/WAF/rate-limit refusals and record cooldown."""
        if not self.page or self.page.is_closed():
            if response_status in (403, 429, 999):
                refusal = detect_platform_refusal(self.profile_name, status=response_status)
                record_platform_refusal(self.profile_name, refusal["reason"], refusal["cooldown_seconds"])
                return refusal
            return {"refused": False, "platform": self.profile_name}

        current_url = self.page.url or ""
        try:
            title = await self.page.title() or ""
        except Exception:
            title = ""
        try:
            visible_text = await self.page.inner_text("body") or ""
        except Exception:
            visible_text = ""

        refusal = detect_platform_refusal(
            platform=self.profile_name,
            url=current_url,
            status=response_status,
            title=title,
            body_text=visible_text,
        )
        if refusal["refused"]:
            shot = await self.capture_diagnostic("platform_refusal")
            refusal["screenshot"] = str(shot) if shot else None
            record_platform_refusal(self.profile_name, refusal["reason"], refusal["cooldown_seconds"])
            logger.warning("Platform refusal detected on '%s': %s", self.profile_name, refusal["reason"])
        return refusal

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
            if self._lease is not None:
                self._lease.release()
                self._lease = None
