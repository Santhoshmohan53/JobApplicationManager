"""
Stage D.6.2 Cover-Letter & Screening-Answer Repair Verification Tests.
"""
import asyncio
from docx import Document
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.ai.llamacpp_provider import LlamaCppProvider
from app.ai.model_router import model_router
from app.applications.application_manager import ApplicationManager
from app.database.database import Base
from app.database.models import Candidate, Job, JobRequirement, JobSource, Resume
from app.documents.document_generator import DocumentGenerator


def test_cover_letter_renderer_includes_subject_and_avoids_python_sql_lead(tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "GENERATED_DOCS_DIR", tmp_path)

    cand = {
        "name": "SANTHOSH M. PILLAI",
        "email": "santhoshmohan53@gmail.com",
        "phone": "+971 54 79 56 423",
        "location": "Dubai, UAE",
        "skills": ["Data Analysis", "Python", "SQL", "Procurement", "Strategic Sourcing", "Contract Management", "Negotiation"],
    }
    job = {
        "title": "Senior Procurement Manager",
        "company": "Pactive Sustainable Solutions",
        "description": "Lead strategic sourcing, contract management, and commercial negotiation.",
    }
    path = DocumentGenerator.generate_cover_letter(cand, job, output_filename="test_cl.docx")
    text = "\n".join(p.text for p in Document(str(path)).paragraphs if p.text.strip())
    assert "Re: Application for Senior Procurement Manager" in text
    assert "Pactive Sustainable Solutions" in text
    assert "Data Analysis, Python, SQL" not in text


def test_validate_screening_answer_rejects_placeholders_and_fabricated_mcips():
    cand = {"certifications": ["CIPS Level 4 – Pursuing"]}
    assert LlamaCppProvider.validate_screening_answer("Q?", "Fact-based draft aligned with candidate profile.", cand)["status"] == "UNSUPPORTED"
    assert LlamaCppProvider.validate_screening_answer("Q?", "I hold MCIPS certification.", cand)["status"] == "UNSUPPORTED"
    assert LlamaCppProvider.validate_screening_answer("Q?", "NEEDS_USER_INPUT: salary_expectations", cand)["status"] == "NEEDS_USER_INPUT"
    assert LlamaCppProvider.validate_screening_answer("Q?", "The candidate has 11 years of procurement experience.", cand)["status"] == "VERIFIED_WITH_CAVEAT"
    assert LlamaCppProvider.validate_screening_answer("Q?", "I have 11+ years of strategic sourcing and contract management experience.", cand)["status"] == "VERIFIED"


def test_prepare_application_blocks_approval_on_needs_user_input_answer(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'd6_2_gate.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        src = JobSource(code="linkedin", name="LinkedIn", base_url="https://www.linkedin.com")
        db.add(src)
        db.flush()
        cand = Candidate(
            name="SANTHOSH M. PILLAI",
            email="santhoshmohan53@gmail.com",
            preferred_titles='["Procurement Manager"]',
        )
        db.add(cand)
        db.flush()
        db.add(Resume(
            candidate_id=cand.id, version_name="v1", file_name="cv.pdf",
            file_path="data/cvs/cv.pdf", file_hash="h1", file_type="pdf",
            raw_text="11+ years procurement", parsed_data="{}", is_primary=True,
        ))
        job = Job(
            source_id=src.id, title="Procurement Manager", company="Acme UAE",
            location="Dubai, UAE", job_url="https://www.linkedin.com/jobs/view/888001/",
            description_raw="Procurement Manager in Dubai.",
        )
        db.add(job)
        db.flush()
        db.add(JobRequirement(job_id=job.id, required_experience_years=5.0))
        db.commit()

        class _StubProvider:
            async def draft_cover_letter_body(self, c, j):
                return "I am applying for Procurement Manager at Acme UAE.\n\nI bring 11+ years of procurement experience.\n\nThank you."
            async def draft_application_answers(self, qs, c, j):
                return {qs[0]: "NEEDS_USER_INPUT: salary_expectations"}
            @staticmethod
            def validate_screening_answer(q, a, c):
                return LlamaCppProvider.validate_screening_answer(q, a, c)

        monkeypatch.setattr(model_router, "get_provider", lambda task=None: _StubProvider())
        app_rec = asyncio.run(ApplicationManager.prepare_application(
            db, job.id, cand.id, custom_questions=["What is your expected salary?"], generate_cover_letter=False
        ))
        assert app_rec.status == "NEEDS_USER_INPUT"
    finally:
        db.close()
        engine.dispose()
