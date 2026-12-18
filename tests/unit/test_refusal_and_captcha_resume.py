from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.applications.submission_manager import SubmissionManager
from app.browser.applicator import (
    PAUSED_INTERVENTIONS,
    PlatformApplicator,
    SubmissionOutcome,
    cancel_paused_submission,
    get_paused_submission_info,
)
from app.browser.browser_manager import (
    clear_platform_cooldown,
    detect_platform_refusal,
    is_platform_in_cooldown,
    record_platform_refusal,
)
from app.browser.connectors.indeed import IndeedConnector
from app.database.models import Application, Base, Candidate, Job, JobSource


@pytest.fixture(autouse=True)
def _clean_registries():
    clear_platform_cooldown()
    PAUSED_INTERVENTIONS.clear()
    yield
    clear_platform_cooldown()
    PAUSED_INTERVENTIONS.clear()


def test_detect_platform_refusal_classifies_portals_and_normal_pages():
    li = detect_platform_refusal("linkedin", url="https://www.linkedin.com/jobs", status=999, body_text="Request was denied")
    assert li["refused"] is True
    assert "http_999" in li["indicators"]

    ind = detect_platform_refusal("indeed", url="https://www.indeed.com", status=403, title="Just a moment...", body_text="Cloudflare Ray ID: 123")
    assert ind["refused"] is True
    assert "http_403" in ind["indicators"]
    assert "cloudflare" in ind["indicators"]

    ng = detect_platform_refusal("naukri_gulf", body_text="Access Denied on edgesuite.net Reference #18.abc")
    assert ng["refused"] is True
    assert "edgesuite.net" in ng["indicators"]

    ok = detect_platform_refusal("linkedin", url="https://www.linkedin.com/jobs/view/123", status=200, title="Senior Engineer | LinkedIn", body_text="Apply now for this role")
    assert ok["refused"] is False
    assert ok["indicators"] == []


@pytest.mark.asyncio
async def test_cooldown_stops_repeated_connector_and_applicator_attempts(monkeypatch):
    record_platform_refusal("indeed", "Platform refusal on 'indeed' (HTTP 403: http_403)", cooldown_seconds=300)
    assert is_platform_in_cooldown("indeed") is not None

    connector = IndeedConnector()
    init_spy = AsyncMock()
    monkeypatch.setattr(connector.browser_manager, "initialize", init_spy)

    connected = await connector.connect()
    assert connected is False
    assert init_spy.await_count == 0
    assert "cooldown" in (connector.last_access_error or "").lower()

    applicator = PlatformApplicator("indeed")
    outcome = await applicator.submit(
        application_id="app-cd-1",
        job_url="https://www.indeed.com/viewjob?jk=123",
        job_title="Engineer",
        company="Acme",
        candidate={"name": "Test"},
    )
    assert outcome.status == "PLATFORM_REFUSAL"
    assert "cooldown" in outcome.message.lower()


@pytest.mark.asyncio
async def test_applicator_refusal_stops_without_browser_use_fallback(monkeypatch):
    fake_page = MagicMock()
    fake_page.url = "https://www.indeed.com/viewjob?jk=999"
    fake_page.is_closed.return_value = False
    fake_page.goto = AsyncMock(return_value=SimpleNamespace(status=403))
    fake_page.locator.return_value.wait_for = AsyncMock()

    fake_bm = MagicMock()
    fake_bm.initialize = AsyncMock(return_value=fake_page)
    fake_bm.check_for_platform_refusal = AsyncMock(return_value={
        "refused": True,
        "platform": "indeed",
        "status_code": 403,
        "reason": "Platform refusal on 'indeed' (HTTP 403: http_403)",
        "screenshot": None,
    })
    fake_bm.close = AsyncMock()

    monkeypatch.setattr("app.browser.applicator.BrowserManager", lambda profile_name: fake_bm)
    fallback_spy = AsyncMock()
    applicator = PlatformApplicator("indeed")
    monkeypatch.setattr(applicator, "_run_browser_use_apply", fallback_spy)

    outcome = await applicator.submit(
        application_id="app-ref-1",
        job_url="https://www.indeed.com/viewjob?jk=999",
        job_title="Engineer",
        company="Acme",
        candidate={"name": "Test"},
    )
    assert outcome.status == "PLATFORM_REFUSAL"
    assert fallback_spy.await_count == 0
    assert fake_bm.close.await_count == 1


