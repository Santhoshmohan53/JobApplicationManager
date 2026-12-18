"""
Controlled live verification for browser-session isolation, cross-process locking,
crash lock release, restart persistence, and live portal authentication checks.
"""
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.browser.browser_manager import BrowserManager, ProfileLockError
from app.browser.connectors.foundit import FounditConnector
from app.browser.connectors.indeed import IndeedConnector
from app.browser.connectors.linkedin import LinkedInConnector
from app.browser.connectors.monster import MonsterConnector
from app.browser.connectors.naukri_gulf import NaukriGulfConnector
from app.browser.session_manager import SessionManager
from app.database.database import SessionLocal


async def test_cross_process_lock_and_kill_recovery() -> dict:
    """Prove two processes cannot open the same profile concurrently, and kill() releases the lock."""
    child_code = (
        "import asyncio\n"
        "from app.browser.browser_manager import BrowserManager\n"
        "async def main():\n"
        "  bm = BrowserManager(profile_name='test_isolation_lock')\n"
        "  await bm.initialize(headless=True)\n"
        "  print('READY', flush=True)\n"
        "  await asyncio.sleep(30)\n"
        "asyncio.run(main())"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", child_code],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready_line = await asyncio.to_thread(proc.stdout.readline)
        if "READY" not in ready_line:
            stderr = proc.stderr.read() if proc.stderr else ""
            raise RuntimeError(f"Child failed to acquire profile: {ready_line!r} | {stderr}")

        # Parent must be blocked from opening the same profile
        bm_conflict = BrowserManager(profile_name="test_isolation_lock")
        blocked = False
        try:
            await bm_conflict.initialize(headless=True)
        except ProfileLockError:
            blocked = True
        finally:
            await bm_conflict.close()

        # Abruptly kill child while holding browser + OS lock
        proc.kill()
        await asyncio.to_thread(proc.wait, 5)

        # Parent must now be able to acquire the profile (allow brief Windows handle cleanup)
        bm_after_kill = BrowserManager(profile_name="test_isolation_lock", lock_timeout=2.0)
        reacquired = False
        try:
            page = await bm_after_kill.initialize(headless=True)
            reacquired = page is not None and not page.is_closed()
        finally:
            await bm_after_kill.close()

        return {
            "cross_process_blocked": blocked,
            "lock_released_after_kill": reacquired,
        }
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


async def test_simultaneous_different_platforms() -> dict:
    """Prove two different platforms can maintain isolated browser sessions simultaneously."""
    c1 = LinkedInConnector()
    c2 = NaukriGulfConnector()
    try:
        p1, p2 = await asyncio.gather(
            c1.browser_manager.initialize(headless=True),
            c2.browser_manager.initialize(headless=True),
        )
        same_dir = c1.browser_manager.profile_dir == c2.browser_manager.profile_dir
        both_open = (not p1.is_closed()) and (not p2.is_closed())
        return {
            "both_open_simultaneously": both_open,
            "isolated_profile_dirs": not same_dir,
            "linkedin_dir": str(c1.browser_manager.profile_dir),
            "naukri_gulf_dir": str(c2.browser_manager.profile_dir),
        }
    finally:
        await asyncio.gather(c1.close(), c2.close(), return_exceptions=True)


async def test_live_portal_auth_and_restart() -> dict:
    """Run check_session() against each real portal and test restart survival for any authenticated session."""
    connectors = {
        "linkedin": LinkedInConnector,
        "indeed": IndeedConnector,
        "naukri_gulf": NaukriGulfConnector,
        "foundit": FounditConnector,
        "monster": MonsterConnector,
    }
    results = {}
    for code, cls in connectors.items():
        conn = cls()
        try:
            res1 = await asyncio.wait_for(conn.check_session(), timeout=45.0)
        except Exception as exc:
            res1 = {"authenticated": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            await conn.close()

        with SessionLocal() as db:
            SessionManager.record_verified_session(db, code, res1)

        restart_verified = None
        if res1.get("authenticated") is True:
            conn2 = cls()
            try:
                res2 = await asyncio.wait_for(conn2.check_session(), timeout=45.0)
                restart_verified = bool(res2.get("authenticated") is True)
            except Exception as exc:
                restart_verified = False
                res1["restart_error"] = f"{type(exc).__name__}: {exc}"
            finally:
                await conn2.close()

        results[code] = {
            **res1,
            "restart_verified": restart_verified,
        }
    return results


async def main() -> None:
    report = {}
    report["lock_and_kill_recovery"] = await test_cross_process_lock_and_kill_recovery()
    report["simultaneous_platforms"] = await test_simultaneous_different_platforms()
    report["live_portals"] = await test_live_portal_auth_and_restart()
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())
