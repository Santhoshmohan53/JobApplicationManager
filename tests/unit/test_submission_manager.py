"""Unit tests for real multi-platform SubmissionManager behavior."""
import asyncio
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.applications.approval_manager import ApprovalManager
from app.applications.submission_manager import SubmissionManager
from app.browser.applicator import SubmissionOutcome
from app.database.database import Base
from app.database.models import Application, Candidate, Job, JobSource


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def _seed_application(db, source_code="linkedin", status="APPROVED"):
    src = JobSource(code=source_code, name=source_code.title(), base_url="https://example.org", is_active=True)
    db.add(src)
    cand = Candidate(name="Santhosh Pillai", email="s@example.com", phone="+971500000000", location="Dubai, UAE")
    db.add(cand)
    db.flush()

    job = Job(
        source_id=src.id,
        external_job_id=f"ext-{uuid.uuid4()}",
        title="Procurement Manager",
        company="Test Corp",
        location="Dubai, UAE",
        job_url=f"https://www.{source_code}.com/jobs/view/12345",
        description_raw="Lead procurement.",
    )
    db.add(job)
    db.flush()

    app = Application(
        id=str(uuid.uuid4()),
        job_id=job.id,
        candidate_id=cand.id,
        status="QUEUED_FOR_APPROVAL" if status == "APPROVED" else status,
    )
    db.add(app)
    db.commit()
    if status == "APPROVED":
        app = ApprovalManager.approve_application(db, app.id, approved_by="test_user")
    return app


def test_unapproved_application_raises_permission_error(db_session):
    app = _seed_application(db_session, status="QUEUED_FOR_APPROVAL")
    with pytest.raises(PermissionError):
        asyncio.run(SubmissionManager.submit_application(db_session, app.id, submission_method="AUTOMATED"))


def test_manual_assisted_never_marks_submitted(db_session):
    app = _seed_application(db_session, status="APPROVED")
    updated = asyncio.run(SubmissionManager.submit_application(db_session, app.id, submission_method="MANUAL_ASSISTED"))
    assert updated.status == "REQUIRES_MANUAL_APPLY"
    assert updated.applied_at is None


@pytest.mark.parametrize("source_code", ["linkedin", "indeed", "naukri_gulf", "foundit"])
def test_automated_submission_verified_sets_submitted(db_session, monkeypatch, tmp_path, source_code):
    from app.config import settings
    monkeypatch.setattr(settings, "SUBMISSION_STOP_BEFORE_SUBMIT", False)
    app = _seed_application(db_session, source_code=source_code, status="APPROVED")
    proof_file = tmp_path / f"{app.id}.png"
    proof_file.write_bytes(b"png-proof-bytes")

    async def fake_submit(self, **kwargs):
        return SubmissionOutcome(
            status="SUBMITTED",
            method="AUTOMATED_BROWSER_USE",
            message=f"Application submitted and confirmed on {source_code}",
            proof_screenshot=str(proof_file),
        )

    from app.browser.connectors.base import JobSourceConnector
    monkeypatch.setattr(JobSourceConnector, "submit_application", fake_submit)

    updated = asyncio.run(SubmissionManager.submit_application(db_session, app.id, submission_method="AUTOMATED"))
    assert updated.status == "SUBMITTED"
    assert updated.applied_at is not None
    assert str(proof_file) in updated.submission_result


def test_stop_before_submit_blocks_submitted_state(db_session, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "SUBMISSION_STOP_BEFORE_SUBMIT", True)
    app = _seed_application(db_session, source_code="linkedin", status="APPROVED")

    async def fake_submit(self, **kwargs):
        return SubmissionOutcome(
            status="SUBMITTED",
            method="AUTOMATED_EASY_APPLY",
            message="Simulated submit",
            proof_screenshot=f"logs/submissions/{app.id}.png",
        )

    from app.browser.connectors.base import JobSourceConnector
    monkeypatch.setattr(JobSourceConnector, "submit_application", fake_submit)

    updated = asyncio.run(SubmissionManager.submit_application(db_session, app.id, submission_method="AUTOMATED"))
    assert updated.status == "REQUIRES_VERIFICATION"
    assert updated.applied_at is None


def test_automated_external_ats_sets_requires_manual_apply(db_session, monkeypatch):
    app = _seed_application(db_session, source_code="indeed", status="APPROVED")

    async def fake_submit(self, **kwargs):
        return SubmissionOutcome(
            status="REQUIRES_MANUAL_APPLY",
            method="MANUAL_HANDOFF",
            message="Redirects to external company ATS.",
        )

    from app.browser.connectors.base import JobSourceConnector
    monkeypatch.setattr(JobSourceConnector, "submit_application", fake_submit)

    updated = asyncio.run(SubmissionManager.submit_application(db_session, app.id, submission_method="AUTOMATED"))
    assert updated.status == "REQUIRES_MANUAL_APPLY"
    assert updated.applied_at is None
