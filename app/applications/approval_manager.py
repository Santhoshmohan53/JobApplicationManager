"""
Approval Manager enforcing strict mandatory human approval per application.
Section 12: No application may be submitted without explicit user approval.
"""
from typing import Dict, Any, Optional, Tuple
import hashlib
import json
from pathlib import Path
import re
from sqlalchemy.orm import Session
from app.database.models import (
    Application,
    ApplicationAnswer,
    ApplicationEvent,
    Approval,
    Candidate,
    Job,
    JobScore,
    Resume,
    utcnow,
)
from app.config import settings
from app.core.logging_config import logger

_FORM_HASH_RE = re.compile(r"\[form_hash=([0-9a-f]{64})\]")


class ApprovalManager:
    @staticmethod
    def compute_form_hash(db: Session, app: Application) -> str:
        """Compute deterministic SHA-256 digest of the exact approved application form/package."""
        job = db.query(Job).filter(Job.id == app.job_id).first()
        candidate = db.query(Candidate).filter(Candidate.id == app.candidate_id).first()
        resume = db.query(Resume).filter(Resume.id == app.resume_id).first() if app.resume_id else None
        answers = db.query(ApplicationAnswer).filter(ApplicationAnswer.application_id == app.id).all()

        resume_sha = ""
        if resume and resume.file_path:
            p = Path(resume.file_path)
            if p.is_file():
                resume_sha = hashlib.sha256(p.read_bytes()).hexdigest()

        payload = {
            "application_id": app.id,
            "job_id": app.job_id,
            "job_url": job.job_url if job else "",
            "job_title": job.title if job else "",
            "company": job.company if job else "",
            "candidate_id": app.candidate_id,
            "candidate_email": candidate.email if candidate else "",
            "resume_id": app.resume_id,
            "resume_path": resume.file_path if resume else "",
            "resume_sha256": resume_sha,
            "answers": sorted(
                [
                    {
                        "q": a.question_text,
                        "a": (a.final_answer if a.final_answer is not None else a.drafted_answer) or "",
                    }
                    for a in answers
                ],
                key=lambda x: x["q"],
            ),
        }
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def verify_exact_form_approval(db: Session, app: Application) -> Tuple[bool, str]:
        """Verify latest APPROVED decision matches the current form digest; invalidate if stale."""
        latest = (
            db.query(Approval)
            .filter(Approval.application_id == app.id)
            .order_by(Approval.decided_at.desc(), Approval.id.desc())
            .first()
        )
        if not latest or latest.decision != "APPROVED":
            return False, f"Application {app.id} has no active APPROVED decision."

        match = _FORM_HASH_RE.search(latest.comments or "")
        if not match:
            return False, f"Approval for {app.id} is not bound to an exact form digest; re-approval required."

        approved_hash = match.group(1)
        current_hash = ApprovalManager.compute_form_hash(db, app)
        if approved_hash != current_hash:
            old_status = app.status
            app.status = "QUEUED_FOR_APPROVAL"
            app.updated_at = utcnow()
            db.add(ApplicationEvent(
                application_id=app.id,
                event_type="APPROVAL_INVALIDATED",
                old_status=old_status,
                new_status="QUEUED_FOR_APPROVAL",
                details=(
                    f"Exact-form approval invalidated because application form/answers/resume changed "
                    f"(approved={approved_hash[:12]}, current={current_hash[:12]})."
                ),
            ))
            db.commit()
            return False, "Approval invalidated: application form, resume, or answers changed after approval."

        return True, current_hash
    @staticmethod
    def approve_application(db: Session, application_id: str, approved_by: str = "user", comments: str = "") -> Application:
        """
        Record explicit user approval for an application in the QUEUED_FOR_APPROVAL state.
        Transitions status to APPROVED.
        """
        app = db.query(Application).filter(Application.id == application_id).first()
        if not app:
            raise ValueError(f"Application {application_id} not found")

        if app.status in ("BLOCKED_HOLD", "NEEDS_USER_INPUT", "REJECTED", "WITHDRAWN"):
            raise ValueError(
                f"Cannot approve quarantined/blocked application {application_id} in status '{app.status}'."
            )

        if app.status not in ["QUEUED_FOR_APPROVAL", "DRAFT"]:
            raise ValueError(f"Cannot approve application currently in status '{app.status}'. Must be QUEUED_FOR_APPROVAL.")

        score_rec = db.query(JobScore).filter(
            JobScore.job_id == app.job_id,
            JobScore.candidate_id == app.candidate_id,
        ).first()
        if score_rec is not None and not score_rec.is_eligible:
            raise ValueError(
                f"Cannot approve application {application_id}: candidate #{app.candidate_id} is not eligible "
                f"for job #{app.job_id} ({score_rec.score_explanation})"
            )
        if score_rec is not None and float(score_rec.overall_score) < float(settings.AGENT_MIN_SCORE):
            raise ValueError(
                f"Cannot approve application {application_id}: score {score_rec.overall_score:.1f} "
                f"is below minimum threshold {float(settings.AGENT_MIN_SCORE):.1f}"
            )

        form_hash = ApprovalManager.compute_form_hash(db, app)
        clean_comments = (comments or "").strip()
        stored_comments = f"{clean_comments} [form_hash={form_hash}]".strip()

        # Record explicit approval decision bound to the exact form hash
        approval = Approval(
            application_id=app.id,
            decision="APPROVED",
            approved_by=approved_by,
            comments=stored_comments,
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

    @staticmethod
    def quarantine_application(
        db: Session,
        application_id: str,
        reason: str,
        quarantined_by: str = "integrity_audit",
    ) -> Application:
        """Place a defective or ineligible application into BLOCKED_HOLD, preserving history and artifacts."""
        app = db.query(Application).filter(Application.id == application_id).first()
        if not app:
            raise ValueError(f"Application {application_id} not found")

        old_status = app.status
        app.status = "BLOCKED_HOLD"
        app.updated_at = utcnow()
        hold_note = f"HOLD_REASON: {reason}"
        if app.notes:
            if hold_note not in app.notes:
                app.notes = f"{app.notes} | {hold_note}"
        else:
            app.notes = hold_note

        event = ApplicationEvent(
            application_id=app.id,
            event_type="QUARANTINED_HOLD",
            old_status=old_status,
            new_status="BLOCKED_HOLD",
            details=f"Quarantined by {quarantined_by}: {reason}",
        )
        db.add(event)
        db.commit()
        db.refresh(app)
        logger.warning("Application %s quarantined in BLOCKED_HOLD: %s", application_id, reason)
        return app
