"""
Recovery and resilience tests:
- Online database backups
- Point-in-time restores
- State reconciliation after abnormal shutdown
"""
import pytest
from pathlib import Path
from app.database.database import SessionLocal, check_database_integrity
from app.database.models import Application, Job, Candidate, JobSource, BrowserSession
from app.services.backup_service import BackupService
from app.core.recovery import reconcile_application_states

@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

def test_backup_and_restore(db):
    """Verify backup creation, file presence, and integrity."""
    backup_path = BackupService.create_backup(note="recovery_test")
    assert backup_path.exists()
    assert backup_path.stat().st_size > 0

    # Test restore
    success = BackupService.restore_backup(backup_path)
    assert success is True
    integrity = check_database_integrity()
    assert integrity["integrity_check"] == "OK"

def test_crash_recovery_state_reconciliation(db):
    """
    Simulate an unexpected crash occurring mid-submission:
    Application is left in 'SUBMITTING' state.
    On startup/reconciliation, it must be safely transitioned to 'REQUIRES_VERIFICATION'.
    """
    source = db.query(JobSource).first()
    cand = db.query(Candidate).first()

    job = Job(
        source_id=source.id,
        title="Site Reliability Engineer",
        company="Resilience Corp",
        job_url="https://example.com/job/crash-recovery",
        description_raw="Desc"
    )
    db.add(job)
    db.commit()

    # Simulate crashed state
    crashed_app = Application(
        job_id=job.id,
        candidate_id=cand.id,
        status="SUBMITTING"
    )
    db.add(crashed_app)

    # Simulate locked browser session
    locked_session = BrowserSession(
        source_id=source.id,
        session_name="crashed_session",
        profile_dir="dummy",
        status="LOCKED"
    )
    db.add(locked_session)
    db.commit()

    # Run recovery reconciliation
    results = reconcile_application_states()
    assert results["reconciled_applications"] >= 1
    assert results["reset_sessions"] >= 1

    # Verify state in DB
    db.refresh(crashed_app)
    assert crashed_app.status == "REQUIRES_VERIFICATION"
    db.refresh(locked_session)
    assert locked_session.status == "IDLE"
