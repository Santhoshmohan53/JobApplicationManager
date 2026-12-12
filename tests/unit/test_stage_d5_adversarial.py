"""
Stage D.5 Adversarial Qualification, Eligibility, and Scoring Tests.
Covers all mandatory edge cases for candidate evidence and ranking validation.
"""
import asyncio
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.database import Base
from app.database.models import Candidate, Job, JobRequirement, JobSource
from app.documents.cv_parser import CVParser
from app.matching.eligibility import EligibilityChecker
from app.matching.job_matcher import JobMatcher
from app.matching.scoring import JobScorer
from app.applications.application_manager import ApplicationManager


def _base_candidate():
    return {
        "id": 4,
        "name": "SANTHOSH M. PILLAI",
        "email": "santhoshmohan53@gmail.com",
        "location": "Dubai, UAE",
        "work_authorization": None,
        "work_preference": "any",
        "preferred_titles": ["Procurement Manager", "Head of Procurement"],
        "preferred_industries": ["Procurement", "Supply Chain", "Trade Credit"],
        "preferred_locations": ["Dubai, UAE"],
        "skills": [
            "Procurement", "Strategic Sourcing", "Supply Chain", "Contract Management",
            "Negotiation", "Supplier Development", "Cost Reduction", "Risk Management",
            "Logistics", "SAP", "Oracle", "SQL", "Python",
        ],
        "education": [
            "MBA - Operations Strategy & Technology Management | Symbiosis | 2022",
            "Bachelor of Computer Applications | MGU | 2015",
        ],
        "certifications": [
            "CIPS Level 4 - Pursuing",
            "Ethical Procurement & Supply - CIPS | 2021",
            "CIPS Student Member",
        ],
        "total_experience_years": 11.0,
        "summary": "Procurement Manager and functional Head of Procurement with 11+ years of progressive experience.",
    }


def test_cips_level4_in_progress_against_mandatory_mcips():
    cand = _base_candidate()
    job = {"title": "Head of Procurement", "location": "Dubai, UAE"}
    reqs = {
        "required_experience_years": 10.0,
        "mandatory_certifications": ["MCIPS"],
        "extracted_skills": ["Procurement", "Strategic Sourcing"],
    }
    res = EligibilityChecker.assess_eligibility_detailed(cand, reqs, job)
    assert res["state"] == "INELIGIBLE"
    assert res["is_eligible"] is False
    assert any("MCIPS" in r for r in res["ineligible_reasons"])


def test_cips_level4_in_progress_against_mandatory_cips():
    cand = _base_candidate()
    job = {"title": "HOD Procurement", "location": "Dubai, UAE"}
    reqs = {
        "required_experience_years": 8.0,
        "mandatory_certifications": ["CIPS"],
        "extracted_skills": ["Procurement"],
    }
    res = EligibilityChecker.assess_eligibility_detailed(cand, reqs, job)
    assert res["state"] == "INELIGIBLE"
    assert res["is_eligible"] is False
    assert any("CIPS" in r for r in res["ineligible_reasons"])


def test_named_engineering_degree_against_unrelated_degree():
    cand = _base_candidate()
    job = {"title": "Lead Procurement Engineer", "location": "Dubai, UAE"}
    reqs = {
        "required_experience_years": 10.0,
        "required_education": "Bachelor's Degree in Civil Engineering",
        "extracted_skills": ["Procurement"],
    }
    res = EligibilityChecker.assess_eligibility_detailed(cand, reqs, job)
    assert res["state"] == "INELIGIBLE"
    assert any("discipline mismatch" in r.lower() for r in res["ineligible_reasons"])


def test_general_bachelors_degree_requirement_passes():
    cand = _base_candidate()
    job = {"title": "Procurement Manager", "location": "Dubai, UAE"}
    reqs = {
        "required_experience_years": 5.0,
        "required_education": "Bachelor's degree",
        "extracted_skills": ["Procurement", "Negotiation"],
    }
    res = EligibilityChecker.assess_eligibility_detailed(cand, reqs, job)
    assert res["state"] == "ELIGIBLE"
    assert res["is_eligible"] is True


def test_vacancy_with_no_stated_experience_requirement():
    cand = _base_candidate()
    job = {"title": "Indirect Procurement Manager", "location": "Dubai, UAE"}
    reqs = {
        "required_experience_years": 0.0,
        "extracted_skills": ["Procurement", "Strategic Sourcing"],
    }
    res = EligibilityChecker.assess_eligibility_detailed(cand, reqs, job)
    assert res["state"] == "ELIGIBLE"
    score = JobScorer().score_match(cand, job, reqs)
    assert score["experience_score"] == 15.0


def test_vacancy_with_explicit_experience_requirement():
    cand = _base_candidate()  # 11.0 years
    job = {"title": "Head of Procurement", "location": "Dubai, UAE"}

    # Met (11 >= 8)
    res_met = EligibilityChecker.assess_eligibility_detailed(
        cand, {"required_experience_years": 8.0}, job
    )
    assert res_met["state"] == "ELIGIBLE"

    # Unmet explicit high minimum (11 < 15)
    res_unmet = EligibilityChecker.assess_eligibility_detailed(
        cand, {"required_experience_years": 15.0}, job
    )
    assert res_unmet["state"] == "INELIGIBLE"
    assert any("experience deficit" in r.lower() for r in res_unmet["ineligible_reasons"])

    # Missing candidate experience vs explicit requirement -> NEEDS_CONFIRMATION
    cand_missing = _base_candidate()
    cand_missing["total_experience_years"] = None
    res_missing = EligibilityChecker.assess_eligibility_detailed(
        cand_missing, {"required_experience_years": 5.0}, job
    )
    assert res_missing["state"] == "NEEDS_CONFIRMATION"


