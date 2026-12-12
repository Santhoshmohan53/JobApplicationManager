"""
Application Submission Manager.
Enforces that only explicitly approved applications can be submitted.
Executes real multi-platform browser submission (LinkedIn, Indeed, Naukri Gulf, Foundit)
and only marks SUBMITTED upon verified platform confirmation.
"""
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session

from app.database.models import (
    Application,
    ApplicationAnswer,
    ApplicationEvent,
    Candidate,
    Job,
    JobSource,
    Resume,
    utcnow,
)
from app.browser.connectors.linkedin import LinkedInConnector
from app.browser.connectors.indeed import IndeedConnector
from app.browser.connectors.naukri_gulf import NaukriGulfConnector
from app.browser.connectors.foundit import FounditConnector
from app.core.logging_config import logger


CONNECTOR_REGISTRY = {
    "linkedin": LinkedInConnector,
    "indeed": IndeedConnector,
    "naukri_gulf": NaukriGulfConnector,
    "foundit": FounditConnector,
}


class SubmissionManager:
    @staticmethod
    async def submit_application(
        db: Session,
        application_id: str,
        submission_method: str = "AUTOMATED",
    ) -> Application:
        """
        Execute or hand off application submission.
        Enforces MANDATORY approval guardrail: status must be 'APPROVED'
        (or 'REQUIRES_LOGIN' retrying after authentication).
        """
        app = db.query(Application).filter(Application.id == application_id).first()
        if not app:
            raise ValueError(f"Application {application_id} not found")

        # Duplicate submission check
        if app.status == "SUBMITTED" or app.applied_at is not None:
            raise ValueError(f"Application {application_id} was already submitted at {app.applied_at}.")

        # Mandatory Safety Guardrail: Check approval
        if app.status not in ("APPROVED", "REQUIRES_LOGIN"):
            logger.error(
                "Attempted submission without explicit approval for Application %s (current status: %s)",
                application_id,
                app.status,
            )
            raise PermissionError(
                f"Application {application_id} has not been explicitly approved (current status: {app.status})."
            )

        logger.info("Executing submission workflow for Application %s via method %s", application_id, submission_method)
        old_status = app.status

        # Manual-assisted handoff must NEVER lie and mark SUBMITTED
        if submission_method == "MANUAL_ASSISTED":
            app.status = "REQUIRES_MANUAL_APPLY"
            app.submission_method = "MANUAL_ASSISTED"
            app.submission_result = (
                "Assisted package prepared (cover letter, CV link, drafted answers). "
                "Requires manual submission on the target job board."
            )
            db.add(ApplicationEvent(
                application_id=app.id,
                event_type="MANUAL_HANDOFF_PREPARED",
                old_status=old_status,
                new_status="REQUIRES_MANUAL_APPLY",
                details=app.submission_result,
            ))
            db.commit()
            db.refresh(app)
            return app

        # Automated multi-platform browser submission
        job = db.query(Job).filter(Job.id == app.job_id).first()
        source = db.query(JobSource).filter(JobSource.id == job.source_id).first() if job else None
        candidate = db.query(Candidate).filter(Candidate.id == app.candidate_id).first()
        resume = db.query(Resume).filter(Resume.id == app.resume_id).first() if app.resume_id else None
        answers = db.query(ApplicationAnswer).filter(ApplicationAnswer.application_id == app.id).all()

        source_code = source.code if source else "linkedin"
        connector_cls = CONNECTOR_REGISTRY.get(source_code)
        if not connector_cls or not job or not candidate:
            app.status = "REQUIRES_VERIFICATION"
            app.submission_method = "AUTOMATED"
            app.submission_result = f"Missing connector/job/candidate metadata for source '{source_code}'."
            db.commit()
            db.refresh(app)
            return app

        candidate_payload: Dict[str, Any] = {
            "name": candidate.name,
            "email": candidate.email,
            "phone": candidate.phone,
            "location": candidate.location,
            "notice_period": candidate.notice_period,
            "salary_expectations": candidate.salary_expectations,
            "work_authorization": candidate.work_authorization,
        }
        drafted_answers = [
            {"question": a.question_text, "answer": a.final_answer or a.drafted_answer or ""}
            for a in answers
        ]
        cover_letter = next(
            (a.final_answer or a.drafted_answer for a in answers if "cover letter" in (a.question_text or "").lower()),
            None,
        )

        # Mark transient SUBMITTING state before browser execution for crash recovery
        app.status = "SUBMITTING"
        app.submission_method = "AUTOMATED"
        db.commit()

        from app.config import settings
        connector = connector_cls()
        try:
            outcome = await connector.submit_application(
                application_id=app.id,
                job_url=job.job_url,
                job_title=job.title,
                company=job.company,
                candidate=candidate_payload,
                resume_path=resume.file_path if resume else None,
                cover_letter=cover_letter,
                drafted_answers=drafted_answers,
            )

            # Enforce stop-before-submit guardrail and require verifiable proof for SUBMITTED
            if settings.SUBMISSION_STOP_BEFORE_SUBMIT and outcome.status == "SUBMITTED":
                outcome.status = "REQUIRES_VERIFICATION"
                outcome.method = "DRY_RUN_STOP_BEFORE_SUBMIT"
                outcome.message = f"Dry-run guard prevented SUBMITTED state: {outcome.message}"

            if outcome.status == "SUBMITTED" and not outcome.proof_screenshot:
                outcome.status = "REQUIRES_VERIFICATION"
                outcome.message = f"Submission lacked proof screenshot; marked REQUIRES_VERIFICATION. ({outcome.message})"

            app.status = outcome.status
            app.submission_method = outcome.method
            proof_note = f" [Proof: {outcome.proof_screenshot}]" if outcome.proof_screenshot else ""
            app.submission_result = f"{outcome.message}{proof_note}"
            if outcome.status == "SUBMITTED":
                app.applied_at = utcnow()

            db.add(ApplicationEvent(
                application_id=app.id,
                event_type=f"SUBMISSION_{outcome.status}",
                old_status=old_status,
                new_status=outcome.status,
                details=app.submission_result,
            ))
            db.commit()
            db.refresh(app)
            return app
        except Exception as e:
            logger.error("Submission failed for Application %s: %s", application_id, e)
            app.status = "REQUIRES_VERIFICATION"
            app.submission_method = "AUTOMATED"
            app.submission_result = f"Error during automated submission attempt: {str(e)}"
            db.add(ApplicationEvent(
                application_id=app.id,
                event_type="SUBMISSION_ERROR",
                old_status=old_status,
                new_status="REQUIRES_VERIFICATION",
                details=app.submission_result,
            ))
            db.commit()
            db.refresh(app)
            return app
