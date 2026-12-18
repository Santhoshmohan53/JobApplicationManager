"""
Application Submission Manager.
Enforces that only explicitly approved applications can be submitted.
Executes real multi-platform browser submission (LinkedIn, Indeed, Naukri Gulf, Foundit)
and only marks SUBMITTED upon verified platform confirmation.
"""
from pathlib import Path
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session

from app.applications.approval_manager import ApprovalManager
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

DISABLED_SUBMISSION_CONNECTORS: Dict[str, str] = {
    "monster": "Monster automated submission connector is explicitly disabled; use manual apply handoff.",
}

_CONFIRMATION_EVIDENCE_MARKERS = (
    "submitted",
    "sent",
    "applied",
    "confirmed",
    "thank you",
    "received",
)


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

        # Mandatory Safety Guardrail: Check approval & exact-form digest
        if app.status not in ("APPROVED", "REQUIRES_LOGIN"):
            logger.error(
                "Attempted submission without explicit approval for Application %s (current status: %s)",
                application_id,
                app.status,
            )
            raise PermissionError(
                f"Application {application_id} has not been explicitly approved (current status: {app.status})."
            )

        is_exact_approved, approval_reason = ApprovalManager.verify_exact_form_approval(db, app)
        if not is_exact_approved:
            logger.warning("Exact-form approval check failed for %s: %s", application_id, approval_reason)
            raise PermissionError(approval_reason)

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
        if source_code in DISABLED_SUBMISSION_CONNECTORS:
            reason = DISABLED_SUBMISSION_CONNECTORS[source_code]
            app.status = "REQUIRES_MANUAL_APPLY"
            app.submission_method = "MANUAL_HANDOFF"
            app.submission_result = reason
            db.add(ApplicationEvent(
                application_id=app.id,
                event_type="DISABLED_CONNECTOR_HANDOFF",
                old_status=old_status,
                new_status="REQUIRES_MANUAL_APPLY",
                details=reason,
            ))
            db.commit()
            db.refresh(app)
            return app

        connector_cls = CONNECTOR_REGISTRY.get(source_code)
        if not connector_cls or not job or not candidate:
            app.status = "REQUIRES_VERIFICATION"
            app.submission_method = "AUTOMATED"
            app.submission_result = f"Missing connector/job/candidate metadata for source '{source_code}'."
            db.commit()
            db.refresh(app)
            return app

        import json as _json
        raw_profile: Dict[str, Any] = {}
        if getattr(candidate, "raw_profile_data", None):
            try:
                raw_profile = _json.loads(candidate.raw_profile_data)
            except Exception:
                raw_profile = {}

        candidate_payload: Dict[str, Any] = {
            "name": candidate.name,
            "email": candidate.email,
            "phone": candidate.phone,
            "location": candidate.location,
            "notice_period": candidate.notice_period,
            "salary_expectations": candidate.salary_expectations,
            "work_authorization": candidate.work_authorization,
            "last_drawn_salary": raw_profile.get("last_drawn_salary"),
            "requires_sponsorship": raw_profile.get("requires_sponsorship"),
            "visa_status": raw_profile.get("visa_status"),
            "experience_years": raw_profile.get("experience_years") or raw_profile.get("total_experience_years"),
            "education": raw_profile.get("education"),
            "languages": raw_profile.get("languages"),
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
            return SubmissionManager._finalize_outcome(db, app, old_status, outcome, settings)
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

    @staticmethod
    def _finalize_outcome(
        db: Session,
        app: Application,
        old_status: str,
        outcome: Any,
        settings_obj: Any,
    ) -> Application:
        """Apply submission guardrails, persist Application state, and record event."""
        if settings_obj.SUBMISSION_STOP_BEFORE_SUBMIT and outcome.status == "SUBMITTED":
            outcome.status = "REQUIRES_VERIFICATION"
            outcome.method = "DRY_RUN_STOP_BEFORE_SUBMIT"
            outcome.message = f"Dry-run guard prevented SUBMITTED state: {outcome.message}"

        if outcome.status == "SUBMITTED":
            shot_ok = bool(
                outcome.proof_screenshot
                and Path(outcome.proof_screenshot).is_file()
                and Path(outcome.proof_screenshot).stat().st_size > 0
            )
            msg_low = (outcome.message or "").lower()
            conf_ok = any(marker in msg_low for marker in _CONFIRMATION_EVIDENCE_MARKERS)
            if not shot_ok:
                outcome.status = "REQUIRES_VERIFICATION"
                outcome.message = (
                    f"Submission lacked an existing non-empty proof screenshot; marked REQUIRES_VERIFICATION. "
                    f"({outcome.message})"
                )
            elif not conf_ok:
                outcome.status = "REQUIRES_VERIFICATION"
                outcome.message = (
                    f"Submission lacked verified employer confirmation; marked REQUIRES_VERIFICATION. "
                    f"({outcome.message})"
                )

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

    @staticmethod
    async def resume_application(db: Session, application_id: str) -> Application:
        """Resume a CAPTCHA-paused application using its preserved browser session."""
        from app.browser.applicator import PlatformApplicator
        from app.config import settings

        app = db.query(Application).filter(Application.id == application_id).first()
        if not app:
            raise ValueError(f"Application {application_id} not found.")
        if app.status == "SUBMITTED":
            raise ValueError(f"Application {application_id} is already SUBMITTED.")
        if app.status != "REQUIRES_VERIFICATION":
            raise PermissionError(
                f"Application {application_id} is not paused for verification (current status: {app.status})."
            )

        old_status = app.status
        app.status = "SUBMITTING"
        db.commit()

        try:
            outcome = await PlatformApplicator.resume_paused_submission(application_id)
            return SubmissionManager._finalize_outcome(db, app, old_status, outcome, settings)
        except Exception as e:
            logger.error("Resume failed for Application %s: %s", application_id, e)
            app.status = "REQUIRES_VERIFICATION"
            app.submission_method = "AUTOMATED_PAUSED"
            app.submission_result = f"Error during resumed submission attempt: {str(e)}"
            db.add(ApplicationEvent(
                application_id=app.id,
                event_type="SUBMISSION_RESUME_ERROR",
                old_status=old_status,
                new_status="REQUIRES_VERIFICATION",
                details=app.submission_result,
            ))
            db.commit()
            db.refresh(app)
            return app
