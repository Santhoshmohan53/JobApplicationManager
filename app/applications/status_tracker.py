"""
Application Status and Follow-up Tracker.
Maintains auditable history and scheduled follow-up tasks.
"""
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from sqlalchemy.orm import Session

from app.database.models import Application, ApplicationEvent, FollowUp, utcnow
from app.core.logging_config import logger

VALID_STATUSES = {
    "DRAFT", "QUEUED_FOR_APPROVAL", "APPROVED", "SUBMITTED",
    "REQUIRES_VERIFICATION", "REJECTED", "INTERVIEW", "OFFER", "WITHDRAWN",
    "BLOCKED_HOLD", "NEEDS_USER_INPUT",
}

class StatusTracker:
    @staticmethod
    def transition_status(db: Session, application_id: str, new_status: str, details: str = "") -> Application:
        if new_status not in VALID_STATUSES:
            raise ValueError(f"Invalid status '{new_status}'. Must be one of: {VALID_STATUSES}")

        app = db.query(Application).filter(Application.id == application_id).first()
        if not app:
            raise ValueError(f"Application {application_id} not found")

        old_status = app.status
        app.status = new_status
        app.updated_at = utcnow()

        event = ApplicationEvent(
            application_id=app.id,
            event_type="STATUS_TRANSITION",
            old_status=old_status,
            new_status=new_status,
            details=details
        )
        db.add(event)
        db.commit()
        db.refresh(app)
        logger.info("Application %s transitioned from %s to %s", application_id, old_status, new_status)
        return app

    @staticmethod
    def add_followup(db: Session, application_id: str, due_date: datetime, action_required: str, notes: str = "") -> FollowUp:
        app = db.query(Application).filter(Application.id == application_id).first()
        if not app:
            raise ValueError(f"Application {application_id} not found")

        followup = FollowUp(
            application_id=application_id,
            due_date=due_date,
            action_required=action_required,
            notes=notes,
            completed=False
        )
        db.add(followup)
        db.commit()
        db.refresh(followup)
        logger.info("Added follow-up task for Application %s: '%s' due %s", application_id, action_required, due_date)
        return followup

    @staticmethod
    def complete_followup(db: Session, followup_id: int) -> FollowUp:
        followup = db.query(FollowUp).filter(FollowUp.id == followup_id).first()
        if not followup:
            raise ValueError(f"Follow-up #{followup_id} not found")
        followup.completed = True
        followup.completed_at = utcnow()
        db.commit()
        db.refresh(followup)
        return followup
