"""
Unit tests for mandatory human approval guardrails and duplicate submission prevention.
"""
import pytest
from app.database.database import SessionLocal
from app.database.models import Candidate, Job, JobSource, Application
from app.applications.approval_manager import ApprovalManager
from app.applications.submission_manager import SubmissionManager
from app.database.repositories import ApplicationRepository

@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

@pytest.mark.asyncio
async def test_submission_without_approval_is_blocked(db):
    """Test that submitting an unapproved application raises PermissionError."""
    source = db.query(JobSource).first()
    cand = db.query(Candidate).first() or Candidate(name="Test Cand", email="cand.guardrail@test.com")
    db.add(cand)
    db.commit()

    job = Job(
        source_id=source.id,
        title="Software Engineer",
        company="Strict Security Inc",
        job_url="https://example.com/job/guardrail1",
        description_raw="Desc"
    )
    db.add(job)
    db.commit()

    app = Application(
        job_id=job.id,
        candidate_id=cand.id,
        status="QUEUED_FOR_APPROVAL"
    )
    db.add(app)
    db.commit()

    # Attempting to submit must raise PermissionError
    with pytest.raises(PermissionError) as exc_info:
        await SubmissionManager.submit_application(db, app.id)
    assert "has not been explicitly approved" in str(exc_info.value)

@pytest.mark.asyncio
async def test_approval_and_submission_workflow(db):
    """Test approval transition and subsequent submission handoff."""
    source = db.query(JobSource).first()
    cand = db.query(Candidate).first()

    job = Job(
        source_id=source.id,
        title="Platform Engineer",
        company="Safe Cloud",
        job_url="https://example.com/job/guardrail2",
        description_raw="Desc"
    )
    db.add(job)
    db.commit()

    app = Application(
        job_id=job.id,
        candidate_id=cand.id,
        status="QUEUED_FOR_APPROVAL"
    )
    db.add(app)
    db.commit()

    # Approve
    approved_app = ApprovalManager.approve_application(db, app.id, approved_by="user", comments="Verified details")
    assert approved_app.status == "APPROVED"

    # Now submit (MANUAL_ASSISTED transitions to REQUIRES_MANUAL_APPLY without falsely claiming SUBMITTED)
    submitted_app = await SubmissionManager.submit_application(db, app.id, submission_method="MANUAL_ASSISTED")
    assert submitted_app.status == "REQUIRES_MANUAL_APPLY"
    assert submitted_app.applied_at is None

    # Duplicate submission attempt is tested in test_submission_manager.py
    assert submitted_app.submission_method == "MANUAL_ASSISTED"
