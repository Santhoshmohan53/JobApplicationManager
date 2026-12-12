"""
Stage D.5.1 Workflow & Requirement Extractor Verification Tests.
Tests:
- Requirement extractor A-H classification (compliance standards vs personal certs, domain-specific vs general experience, degree types)
- Full internal sequence: Candidate DB -> ProfileManager -> JobRequirement -> EligibilityChecker -> JobMatcher -> ApplicationManager
- Eligible, Ineligible, Needs Confirmation (domain exp & UAE residency), and no-work-auth cases
- Ensures ELIGIBLE queues as QUEUED_FOR_APPROVAL without submitting, while INELIGIBLE and NEEDS_CONFIRMATION block preparation.
"""
import asyncio
import json
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.ai.llamacpp_provider import LlamaCppProvider
from app.applications.application_manager import ApplicationManager
from app.config import settings
from app.database.database import Base
from app.database.models import Candidate, Job, JobRequirement, JobSource, Resume
from app.documents.cv_parser import CVParser
from app.matching.job_matcher import JobMatcher


def test_extractor_distinguishes_compliance_standards_from_personal_certs():
    desc = (
        "Review/develop Policies, SOPs & PIMS, in line with best working practices, "
        "ensuring compliance for the department too, including but not limited to CIPS, EcoVadis, ICV, ISO, etc. standards."
    )
    facts = LlamaCppProvider._extract_deterministic_facts(desc)
    assert "CIPS" in facts["compliance_standards"]
    assert "EcoVadis" in facts["compliance_standards"]
    assert "CIPS" not in facts["mandatory_certifications"]


def test_extractor_distinguishes_mandatory_vs_preferred_certs_and_domain_exp():
    desc = (
        "Requirements:\n"
        "- 8+ years of experience in construction procurement.\n"
        "- MCIPS required.\n"
        "- PMP preferred.\n"
        "- Bachelor's degree in Supply Chain Management.\n"
    )
    facts = LlamaCppProvider._extract_deterministic_facts(desc)
    assert facts["required_experience_years"] == 8.0
    assert facts["specialized_experience_years"] == 8.0
    assert facts["specialized_experience_domain"] == "construction"
    assert "MCIPS" in facts["mandatory_certifications"]
    assert "PMP" in facts["preferred_certifications"]
    assert "PMP" not in facts["mandatory_certifications"]
    assert facts["education_requirement_type"] == "NAMED_DISCIPLINE"


