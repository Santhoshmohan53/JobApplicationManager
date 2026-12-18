"""
One-time interactive login helper for persistent Playwright browser profiles.
Opens a visible Chromium window for the requested platform(s) so the user can
sign in (and complete any 2FA or verification challenge) once. Saved cookies
remain in data/browser_profiles/<source_code> for headless automation.

Usage:
    python scripts/login_platform.py --source linkedin
    python scripts/login_platform.py --source all
"""
import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.browser.browser_manager import BrowserManager
from app.browser.session_manager import SessionManager
from app.database.database import SessionLocal

LOGIN_URLS = {
    "linkedin": "https://www.linkedin.com/login",
    "indeed": "https://secure.indeed.com/auth",
    "naukri_gulf": "https://www.naukrigulf.com/jobseeker/login",
    "foundit": "https://www.founditgulf.com/rio/login",
}


async def login_single_platform(source_code: str, non_interactive: bool = False) -> None:
    """Open a visible browser window for the user to log in and persist session cookies."""
    url = LOGIN_URLS.get(source_code)
    if not url:
        raise ValueError(f"Unsupported source '{source_code}'. Choose from: {', '.join(LOGIN_URLS)}")

    bm = BrowserManager(profile_name=source_code)
    print(f"\n[{source_code}] Opening visible Chromium window at {url} ...")
    page = await bm.initialize(headless=False)
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if not non_interactive:
            print(
                f"[{source_code}] Complete your login (and any 2FA/verification) in the browser window.\n"
                f"[{source_code}] When finished, press ENTER here to save the session and close..."
            )
            await asyncio.to_thread(input)
        with SessionLocal() as db:
            SessionManager.record_session_activity(
                db, source_code=source_code, status="IDLE", is_logged_in=False
            )
    finally:
        await bm.close()

    with SessionLocal() as db:
        auth_result = await SessionManager.verify_and_record_live_session(db, source_code=source_code)

    if auth_result.get("authenticated"):
        print(f"[{source_code}] Verified authenticated session saved to data/browser_profiles/{source_code}.")
    else:
        print(
            f"[{source_code}] WARNING: Login was NOT verified ({auth_result.get('reason', 'not signed in')}). "
            f"Session marked is_logged_in=False."
        )


async def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive login for JobApplicationManager platforms.")
    parser.add_argument(
        "--source",
        required=True,
        choices=[*LOGIN_URLS.keys(), "all"],
        help="Platform code or 'all'",
    )
    parser.add_argument("--non-interactive", action="store_true", help="Exit immediately after opening page (for testing).")
    args = parser.parse_args()

    sources = list(LOGIN_URLS.keys()) if args.source == "all" else [args.source]
    for src in sources:
        await login_single_platform(src, non_interactive=args.non_interactive)


if __name__ == "__main__":
    asyncio.run(main())
