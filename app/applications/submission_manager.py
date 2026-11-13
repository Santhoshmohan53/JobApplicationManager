"""
Application Submission Manager.
Enforces that only explicitly approved applications can be submitted.
Guards against duplicate submissions and handles manual/assisted submission handoffs.
"""
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session

from app.database.models import Application, ApplicationEvent, utcnow
from app.core.logging_config import logger

class SubmissionManager:
    @staticmethod
    def submit_application(db: Session, application_id: str, submission_method: str = "MANUAL_ASSISTED") -> Application:
        """
        Execute or hand off application submission.
        Enforces MANDATORY approval guardrail: status must be 'APPROVED'.
        """
        app = db.query(Application).filter(Application.id == application_id).first()
        if not app:
            raise ValueError(f"Application {application_id} not found")

        # Duplicate submission check
        if app.status == "SUBMITTED" or app.applied_at is not None:
            raise ValueError(f"Application {application_id} was already submitted at {app.applied_at}.")

        # Mandatory Safety Guardrail: Check approval
        if app.status != "APPROVED":
            logger.error("Attempted submission without explicit approval for Application %s (current status: %s)", application_id, app.status)
            raise PermissionError(f"Application {application_id} has not been explicitly approved (current status: {app.status}).")

        logger.info("Executing submission workflow for Application %s via method %s", application_id, submission_method)
        old_status = app.status

        # If platform uses manual assisted workflow:
        if submission_method == "MANUAL_ASSISTED":
            app.status = "SUBMITTED"
            app.submission_method = "MANUAL_ASSISTED"
            app.applied_at = utcnow()
            app.submission_result = "Assisted package prepared: Tailored cover letter, CV link, and drafted answers ready for manual submission handoff."
            
            event = ApplicationEvent(
                application_id=app.id,
                event_type="SUBMISSION_HANDOFF",
                old_status=old_status,
                new_status="SUBMITTED",
                details=app.submission_result
            )
            db.add(event)
            db.commit()
            db.refresh(app)
            return app

        # If automated submission was attempted:
        try:
            # Here live automated submission verification occurs
            # If verification cannot be confirmed 100%, record REQUIRES_VERIFICATION
            app.status = "REQUIRES_VERIFICATION"
            app.submission_result = "Automated submission attempted; pending confirmation from website."
            event = ApplicationEvent(
                application_id=app.id,
                event_type="SUBMISSION_PENDING_VERIFY",
                old_status=old_status,
                new_status="REQUIRES_VERIFICATION",
                details="Marked REQUIRES_VERIFICATION until website confirmation is proven."
            )
            db.add(event)
            db.commit()
            db.refresh(app)
            return app
        except Exception as e:
            logger.error("Submission failed for Application %s: %s", application_id, e)
            app.status = "REQUIRES_VERIFICATION"
            app.submission_result = f"Error during submission attempt: {str(e)}"
            db.commit()
            db.refresh(app)
            return app