def test_procurement_and_contracts_role_with_different_title():
    cand = _base_candidate()
    job = {
        "title": "Commercial Lead - Vendor Governance",
        "location": "Dubai, UAE",
        "description": "Lead contract management, commercial negotiation, and strategic sourcing across suppliers.",
    }
    reqs = {
        "required_experience_years": 8.0,
        "extracted_skills": ["Contract Management", "Negotiation", "Strategic Sourcing"],
    }
    res = EligibilityChecker.assess_eligibility_detailed(cand, reqs, job)
    assert res["state"] == "ELIGIBLE"


def test_broad_keyword_match_without_cv_evidence_not_full_match():
    cand = _base_candidate()
    job = {"title": "Lead Procurement Engineer", "location": "Dubai, UAE"}
    reqs = {
        "extracted_skills": [
            "Technical and commercial procurement expertise",
            "FIDIC contract administration",
        ],
    }
    score = JobScorer().score_match(cand, job, reqs)
    assert "Technical and commercial procurement expertise" not in score["matching_skills"]
    assert score["skills_score"] < 15.0


def test_missing_work_auth_when_explicitly_required_vs_unmentioned():
    cand = _base_candidate()
    cand["work_authorization"] = None
    job = {"title": "Procurement Manager", "location": "Dubai, UAE"}

    # Explicitly required -> NEEDS_CONFIRMATION
    res_req = EligibilityChecker.assess_eligibility_detailed(
        cand, {"work_authorization_required": "UAE Employment Visa"}, job
    )
    assert res_req["state"] == "NEEDS_CONFIRMATION"
    assert res_req["is_eligible"] is False

    # Not mentioned -> ELIGIBLE
    res_unmentioned = EligibilityChecker.assess_eligibility_detailed(
        cand, {"work_authorization_required": None}, job
    )
    assert res_unmentioned["state"] == "ELIGIBLE"
    assert res_unmentioned["is_eligible"] is True


def test_preparation_blocked_for_ineligible_and_needs_confirmation(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'd5_block.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        src = JobSource(code="linkedin", name="LinkedIn", base_url="https://www.linkedin.com")
        db.add(src)
        cand = Candidate(
            name="SANTHOSH M. PILLAI",
            email="santhoshmohan53@gmail.com",
            work_authorization=None,
            preferred_titles='["Procurement Manager", "Head of Procurement"]',
            preferred_industries='["Procurement", "Supply Chain"]',
            preferred_locations='["Dubai, UAE"]',
        )
        db.add(cand)
        db.commit()

        # Case A: INELIGIBLE (Civil Engineering degree mismatch)
        job_inelig = Job(
            source_id=src.id,
            title="Lead Procurement Engineer",
            company="NexRevo",
            location="Dubai, UAE",
            job_url="https://www.linkedin.com/jobs/view/999001/",
            description_raw="Bachelor's Degree in Civil Engineering required.",
        )
        db.add(job_inelig)
        db.commit()
        db.add(JobRequirement(
            job_id=job_inelig.id,
            required_education="Bachelor's Degree in Civil Engineering",
            required_experience_years=10.0,
        ))
        db.commit()

        score_inelig = JobMatcher().evaluate_and_record_score(db, job_inelig.id, cand.id)
        assert score_inelig.is_eligible is False
        assert score_inelig.overall_score <= 39.0
        with pytest.raises(ValueError, match="not eligible"):
            asyncio.run(ApplicationManager.prepare_application(db, job_inelig.id, cand.id, generate_cover_letter=False))

        # Case B: NEEDS_CONFIRMATION (missing experience when role mandates 8y)
        job_conf = Job(
            source_id=src.id,
            title="Procurement Manager",
            company="Gulf Corp",
            location="Dubai, UAE",
            job_url="https://www.linkedin.com/jobs/view/999002/",
            description_raw="Minimum 8 years of procurement experience.",
        )
        db.add(job_conf)
        db.commit()
        db.add(JobRequirement(
            job_id=job_conf.id,
            required_experience_years=8.0,
        ))
        db.commit()

        score_conf = JobMatcher().evaluate_and_record_score(db, job_conf.id, cand.id)
        assert score_conf.is_eligible is False
        assert "NEEDS_CONFIRMATION" in score_conf.score_explanation
        with pytest.raises(ValueError, match="not eligible"):
            asyncio.run(ApplicationManager.prepare_application(db, job_conf.id, cand.id, generate_cover_letter=False))
    finally:
        db.close()
        engine.dispose()


def test_cv_parser_extracts_mba_and_cips_pursuing_without_bullet_leakage():
    sample_text = (
        "SANTHOSH M. PILLAI\n"
        "PROCUREMENT MANAGER / HEAD OF PROCUREMENT\n"
        "▸  Negotiated and secured final commercial terms for 130 newly onboarded vendor contracts and approximately 90–100 legacy Master Services\n"
        "EDUCATION & PROFESSIONAL DEVELOPMENT\n"
        "MBA – Operations Strategy & Technology Management | Symbiosis | 2022\n"
        "Bachelor of Computer Applications | MGU | 2015\n"
        "CIPS Level 4 – Pursuing\n"
        "Ethical Procurement & Supply – CIPS | 2021\n"
        "CIPS Student Member\n"
    )
    parsed = CVParser.parse_cv_sections(sample_text)
    assert any("MBA" in e for e in parsed["education"])
    assert any("Bachelor of Computer Applications" in e for e in parsed["education"])
    assert not any("Master Services" in e for e in parsed["education"])
    assert any("CIPS Level 4" in c for c in parsed["certifications"])
