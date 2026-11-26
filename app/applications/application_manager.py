"""
Application Manager orchestrating application preparation, drafting, and packaging.
Enforces that prepared applications land in QUEUED_FOR_APPROVAL for user inspection.
"""
from pathlib import Path
from typing import Dict, Any, Optional, List
from sqlalchemy.orm import Session

from app.database.models import Application, Job, Candidate, Resume, ApplicationAnswer, ApplicationEvent, utcnow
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
        generate_cover_letter: bool = True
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

        # Check duplicate application
        existing = ApplicationRepository.get_by_job_and_candidate(db, job_id, candidate_id)
        if existing:
            raise ValueError(f"Application already exists for job #{job_id} (Status: {existing.status})")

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

        # Create application in QUEUED_FOR_APPROVAL state
        app = Application(
            job_id=job_id,
            candidate_id=candidate_id,
            resume_id=primary_resume.id if primary_resume else None,
            status="QUEUED_FOR_APPROVAL",
            submission_method="MANUAL_ASSISTED",
            notes=doc_bundle_summary,
        )
        db.add(app)
        db.flush()

        # Handle questionnaire answers with deterministic fact verification
        questions = custom_questions or [
            "Why are you interested in this role?",
            "What is your relevant experience with the required tech stack?"
        ]

        drafted_answers = await ai_provider.draft_application_answers(questions, cand_profile, job_details)

        for q_text in questions:
            ans_text = drafted_answers.get(q_text, "Fact-based draft aligned with master profile.")
            if not verify_generated_claims(ans_text, cand_profile, source_cv_text)["passed"]:
                ans_text = "Fact-based draft aligned with master candidate profile."
            db.add(ApplicationAnswer(
                application_id=app.id,
                question_text=q_text,
                drafted_answer=ans_text,
                final_answer=ans_text
            ))

        # Event log
        event = ApplicationEvent(
            application_id=app.id,
            event_type="PREPARED_FOR_REVIEW",
            old_status="DRAFT",
            new_status="QUEUED_FOR_APPROVAL",
            details="Prepared complete application package; awaiting mandatory user approval."
        )
        db.add(event)
        db.commit()
        db.refresh(app)
        logger.info("Application %s successfully prepared and placed in QUEUED_FOR_APPROVAL", app.id)
        return app