def test_full_internal_workflow_sequence_end_to_end(tmp_path):
    assert settings.SUBMISSION_STOP_BEFORE_SUBMIT is True

    engine = create_engine(f"sqlite:///{tmp_path / 'd5_1_e2e.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        src = JobSource(code="linkedin", name="LinkedIn", base_url="https://www.linkedin.com")
        db.add(src)
        db.flush()

        cv_text = (
            "SANTHOSH M. PILLAI\n"
            "PROCUREMENT MANAGER / HEAD OF PROCUREMENT\n"
            "Email: santhoshmohan53@gmail.com | Phone: +971 54 79 56 423 | Location: Dubai, UAE\n"
            "11+ years of progressive experience across strategic sourcing, contract management, and negotiation.\n"
            "EDUCATION & PROFESSIONAL DEVELOPMENT\n"
            "MBA – Operations Strategy & Technology Management | Symbiosis | 2022\n"
            "Bachelor of Computer Applications | MGU | 2015\n"
            "CIPS Level 4 – Pursuing\n"
            "Ethical Procurement & Supply – CIPS | 2021\n"
            "CIPS Student Member\n"
        )
        parsed = CVParser.parse_cv_sections(cv_text)
        cand = Candidate(
            name="SANTHOSH M. PILLAI",
            email="santhoshmohan53@gmail.com",
            work_authorization=None,
            preferred_titles='["Procurement Manager", "Head of Procurement"]',
            preferred_industries='["Procurement", "Supply Chain"]',
            preferred_locations='["Dubai, UAE"]',
            raw_profile_data=json.dumps(parsed),
        )
        db.add(cand)
        db.flush()
        db.add(Resume(
            candidate_id=cand.id,
            version_name="Default",
            file_name="cv.pdf",
            file_path="data/cvs/cv.pdf",
            file_hash="abc123",
            file_type="pdf",
            raw_text=cv_text,
            parsed_data=json.dumps(parsed),
            is_primary=True,
        ))
        db.commit()

        matcher = JobMatcher()

        # 1. ELIGIBLE (no explicit work auth required, departmental CIPS compliance only)
        j_elig = Job(
            source_id=src.id,
            title="HOD Procurement",
            company="ELECTRA",
            location="Dubai, UAE",
            job_url="https://www.linkedin.com/jobs/view/4456708860/",
            description_raw="Lead procurement team. Ensure compliance with CIPS, EcoVadis, ICV, ISO standards.",
        )
        db.add(j_elig)
        db.flush()
        facts_elig = LlamaCppProvider._extract_deterministic_facts(j_elig.description_raw)
        db.add(JobRequirement(
            job_id=j_elig.id,
            extracted_skills=json.dumps(["Procurement", "Negotiation"]),
            required_experience_years=facts_elig["required_experience_years"] or 0.0,
            required_education=facts_elig["required_education"],
            industry="Procurement",
            eligibility_flags=json.dumps({
                "mandatory_certifications": facts_elig["mandatory_certifications"],
                "compliance_standards": facts_elig["compliance_standards"],
            }),
        ))
        db.commit()
        s_elig = matcher.evaluate_and_record_score(db, j_elig.id, cand.id)
        assert s_elig.is_eligible is True
        app_rec = asyncio.run(ApplicationManager.prepare_application(db, j_elig.id, cand.id, generate_cover_letter=False))
        assert app_rec.status == "QUEUED_FOR_APPROVAL"

        # 2. INELIGIBLE (Mandatory MCIPS against CIPS Level 4 - Pursuing)
        j_inelig = Job(
            source_id=src.id,
            title="Head of Procurement",
            company="Big Fish",
            location="Dubai, UAE",
            job_url="https://www.linkedin.com/jobs/view/4492906237/",
            description_raw="Minimum 15 years of experience. MCIPS required.",
        )
        db.add(j_inelig)
        db.flush()
        facts_inelig = LlamaCppProvider._extract_deterministic_facts(j_inelig.description_raw)
        db.add(JobRequirement(
            job_id=j_inelig.id,
            required_experience_years=facts_inelig["required_experience_years"] or 0.0,
            eligibility_flags=json.dumps({"mandatory_certifications": facts_inelig["mandatory_certifications"]}),
        ))
        db.commit()
        s_inelig = matcher.evaluate_and_record_score(db, j_inelig.id, cand.id)
        assert s_inelig.is_eligible is False
        assert s_inelig.overall_score <= 39.0
        with pytest.raises(ValueError, match="not eligible"):
            asyncio.run(ApplicationManager.prepare_application(db, j_inelig.id, cand.id, generate_cover_letter=False))

        # 3. NEEDS_CONFIRMATION (Explicit UAE Residency requirement when work_authorization is None)
        j_conf_auth = Job(
            source_id=src.id,
            title="Procurement Manager",
            company="UAE Corp",
            location="Dubai, UAE",
            job_url="https://www.linkedin.com/jobs/view/999111/",
            description_raw="Must hold valid UAE Residency Visa.",
        )
        db.add(j_conf_auth)
        db.flush()
        db.add(JobRequirement(
            job_id=j_conf_auth.id,
            required_experience_years=5.0,
            eligibility_flags=json.dumps({"work_authorization_required": "UAE Residency Visa"}),
        ))
        db.commit()
        s_conf_auth = matcher.evaluate_and_record_score(db, j_conf_auth.id, cand.id)
        assert s_conf_auth.is_eligible is False
        assert "NEEDS_CONFIRMATION" in s_conf_auth.score_explanation
        assert "work authorization" in s_conf_auth.score_explanation.lower()
        with pytest.raises(ValueError, match="needs confirmation"):
            asyncio.run(ApplicationManager.prepare_application(db, j_conf_auth.id, cand.id, generate_cover_letter=False))
    finally:
        db.close()
        engine.dispose()
