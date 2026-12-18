"""
Unit tests for browser-session isolation, profile ownership, run-lease locking,
and strict authentication verification.
"""
from unittest.mock import AsyncMock, MagicMock
import pytest

from app.browser.browser_manager import (
    BrowserManager,
    ProfileIsolationError,
    ProfileLease,
    ProfileLockError,
    ProfileOwnershipError,
    resolve_profile_dir,
)
from app.browser.connectors.foundit import FounditConnector
from app.browser.connectors.indeed import IndeedConnector
from app.browser.connectors.linkedin import LinkedInConnector
from app.browser.connectors.monster import MonsterConnector
from app.browser.connectors.naukri_gulf import NaukriGulfConnector
from app.browser.session_manager import SessionManager
from app.database.database import SessionLocal
from app.database.models import BrowserSession, JobSource


def _mock_page(url: str, content: str = "", title: str = "", locator_count: int = 0):
    page = MagicMock()
    page.url = url
    page.is_closed.return_value = False
    page.goto = AsyncMock(return_value=MagicMock(status=200))
    page.title = AsyncMock(return_value=title)
    page.content = AsyncMock(return_value=content)
    page.inner_text = AsyncMock(return_value="")
    page.query_selector = AsyncMock(return_value=None)

    loc = MagicMock()
    loc.count = AsyncMock(return_value=locator_count)
    page.locator = MagicMock(return_value=loc)
    return page


def _attach_mock_browser(connector, page, cookies=None):
    bm = MagicMock()
    bm.initialize = AsyncMock(return_value=page)
    bm.check_for_captcha_or_challenge = AsyncMock(return_value={"challenge_detected": False})
    ctx = MagicMock()
    ctx.cookies = AsyncMock(return_value=cookies or [])
    bm.context = ctx
    connector.browser_manager = bm


def test_resolve_profile_dir_isolation(tmp_path, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "BROWSER_PROFILES_DIR", tmp_path)
    assert resolve_profile_dir("linkedin") == (tmp_path / "linkedin").resolve()
    assert resolve_profile_dir("naukri_gulf") == (tmp_path / "naukri_gulf_ff").resolve()

    with pytest.raises(ProfileIsolationError):
        resolve_profile_dir("../escape")


@pytest.mark.asyncio
async def test_profile_lease_ownership_and_concurrency(tmp_path):
    profile_dir = tmp_path / "linkedin"
    lease1 = ProfileLease("linkedin", profile_dir=profile_dir, owner_id="linkedin")
    await lease1.acquire()
    try:
        # Concurrent access to same profile must fail immediately with ProfileLockError
        lease_concurrent = ProfileLease("linkedin", profile_dir=profile_dir, owner_id="linkedin")
        with pytest.raises(ProfileLockError):
            await lease_concurrent.acquire()
    finally:
        lease1.release()

    # After release, a different platform/owner claiming the same dir must fail ownership check
    lease_wrong_owner = ProfileLease("indeed", profile_dir=profile_dir, owner_id="indeed")
    with pytest.raises(ProfileOwnershipError):
        await lease_wrong_owner.acquire()


@pytest.mark.asyncio
async def test_linkedin_rejects_login_redirect_containing_feed():
    conn = LinkedInConnector()
    page = _mock_page(
        url="https://www.linkedin.com/login?session_redirect=https%3A%2F%2Fwww.linkedin.com%2Ffeed",
        content="<html><body>Sign in</body></html>",
    )
    _attach_mock_browser(conn, page, cookies=[])
    result = await conn.authenticate()
    assert result["authenticated"] is False
    assert conn.is_authenticated is False


@pytest.mark.asyncio
async def test_linkedin_accepts_feed_with_li_at_cookie():
    conn = LinkedInConnector()
    page = _mock_page(url="https://www.linkedin.com/feed/", content="<html><body>Feed</body></html>")
    _attach_mock_browser(conn, page, cookies=[{"name": "li_at", "value": "secret-session-cookie"}])
    result = await conn.authenticate()
    assert result["authenticated"] is True
    assert conn.is_authenticated is True


@pytest.mark.asyncio
async def test_indeed_and_monster_reject_blank_page_without_login_text():
    indeed = IndeedConnector()
    _attach_mock_browser(indeed, _mock_page(url="https://www.indeed.com/account", content="<html><body></body></html>"))
    res_indeed = await indeed.authenticate()
    assert res_indeed["authenticated"] is False
    assert indeed.is_authenticated is False

    monster = MonsterConnector()
    _attach_mock_browser(monster, _mock_page(url="https://www.monster.com/profile", content="<html><body>Loading...</body></html>"))
    res_monster = await monster.authenticate()
    assert res_monster["authenticated"] is False
    assert monster.is_authenticated is False


@pytest.mark.asyncio
async def test_indeed_and_monster_accept_positive_account_markers():
    indeed = IndeedConnector()
    _attach_mock_browser(
        indeed,
        _mock_page(url="https://www.indeed.com/account", content="<html><body>Account settings | Sign out</body></html>"),
    )
    assert (await indeed.authenticate())["authenticated"] is True

    monster = MonsterConnector()
    _attach_mock_browser(
        monster,
        _mock_page(url="https://www.monster.com/profile", content="<html><body>My Profile | Log out</body></html>"),
    )
    assert (await monster.authenticate())["authenticated"] is True


@pytest.mark.asyncio
async def test_foundit_and_naukri_gulf_reject_login_redirects():
    foundit = FounditConnector()
    _attach_mock_browser(
        foundit,
        _mock_page(url="https://www.founditgulf.com/rio/login?redirect=/seeker/profile", content="<html><body>Welcome</body></html>"),
    )
    assert (await foundit.authenticate())["authenticated"] is False

    naukri = NaukriGulfConnector()
    _attach_mock_browser(
        naukri,
        _mock_page(url="https://www.naukrigulf.com/jobseeker/login", content="<html><body>My Profile</body></html>"),
        cookies=[],
    )
    assert (await naukri.authenticate())["authenticated"] is False


def test_session_manager_records_only_verified_auth(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.config import settings
    from app.database.models import Base

    monkeypatch.setattr(settings, "BROWSER_PROFILES_DIR", tmp_path)
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine)

    with TestSession() as db:
        src = JobSource(code="linkedin", name="LinkedIn", base_url="https://www.linkedin.com")
        db.add(src)
        db.commit()

        sess_fail = SessionManager.record_verified_session(db, "linkedin", {"authenticated": False, "reason": "Redirected to login"})
        assert sess_fail.is_logged_in is False
        assert sess_fail.status == "EXPIRED"

        sess_ok = SessionManager.record_verified_session(db, "linkedin", {"authenticated": True, "user": "Session active"})
        assert sess_ok.is_logged_in is True
        assert sess_ok.status == "ACTIVE"
        assert sess_ok.profile_dir == str((tmp_path / "linkedin").resolve())
