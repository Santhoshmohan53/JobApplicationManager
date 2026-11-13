"""
Approval Manager enforcing strict mandatory human approval per application.
Section 12: No application may be submitted without explicit user approval.
"""
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session
from app.database.models import Application, Approval, ApplicationEvent, utcnow
from app.core.logging_config import logger

class ApprovalManager:
    @staticmethod
    def approve_application(db: Session, application_id: str, approved_by: str = "user", comments: str = "") -> Application:
        """
        Record explicit user approval for an application in the QUEUED_FOR_APPROVAL state.
        Transitions status to APPROVED.
        """
        app = db.query(Application).filter(Application.id == application_id).first()
        if not app:
            raise ValueError(f"Application {application_id} not found")

        if app.status not in ["QUEUED_FOR_APPROVAL", "DRAFT"]:
            raise ValueError(f"Cannot approve application currently in status '{app.status}'. Must be QUEUED_FOR_APPROVAL.")

        # Record explicit approval decision
        approval = Approval(
            application_id=app.id,
            decision="APPROVED",
            approved_by=approved_by,
            comments=comments,
            decided_at=utcnow()
        )
        db.add(approval)

        old_status = app.status
        app.status = "APPROVED"
        app.updated_at = utcnow()

        event = ApplicationEvent(
            application_id=app.id,
            event_type="USER_APPROVAL",
            old_status=old_status,
            new_status="APPROVED",
            details=f"Explicitly approved by {approved_by}. Comments: {comments or 'None'}"
        )
        db.add(event)
        db.commit()
        db.refresh(app)
        logger.info("Application %s successfully APPROVED by %s", application_id, approved_by)
        return app

    @staticmethod
    def reject_application(db: Session, application_id: str, rejected_by: str = "user", comments: str = "") -> Application:
        """Record explicit user rejection of an application."""
        app = db.query(Application).filter(Application.id == application_id).first()
        if not app:
            raise ValueError(f"Application {application_id} not found")

        approval = Approval(
            application_id=app.id,
            decision="REJECTED",
            approved_by=rejected_by,
            comments=comments,
            decided_at=utcnow()
        )
        db.add(approval)

        old_status = app.status
        app.status = "REJECTED"
        app.updated_at = utcnow()

        event = ApplicationEvent(
            application_id=app.id,
            event_type="USER_REJECTION",
            old_status=old_status,
            new_status="REJECTED",
            details=f"Rejected by {rejected_by}. Comments: {comments or 'None'}"
        )
        db.add(event)
        db.commit()
        db.refresh(app)
        logger.info("Application %s REJECTED by %s", application_id, rejected_by)
        return app
