"""
Application Manager orchestrating application preparation, drafting, and packaging.
Enforces that prepared applications land in QUEUED_FOR_APPROVAL for user inspection.
"""
from pathlib import Path
from typing import Dict, Any, Optional, List
from sqlalchemy.orm import Session

from app.database.models import Application, Job, Candidate, Resume, ApplicationAnswer, ApplicationEvent, JobScore, utcnow
from app.database.repositories import ApplicationRepository
from app.documents.profile_manager import ProfileManager
from app.documents.document_generator import DocumentGenerator
from app.documents.fact_verifier import verify_generated_claims
from app.ai.model_router import model_router
from app.core.logging_config import logger

class ApplicationManager:
    @staticmethod
    async def prepare_application(
        db: Session,
        job_id: int,
        candidate_id: int,
        custom_questions: Optional[List[str]] = None,
        generate_cover_letter: bool = True,
        min_score: Optional[float] = None,
    ) -> Application:
        """
        Prepare an application package:
        1. Validates job and candidate
        2. Guards against duplicate application submission
        3. Selects primary CV
        4. Generates tailored cover letter
        5. Drafts factual questionnaire answers
        6. Enqueues application into QUEUED_FOR_APPROVAL state
        """
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise ValueError(f"Job {job_id} not found")

        candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
        if not candidate:
            raise ValueError(f"Candidate {candidate_id} not found")

        # Enforce eligibility guardrail: never prepare a disqualified job
        score_rec = db.query(JobScore).filter(
            JobScore.job_id == job_id,
            JobScore.candidate_id == candidate_id,
        ).first()
        if score_rec is not None and not score_rec.is_eligible:
            raise ValueError(
                f"Candidate #{candidate_id} is not eligible for job #{job_id} "
                f"(disqualified or needs confirmation): {score_rec.score_explanation}"
            )
        if min_score is not None and score_rec is not None and float(score_rec.overall_score) < float(min_score):
            raise ValueError(
                f"Score {score_rec.overall_score:.1f} for job #{job_id} is below preparation threshold {float(min_score):.1f}"
            )

        # Check duplicate application (direct job_id, master duplicate_of_id, or same canonical_url)
        existing = ApplicationRepository.get_by_job_and_candidate(db, job_id, candidate_id)
        if existing:
            raise ValueError(f"Application already exists for job #{job_id} (Status: {existing.status})")

        master_job_id = job.duplicate_of_id or job.id
        related_job_ids = [
            row[0]
            for row in db.query(Job.id).filter(
                (Job.id == master_job_id)
                | (Job.duplicate_of_id == master_job_id)
                | ((Job.canonical_url == job.canonical_url) if job.canonical_url else False)
            ).all()
        ]
        if related_job_ids:
            dup_app = db.query(Application).filter(
                Application.candidate_id == candidate_id,
                Application.job_id.in_(related_job_ids),
            ).first()
            if dup_app:
                raise ValueError(
                    f"Duplicate application prevented: candidate #{candidate_id} already has "
                    f"Application {dup_app.id} for matching job #{dup_app.job_id} (Status: {dup_app.status})"
                )

        # Select primary CV
        primary_resume = db.query(Resume).filter(
            Resume.candidate_id == candidate_id,
            Resume.is_primary == True
        ).first()
        if not primary_resume:
            primary_resume = db.query(Resume).filter(Resume.candidate_id == candidate_id).first()

        cand_profile = ProfileManager.get_candidate_master_profile(db, candidate_id)
        job_details = {
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "description": job.description_raw
        }

        ai_provider = await model_router.resolve_active_provider("drafting")

        # Generate tailored cover letter + ATS CV PDF with fact & ATS verification
        cover_letter_path = None
        cv_pdf_path = None
        cv_html_path = None
        doc_bundle_summary = "None"
        source_cv_text = primary_resume.raw_text if primary_resume else ""
        try:
            if generate_cover_letter:
                bundle = await DocumentGenerator.generate_tailored_application_docs(
                    candidate_profile=cand_profile,
                    job_details=job_details,
                    ai_provider=ai_provider,
                    source_cv_text=source_cv_text,
                    render_pdf=True,
                )
                cover_letter_path = bundle["cover_letter_docx"]
                cv_pdf_path = bundle.get("cv_pdf")
                cv_html_path = bundle.get("cv_html")
                fact_ok = bundle["fact_verification"]["passed"]
                ats_ok = bundle["ats_verification"].get("passed", False)
                doc_bundle_summary = (
                    f"Cover letter: {cover_letter_path.name} | "
                    f"ATS CV PDF: {cv_pdf_path.name if cv_pdf_path else 'None'} | "
                    f"ATS CV HTML: {cv_html_path.name if cv_html_path else 'None'} | "
                    f"FactCheck={'PASS' if fact_ok else 'WARN'} | ATS={'PASS' if ats_ok else 'WARN'}"
                )
        except Exception as e:
            logger.warning("Could not generate tailored application docs: %s", e)

        # Handle questionnaire answers first so we can gate approval readiness
        questions = custom_questions or [
            "Why are you interested in this role?",
            "What is your relevant experience for this role?"
        ]
        drafted_answers = await ai_provider.draft_application_answers(questions, cand_profile, job_details)

        blocked_answers = []
        for q_text in questions:
            ans_text = (drafted_answers.get(q_text) or "").strip()
            if hasattr(ai_provider, "validate_screening_answer"):
                val = ai_provider.validate_screening_answer(q_text, ans_text, cand_profile)
                if val["status"] in ("NEEDS_USER_INPUT", "UNSUPPORTED"):
                    blocked_answers.append(f"{q_text} -> {val['status']}: {val['reason']}")
            elif not ans_text or "fact-based draft" in ans_text.lower():
                blocked_answers.append(f"{q_text} -> UNSUPPORTED: Missing or placeholder answer")

        app_status = "NEEDS_USER_INPUT" if blocked_answers else "QUEUED_FOR_APPROVAL"

        # Create application in QUEUED_FOR_APPROVAL (or NEEDS_USER_INPUT if blocked)
        app = Application(
            job_id=job_id,
            candidate_id=candidate_id,
            resume_id=primary_resume.id if primary_resume else None,
            status=app_status,
            submission_method="MANUAL_ASSISTED",
            notes=doc_bundle_summary,
        )
        db.add(app)
        db.flush()

        for q_text in questions:
            ans_text = (drafted_answers.get(q_text) or "NEEDS_USER_INPUT: Answer missing.").strip()
            if ans_text and not ans_text.startswith("NEEDS_USER_INPUT"):
                claim_check = verify_generated_claims(ans_text, cand_profile, source_cv_text)
                if not claim_check["passed"]:
                    ans_text = f"NEEDS_USER_INPUT: Answer failed claim verification ({claim_check.get('issues', [])})."
            db.add(ApplicationAnswer(
                application_id=app.id,
                question_text=q_text,
                drafted_answer=ans_text,
                final_answer=ans_text
            ))

        # Event log
        event = ApplicationEvent(
            application_id=app.id,
            event_type="PREPARED_FOR_REVIEW" if app_status == "QUEUED_FOR_APPROVAL" else "BLOCKED_NEEDS_USER_INPUT",
            old_status="DRAFT",
            new_status=app_status,
            details=(
                "Prepared complete application package; awaiting mandatory user approval."
                if app_status == "QUEUED_FOR_APPROVAL"
                else f"Approval blocked due to screening answer validation: {'; '.join(blocked_answers)}"
            )
        )
        db.add(event)
        db.commit()
        db.refresh(app)
        logger.info("Application %s successfully prepared and placed in %s", app.id, app_status)
        return app
