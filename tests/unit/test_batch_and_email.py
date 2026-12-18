"""
Unit tests for batch one-click approval endpoint and recruiter email extraction/sending guards.
"""
from fastapi.testclient import TestClient

from app.config import settings
from app.database.database import SessionLocal
from app.database.models import Application, ApplicationEvent, Candidate, Job, JobScore, JobSource
from app.main import app
from app.services.email_applicant import (
    check_daily_email_quota,
    extract_application_emails,
    record_email_submission,
    send_application_email,
)


def test_extract_application_emails_filters_noise_and_prioritizes_recruiting():
    text = (
        "Apply via mailto:careers@acmegulf.ae or contact jane.doe@acmegulf.ae. "
        "Ignore noreply@acmegulf.ae, privacy@acmegulf.ae, fake@example.com, "
        "jobs@linkedin.com, and alerts@indeed.com."
    )
    emails = extract_application_emails(text)
    assert emails == ["careers@acmegulf.ae", "jane.doe@acmegulf.ae"]


def test_unlimited_email_quota_when_zero(monkeypatch):
    with SessionLocal() as db:
        monkeypatch.setattr(settings, "EMAIL_DAILY_LIMIT", 0)
        allowed, reason = check_daily_email_quota(db)
        assert allowed is True
        assert reason == "unlimited"


def test_email_sender_fails_safely_when_disabled_or_missing_secret(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_ENABLED", False)
    res = send_application_email("hr@acmegulf.ae", "Application", "Hello")
    assert res["status"] == "FAILED"
    assert "EMAIL_ENABLED" in res["error"]

    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    monkeypatch.setattr(settings, "EMAIL_SENDER", "santhoshmohan53@gmail.com")
    monkeypatch.setattr("app.services.email_applicant.keyring.get_password", lambda *a, **kw: None)
    res2 = send_application_email("hr@acmegulf.ae", "Application", "Hello")
    assert res2["status"] == "FAILED"
    assert "Windows Credential Manager" in res2["error"]


def test_batch_approve_endpoint_approves_eligible_and_skips_quarantined():
    with SessionLocal() as db:
        src = db.query(JobSource).filter(JobSource.code == "linkedin").first()
        cand = Candidate(name="Batch Tester", email="batch.tester@example.com")
        db.add(cand)
        db.commit()

        job_ok = Job(
            source_id=src.id,
            title="Procurement Manager",
            company="Batch Gulf Co",
            job_url="https://example.com/job/batch-ok",
            description_raw="Procurement Manager Dubai",
        )
        job_bad = Job(
            source_id=src.id,
            title="Senior Buyer",
            company="Batch Gulf Co 2",
            job_url="https://example.com/job/batch-bad",
            description_raw="Blocked",
        )
        db.add_all([job_ok, job_bad])
        db.commit()

        db.add(JobScore(job_id=job_ok.id, candidate_id=cand.id, overall_score=85.0, is_eligible=True, score_explanation="Good"))
        app_ok = Application(job_id=job_ok.id, candidate_id=cand.id, status="QUEUED_FOR_APPROVAL")
        app_bad = Application(job_id=job_bad.id, candidate_id=cand.id, status="BLOCKED_HOLD")
        db.add_all([app_ok, app_bad])
        db.commit()
        ok_id, bad_id = app_ok.id, app_bad.id

    client = TestClient(app)
    resp = client.post(
        "/api/applications/batch-approve",
        json={"application_ids": [ok_id, bad_id], "comments": "Approved in batch"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["approved_count"] == 1
    assert data["skipped_count"] == 1
    assert data["approved"][0]["application_id"] == ok_id
    assert data["skipped"][0]["application_id"] == bad_id

    with SessionLocal() as db:
        refreshed = db.query(Application).filter(Application.id == ok_id).first()
        assert refreshed.status == "APPROVED"
        record_email_submission(
            db,
            refreshed,
            {"status": "SUBMITTED", "recipient": "hr@batchgulf.ae", "message_id": "<msg-1@gmail.com>"},
        )
        assert refreshed.status == "SUBMITTED"
        assert refreshed.submission_method == "AUTOMATED_EMAIL"
        assert "<msg-1@gmail.com>" in refreshed.submission_result
