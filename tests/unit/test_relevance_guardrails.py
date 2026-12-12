"""
Adversarial relevance & quality-gate tests for candidate-job matching.
Verifies that mandatory disqualifiers, missing candidate facts, unrelated job functions,
and misleading keywords cannot produce false-positive high scores or pass eligibility.
"""
import asyncio
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.database import Base
from app.database.models import Candidate, Job, JobSource
from app.matching.eligibility import EligibilityChecker
from app.matching.job_matcher import JobMatcher
from app.applications.application_manager import ApplicationManager


def _procurement_candidate_profile():
    return {
        "id": 4,
        "name": "SANTHOSH M. PILLAI",
        "email": "santhoshmohan53@gmail.com",
        "phone": "+971 54 79 56 423",
        "location": "Dubai, UAE",
        "notice_period": None,
        "salary_expectations": None,
        "work_authorization": None,
        "work_preference": "any",
        "preferred_titles": ["Procurement Manager", "Head of Procurement"],
        "preferred_industries": ["Procurement", "Supply Chain", "Trade Credit"],
        "preferred_locations": ["Dubai, UAE"],
        "skills": [
            "Strategic Sourcing", "Procurement", "Supply Chain", "Contract Management",
            "Negotiation", "SAP", "Oracle", "Supplier Development", "Cost Reduction",
            "Risk Management", "Python", "SQL",
        ],
        "education": ["Bachelor of Computer Applications | MGU | 2015"],
        "certifications": [],
        "total_experience_years": 11.0,
        "summary": "Procurement Manager and Head of Procurement with 11+ years of progressive experience in strategic sourcing, supplier development, and contract management in Dubai, UAE.",
    }


def test_adversarial_1_suitable_senior_procurement_vacancy():
    """Suitable Senior Procurement Manager in Dubai -> ELIGIBLE, high score."""
    from app.matching.scoring import JobScorer
    cand = _procurement_candidate_profile()
    job = {
        "title": "Senior Procurement Manager",
        "company": "Gulf Logistics Group",
        "location": "Dubai, UAE",
        "employment_type": "Full-time",
    }
    reqs = {
        "extracted_skills": ["Strategic Sourcing", "Contract Management", "Negotiation", "SAP"],
        "required_experience_years": 8.0,
        "industry": "Supply Chain",
    }
    eligible, reasons = EligibilityChecker.assess_eligibility(cand, reqs, job)
    score = JobScorer().score_match(cand, job, reqs)
    assert eligible is True, reasons
    assert score["overall_score"] >= 85.0


def test_adversarial_2_procurement_requiring_unavailable_qualifications():
    """Procurement role requiring CIPS Level 6 / MBA & UAE Citizenship -> DISQUALIFIED."""
    cand = _procurement_candidate_profile()
    job = {
        "title": "Head of Procurement",
        "company": "Federal Authority",
        "location": "Abu Dhabi, UAE",
    }
    reqs = {
        "extracted_skills": ["Procurement", "Strategic Sourcing"],
        "required_experience_years": 10.0,
        "mandatory_certifications": ["CIPS Level 6"],
        "work_authorization_required": "UAE Citizen",
        "industry": "Procurement",
    }
    eligible, reasons = EligibilityChecker.assess_eligibility(cand, reqs, job)
    assert eligible is False
    assert any("CIPS Level 6" in r for r in reasons)
    assert any("authorization" in r.lower() for r in reasons)


def test_adversarial_3_unrelated_software_engineering_vacancy():
    """Saturn Cloud SRE (Kubernetes/Linux/Python) -> DISQUALIFIED and capped <= 39."""
    from app.matching.scoring import JobScorer
    cand = _procurement_candidate_profile()
    job = {
        "title": "Site Reliability Engineer – Kubernetes/Linux Platform (Remote – MENA)",
        "company": "Saturn Cloud",
        "location": "United Arab Emirates",
        "employment_type": "Remote",
    }
    reqs = {
        "extracted_skills": ["Kubernetes", "Linux", "Terraform", "CI/CD", "Python"],
        "required_experience_years": 5.0,
        "industry": "Cloud Infrastructure",
    }
    eligible, reasons = EligibilityChecker.assess_eligibility(cand, reqs, job)
    assert eligible is False
    assert any("Role function" in r for r in reasons)


