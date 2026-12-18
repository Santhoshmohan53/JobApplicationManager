import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.agent.graph import discover_jobs
from app.api.routes_applications import mark_applied_copilot
from app.applications.approval_manager import ApprovalManager
from app.applications.submission_manager import DISABLED_SUBMISSION_CONNECTORS, SubmissionManager
from app.browser.applicator import SubmissionOutcome
from app.browser.connectors.base import JobSourceConnector
from app.config import settings
from app.database.models import Application, ApplicationAnswer, ApplicationEvent, Base, Candidate, Job, JobSource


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


def _seed_queued_app(db, source_code="linkedin"):
    src = JobSource(code=source_code, name=source_code.title(), base_url=f"https://www.{source_code}.com", is_active=True)
    cand = Candidate(name="Test User", email="test@example.com")
    db.add_all([src, cand])
    db.flush()

    job = Job(
        source_id=src.id,
        external_job_id=f"ext-{uuid.uuid4()}",
        title="Platform Engineer",
        company="Acme",
        job_url=f"https://www.{source_code}.com/jobs/view/100",
        description_raw="Build reliable systems.",
    )
    db.add(job)
    db.flush()

    app = Application(
        id=str(uuid.uuid4()),
        job_id=job.id,
        candidate_id=cand.id,
        status="QUEUED_FOR_APPROVAL",
    )
    db.add(app)
    db.flush()

    ans = ApplicationAnswer(
        application_id=app.id,
        question_text="Years of Python experience?",
        drafted_answer="8 years",
    )
    db.add(ans)
    db.commit()
    return app, ans


@pytest.mark.asyncio
async def test_exact_form_approval_invalidated_when_answer_changes(db_session):
    app, ans = _seed_queued_app(db_session, source_code="linkedin")
    approved = ApprovalManager.approve_application(db_session, app.id, approved_by="reviewer", comments="LGTM")
    assert approved.status == "APPROVED"

    # Mutate an answer after approval -> form hash no longer matches
    ans.final_answer = "12 years"
    db_session.commit()

    with pytest.raises(PermissionError, match="invalidated"):
        await SubmissionManager.submit_application(db_session, app.id, submission_method="AUTOMATED")

    db_session.refresh(app)
    assert app.status == "QUEUED_FOR_APPROVAL"
    events = db_session.query(ApplicationEvent).filter(ApplicationEvent.application_id == app.id).all()
    assert any(ev.event_type == "APPROVAL_INVALIDATED" for ev in events)


@pytest.mark.asyncio
async def test_false_submission_success_rejected_for_missing_or_empty_proof(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "SUBMISSION_STOP_BEFORE_SUBMIT", False)
    app, _ = _seed_queued_app(db_session, source_code="linkedin")
    ApprovalManager.approve_application(db_session, app.id, approved_by="reviewer")

    # 1. Nonexistent screenshot path must NOT mark SUBMITTED
    missing_path = str(tmp_path / "does_not_exist.png")
    monkeypatch.setattr(
        JobSourceConnector,
        "submit_application",
        AsyncMock(return_value=SubmissionOutcome(
            status="SUBMITTED",
            method="AUTOMATED_EASY_APPLY",
            message="Application submitted on LinkedIn.",
            proof_screenshot=missing_path,
        )),
    )
    res1 = await SubmissionManager.submit_application(db_session, app.id, submission_method="AUTOMATED")
    assert res1.status == "REQUIRES_VERIFICATION"
    assert res1.applied_at is None

    # 2. Empty (0-byte) screenshot file must NOT mark SUBMITTED
    empty_file = tmp_path / "empty.png"
    empty_file.write_bytes(b"")
    app.status = "APPROVED"
    db_session.commit()
    monkeypatch.setattr(
        JobSourceConnector,
        "submit_application",
        AsyncMock(return_value=SubmissionOutcome(
            status="SUBMITTED",
            method="AUTOMATED_EASY_APPLY",
            message="Application submitted on LinkedIn.",
            proof_screenshot=str(empty_file),
        )),
    )
    res2 = await SubmissionManager.submit_application(db_session, app.id, submission_method="AUTOMATED")
    assert res2.status == "REQUIRES_VERIFICATION"
    assert res2.applied_at is None

    # 3. Missing employer confirmation keyword must NOT mark SUBMITTED even with valid file
    valid_file = tmp_path / "valid.png"
    valid_file.write_bytes(b"png-bytes")
    app.status = "APPROVED"
    db_session.commit()
    monkeypatch.setattr(
        JobSourceConnector,
        "submit_application",
        AsyncMock(return_value=SubmissionOutcome(
            status="SUBMITTED",
            method="AUTOMATED_EASY_APPLY",
            message="Modal closed cleanly.",
            proof_screenshot=str(valid_file),
        )),
    )
    res3 = await SubmissionManager.submit_application(db_session, app.id, submission_method="AUTOMATED")
    assert res3.status == "REQUIRES_VERIFICATION"
    assert res3.applied_at is None


def test_mark_applied_requires_real_confirmation_or_existing_nonempty_proof(db_session, tmp_path):
    app, _ = _seed_queued_app(db_session, source_code="linkedin")
    ApprovalManager.approve_application(db_session, app.id, approved_by="reviewer")

    # Bare 5-char string or bare URL without confirmation/screenshot must fail
    with pytest.raises(HTTPException) as exc1:
        mark_applied_copilot(app.id, confirmation_text="hello", db=db_session)
    assert exc1.value.status_code == 400

    with pytest.raises(HTTPException) as exc2:
        mark_applied_copilot(app.id, evidence_url="https://example.com/job", db=db_session)
    assert exc2.value.status_code == 400

    # Real employer confirmation text succeeds
    ok = mark_applied_copilot(
        app.id,
        confirmation_text="Thank you for applying, application submitted #991",
        db=db_session,
    )
    assert ok["new_status"] == "SUBMITTED"


@pytest.mark.asyncio
async def test_monster_submission_connector_is_explicitly_disabled(db_session):
    assert "monster" in DISABLED_SUBMISSION_CONNECTORS
    app, _ = _seed_queued_app(db_session, source_code="monster")
    ApprovalManager.approve_application(db_session, app.id, approved_by="reviewer")

    res = await SubmissionManager.submit_application(db_session, app.id, submission_method="AUTOMATED")
    assert res.status == "REQUIRES_MANUAL_APPLY"
    assert res.submission_method == "MANUAL_HANDOFF"
    assert "disabled" in (res.submission_result or "").lower()


@pytest.mark.asyncio
async def test_graph_discover_jobs_uses_unified_discovery_service(monkeypatch):
    collect_mock = AsyncMock(return_value={
        "discovered_items": [{"title": "SRE", "company": "Acme", "source_code": "linkedin"}],
        "portal_reports": [],
        "errors": ["indeed: access_failed - HTTP 403"],
    })
    monkeypatch.setattr("app.services.discovery_service.collect_portal_listings", collect_mock)

    out = await discover_jobs({
        "sources": ["linkedin", "indeed"],
        "search_criteria": {"keywords": "SRE"},
        "errors": [],
    })
    assert collect_mock.await_count == 1
    assert len(out["discovered_jobs"]) == 1
    assert out["errors"] == ["indeed: access_failed - HTTP 403"]
