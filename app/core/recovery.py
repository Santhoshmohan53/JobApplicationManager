"""
System recovery, state reconciliation, and crash recovery procedures.
"""
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from app.database.database import SessionLocal, check_database_integrity
from app.database.models import Application, BrowserSession, SystemEvent, ApplicationEvent, utcnow
from app.core.logging_config import logger

def reconcile_application_states() -> dict:
    """
    Examines persistent records on startup to reconcile states left interrupted
    by abnormal termination or crash.
    Any submission in progress is transitioned to REQUIRES_VERIFICATION.
    Any locked or active browser session is reset to a clean state.
    """
    logger.info("Running state reconciliation and recovery check...")
    results = {
        "reconciled_applications": 0,
        "reset_sessions": 0,
        "database_integrity": "OK"
    }

    # Verify DB integrity first
    integrity = check_database_integrity()
    results["database_integrity"] = integrity["integrity_check"]
    if integrity["integrity_check"] != "OK":
        logger.error("Database integrity warning during recovery: %s", integrity)

    with SessionLocal() as db:
        # Reconcile applications left in transient submitting states
        transient_apps = db.query(Application).filter(
            Application.status.in_(["SUBMITTING", "IN_PROGRESS", "SENDING"])
        ).all()

        for app in transient_apps:
            old_status = app.status
            app.status = "REQUIRES_VERIFICATION"
            app.updated_at = utcnow()
            
            event = ApplicationEvent(
                application_id=app.id,
                event_type="RECOVERY_RECONCILIATION",
                old_status=old_status,
                new_status="REQUIRES_VERIFICATION",
                details="Application was in transient submitting state during unexpected shutdown; marked REQUIRES_VERIFICATION for user safety."
            )
            db.add(event)
            results["reconciled_applications"] += 1
            logger.warning("Reconciled application %s from %s to REQUIRES_VERIFICATION", app.id, old_status)

        # Reset any browser sessions that were marked active/locked
        active_sessions = db.query(BrowserSession).filter(
            BrowserSession.status.in_(["ACTIVE", "LOCKED"])
        ).all()

        for s in active_sessions:
            s.status = "IDLE"
            results["reset_sessions"] += 1

        if results["reconciled_applications"] > 0 or results["reset_sessions"] > 0:
            db.commit()

        # Log system event
        evt = SystemEvent(
            event_type="SYSTEM_RECOVERY_RECONCILIATION",
            severity="INFO" if results["reconciled_applications"] == 0 else "WARNING",
            message=f"Recovery reconciliation completed: {results['reconciled_applications']} apps reconciled, {results['reset_sessions']} sessions reset."
        )
        db.add(evt)
        db.commit()

    logger.info("State reconciliation finished: %s", results)
    return results