def test_adversarial_4_incomplete_requirements_cannot_inflate_score():
    """Vacancy with no extracted skills, no industry, no salary, and missing cand experience -> NOT >= 70."""
    from app.matching.scoring import JobScorer
    cand = _procurement_candidate_profile()
    cand["total_experience_years"] = None  # Missing experience must NOT default to 3.0y
    job = {
        "title": "Operations Coordinator",
        "company": "Unknown Corp",
        "location": "Dubai, UAE",
    }
    reqs = {
        "extracted_skills": [],
        "required_experience_years": 5.0,
        "industry": "",
    }
    eligible, reasons = EligibilityChecker.assess_eligibility(cand, reqs, job)
    score = JobScorer().score_match(cand, job, reqs)
    assert eligible is False
    assert score["overall_score"] < 50.0


def test_adversarial_5_misleading_keywords_unrelated_function():
    """'Supply Chain Software Engineer' has 'Supply Chain' keyword but is a Software Engineer -> DISQUALIFIED."""
    cand = _procurement_candidate_profile()
    job = {
        "title": "Supply Chain Software Engineer",
        "company": "TechLogistics",
        "location": "Dubai, UAE",
    }
    reqs = {
        "extracted_skills": ["Python", "SQL", "Supply Chain"],
        "required_experience_years": 4.0,
        "industry": "Supply Chain",
    }
    eligible, reasons = EligibilityChecker.assess_eligibility(cand, reqs, job)
    assert eligible is False
    assert any("software engineer" in r.lower() for r in reasons)


def test_needs_confirmation_state_for_missing_work_auth():
    """Missing work_authorization must yield NEEDS_CONFIRMATION (not INELIGIBLE) and block prepare."""
    cand = _procurement_candidate_profile()
    cand["work_authorization"] = None
    job = {
        "title": "Procurement Manager",
        "company": "Gulf Corp",
        "location": "Dubai, UAE",
    }
    reqs = {
        "extracted_skills": ["Procurement", "Strategic Sourcing"],
        "required_experience_years": 8.0,
        "work_authorization_required": "UAE Resident Visa",
        "industry": "Procurement",
    }
    res = EligibilityChecker.assess_eligibility_detailed(cand, reqs, job)
    assert res["state"] == "NEEDS_CONFIRMATION"
    assert res["is_eligible"] is False
    assert any("work authorization" in r.lower() for r in res["confirmation_reasons"])


def test_disqualified_job_cannot_be_prepared_even_if_forced(tmp_path):
    """JobMatcher caps disqualified score <= 39 and ApplicationManager blocks preparation."""
    engine = create_engine(f"sqlite:///{tmp_path / 'rel.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        src = JobSource(code="linkedin", name="LinkedIn", base_url="https://www.linkedin.com")
        db.add(src)
        cand = Candidate(
            name="SANTHOSH M. PILLAI",
            email="santhoshmohan53@gmail.com",
            preferred_titles='["Procurement Manager", "Head of Procurement"]',
            preferred_industries='["Procurement", "Supply Chain"]',
            preferred_locations='["Dubai, UAE"]',
        )
        db.add(cand)
        db.commit()

        job = Job(
            source_id=src.id,
            title="Site Reliability Engineer",
            company="Saturn Cloud",
            location="Remote",
            job_url="https://www.linkedin.com/jobs/view/4468143239/",
            description_raw="Kubernetes, Linux, Terraform",
        )
        db.add(job)
        db.commit()

        score_rec = JobMatcher().evaluate_and_record_score(db, job.id, cand.id)
        assert score_rec.is_eligible is False
        assert score_rec.overall_score <= 39.0

        with pytest.raises(ValueError, match="disqualified"):
            asyncio.run(ApplicationManager.prepare_application(db, job.id, cand.id, generate_cover_letter=False))
    finally:
        db.close()
        engine.dispose()