@pytest.mark.asyncio
async def test_captcha_preserves_browser_session_and_resumes(monkeypatch, tmp_path):
    fake_page = MagicMock()
    fake_page.url = "https://www.linkedin.com/jobs/view/12345"
    fake_page.is_closed.return_value = False
    fake_page.goto = AsyncMock(return_value=SimpleNamespace(status=200))
    fake_page.locator.return_value.wait_for = AsyncMock()

    diag_path = tmp_path / "challenge.png"
    diag_path.write_bytes(b"png")

    fake_bm = MagicMock()
    fake_bm.page = fake_page
    fake_bm.initialize = AsyncMock(return_value=fake_page)
    fake_bm.check_for_platform_refusal = AsyncMock(return_value={"refused": False})
    # 1st call: CAPTCHA on submit; 2nd call: still active on 1st resume; 3rd call: cleared on 2nd resume
    fake_bm.check_for_captcha_or_challenge = AsyncMock(side_effect=[
        {"challenge_detected": True, "indicators": ["captcha"], "screenshot": str(diag_path)},
        {"challenge_detected": True, "indicators": ["captcha"], "screenshot": str(diag_path)},
        {"challenge_detected": False},
    ])
    fake_bm.capture_diagnostic = AsyncMock(return_value=diag_path)
    fake_bm.close = AsyncMock()

    monkeypatch.setattr("app.browser.applicator.BrowserManager", lambda profile_name: fake_bm)

    applicator = PlatformApplicator("linkedin")
    paused_outcome = await applicator.submit(
        application_id="app-cap-1",
        job_url="https://www.linkedin.com/jobs/view/12345",
        job_title="Engineer",
        company="Acme",
        candidate={"name": "Test"},
    )
    assert paused_outcome.status == "REQUIRES_VERIFICATION"
    assert paused_outcome.method == "AUTOMATED_PAUSED"
    # Browser context MUST stay open while paused
    assert fake_bm.close.await_count == 0
    assert get_paused_submission_info("app-cap-1") is not None

    # First resume attempt while CAPTCHA is still unsolved -> still preserved
    still_blocked = await PlatformApplicator.resume_paused_submission("app-cap-1")
    assert still_blocked.status == "REQUIRES_VERIFICATION"
    assert fake_bm.close.await_count == 0
    assert get_paused_submission_info("app-cap-1") is not None

    # Second resume attempt after human solves CAPTCHA -> completes & closes browser
    proof_path = tmp_path / "proof.png"
    proof_path.write_bytes(b"proof")
    monkeypatch.setattr(
        PlatformApplicator,
        "_submit_linkedin_easy_apply",
        AsyncMock(return_value=SubmissionOutcome(
            status="SUBMITTED",
            method="AUTOMATED_EASY_APPLY",
            message="Submitted after CAPTCHA resume.",
            proof_screenshot=str(proof_path),
        )),
    )
    resumed = await PlatformApplicator.resume_paused_submission("app-cap-1")
    assert resumed.status == "SUBMITTED"
    assert get_paused_submission_info("app-cap-1") is None
    assert fake_bm.close.await_count == 1


@pytest.mark.asyncio
async def test_cancel_paused_submission_closes_preserved_browser():
    fake_bm = MagicMock()
    fake_bm.close = AsyncMock()
    fake_bm.page = MagicMock()
    fake_bm.page.is_closed.return_value = False

    from app.browser.applicator import PausedSubmissionSession
    PAUSED_INTERVENTIONS["app-cancel-1"] = PausedSubmissionSession(
        application_id="app-cancel-1",
        source_code="linkedin",
        job_url="https://www.linkedin.com/jobs/view/1",
        job_title="Eng",
        company="Acme",
        candidate={},
        resume_path=None,
        cover_letter=None,
        drafted_answers=None,
        bm=fake_bm,
    )
    assert await cancel_paused_submission("app-cancel-1") is True
    assert fake_bm.close.await_count == 1
    assert await cancel_paused_submission("app-cancel-1") is False


@pytest.mark.asyncio
async def test_submission_manager_resume_application_isolated_db(monkeypatch, tmp_path):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()

    src = JobSource(code="linkedin", name="LinkedIn", base_url="https://www.linkedin.com")
    cand = Candidate(name="Jane Doe", email="jane@example.com")
    db.add_all([src, cand])
    db.flush()

    job = Job(
        source_id=src.id,
        external_job_id="li-1",
        title="Backend Engineer",
        company="Acme",
        job_url="https://www.linkedin.com/jobs/view/1",
        description_raw="Backend role",
    )
    db.add(job)
    db.flush()

    app_row = Application(
        id="app-db-resume-1",
        job_id=job.id,
        candidate_id=cand.id,
        status="REQUIRES_VERIFICATION",
    )
    db.add(app_row)
    db.commit()

    proof_path = tmp_path / "app_proof.png"
    proof_path.write_bytes(b"ok")

    from app.config import settings
    monkeypatch.setattr(settings, "SUBMISSION_STOP_BEFORE_SUBMIT", False)
    monkeypatch.setattr(
        PlatformApplicator,
        "resume_paused_submission",
        classmethod(AsyncMock(return_value=SubmissionOutcome(
            status="SUBMITTED",
            method="AUTOMATED_EASY_APPLY",
            message="Resumed and submitted.",
            proof_screenshot=str(proof_path),
        ))),
    )

    updated = await SubmissionManager.resume_application(db, "app-db-resume-1")
    assert updated.status == "SUBMITTED"
    assert updated.applied_at is not None
    assert "Resumed and submitted." in (updated.submission_result or "")
    db.close()
