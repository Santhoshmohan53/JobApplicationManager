"""Regression tests for discovery result integrity audit findings."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.workflow import ApplicationWorkflow
from app.database.database import Base
from app.database.models import Candidate, Job, JobRequirement, JobScore, JobSource, Resume, Skill
from app.matching.job_matcher import JobMatcher


@pytest.fixture()
def audit_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        src = JobSource(code="linkedin", name="LinkedIn", base_url="https://www.linkedin.com", is_active=True)
        cand = Candidate(
            name="Test Candidate",
            email="test@example.com",
            preferred_titles=json.dumps(["Procurement Manager"]),
            preferred_locations=json.dumps(["Dubai, UAE"]),
            preferred_industries=json.dumps(["Procurement", "Supply Chain"]),
            raw_profile_data=json.dumps({
                "total_experience_years": 11.0,
                "education": ["MBA - Operations | 2022"],
                "certifications": ["CIPS Level 4 - Pursuing", "CIPS Student Member"],
            }),
            work_authorization=None,
        )
        db.add_all([src, cand])
        db.commit()
        db.refresh(src)
        db.refresh(cand)
        for s_name in ["Strategic Sourcing", "Negotiation", "Contract Management", "SAP", "Supply Chain"]:
            db.add(Skill(candidate_id=cand.id, skill_name=s_name))
        res = Resume(
            candidate_id=cand.id,
            version_name="v1",
            file_name="cv.pdf",
            file_path="data/cvs/cv.pdf",
            file_hash="abc123",
            file_type="pdf",
            raw_text="Procurement Manager with 11 years experience.",
            is_primary=True,
        )
        db.add(res)
        db.commit()
        yield db, src, cand
    finally:
        db.close()


def test_missing_description_gets_description_pending_never_default_score(audit_db):
    db, src, cand = audit_db
    job = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="Stub Co",
        location="Dubai, UAE",
        job_url="https://www.linkedin.com/jobs/view/111/",
        canonical_url="https://www.linkedin.com/jobs/view/111",
        description_raw="Job Title: Procurement Manager at Stub Co. Location: Dubai, UAE.",
    )
    db.add(job)
    db.commit()

    sc = JobMatcher().evaluate_and_record_score(db, job.id, cand.id)
    mm = json.loads(sc.mismatches)
    assert sc.is_eligible is False
    assert sc.overall_score == 0.0
    assert mm["evaluation_status"] == "DESCRIPTION_PENDING"
    assert mm["eligibility_state"] == "NEEDS_CONFIRMATION"


def test_extracted_descriptions_produce_distinct_requirement_backed_scores(audit_db):
    db, src, cand = audit_db
    j1 = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="Alpha Co",
        location="Dubai, UAE",
        job_url="https://www.linkedin.com/jobs/view/201/",
        canonical_url="https://www.linkedin.com/jobs/view/201",
        description_raw=(
            "We are hiring a Procurement Manager in Dubai, UAE. "
            "Must have strong experience in Strategic Sourcing, Negotiation, Contract Management, SAP, and Supply Chain. "
            "Minimum 5 years of experience in procurement."
        ),
    )
    j2 = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="Beta Co",
        location="Dubai, UAE",
        job_url="https://www.linkedin.com/jobs/view/202/",
        canonical_url="https://www.linkedin.com/jobs/view/202",
        description_raw=(
            "Seeking a Procurement Manager in Dubai, UAE with deep expertise in Python, SQL, "
            "Data Analysis, Incoterms, Tendering, Customs Clearance, and Capex."
        ),
    )
    db.add_all([j1, j2])
    db.commit()

    matcher = JobMatcher()
    s1 = matcher.evaluate_and_record_score(db, j1.id, cand.id)
    s2 = matcher.evaluate_and_record_score(db, j2.id, cand.id)
    assert j1.requirements is not None
    assert j2.requirements is not None
    assert s1.overall_score != s2.overall_score
    assert s1.overall_score > s2.overall_score


def test_stale_cached_score_recalculated_when_job_updated(audit_db):
    db, src, cand = audit_db
    job = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="Delta Co",
        location="Dubai, UAE",
        job_url="https://www.linkedin.com/jobs/view/301/",
        canonical_url="https://www.linkedin.com/jobs/view/301",
        description_raw="Job Title: Procurement Manager at Delta Co. Location: Dubai, UAE.",
    )
    db.add(job)
    db.commit()

    matcher = JobMatcher()
    old_score = matcher.evaluate_and_record_score(db, job.id, cand.id)
    assert old_score.overall_score == 0.0

    # Simulate vacancy updated with full description
    job.description_raw = (
        "Full description: Procurement Manager in Dubai, UAE requiring Strategic Sourcing, "
        "Negotiation, Contract Management, and Supply Chain experience."
    )
    db.commit()

    new_score = matcher.evaluate_and_record_score(db, job.id, cand.id, force_recalculate=False)
    assert new_score.overall_score > 0.0
    assert new_score.is_eligible is True


def test_emiratisation_uaen_and_domain_experience_and_mandatory_cips(audit_db):
    db, src, cand = audit_db
    j_uaen = Job(
        source_id=src.id,
        title="Procurement Manager (UAEN Only)",
        company="Emirates Corp",
        location="Dubai, UAE",
        job_url="https://www.founditgulf.com/job/401",
        canonical_url="https://www.founditgulf.com/job/401",
        description_raw="Procurement Manager (UAEN Only) in Dubai. Strategic Sourcing and Negotiation required. " * 4,
    )
    j_domain = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="Build Corp",
        location="Dubai, UAE",
        job_url="https://www.linkedin.com/jobs/view/402/",
        canonical_url="https://www.linkedin.com/jobs/view/402",
        description_raw="Procurement Manager with minimum 8 years of experience in construction procurement in Dubai. " * 3,
    )
    j_cips = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="Cert Corp",
        location="Dubai, UAE",
        job_url="https://www.linkedin.com/jobs/view/403/",
        canonical_url="https://www.linkedin.com/jobs/view/403",
        description_raw="Procurement Manager in Dubai. CIPS qualification is mandatory for this role. Strategic Sourcing required. " * 3,
    )
    db.add_all([j_uaen, j_domain, j_cips])
    db.commit()

    matcher = JobMatcher()
    s_uaen = matcher.evaluate_and_record_score(db, j_uaen.id, cand.id)
    s_dom = matcher.evaluate_and_record_score(db, j_domain.id, cand.id)
    s_cips = matcher.evaluate_and_record_score(db, j_cips.id, cand.id)

    assert s_uaen.is_eligible is False
    assert "NEEDS_CONFIRMATION" in s_uaen.score_explanation
    assert s_dom.is_eligible is False
    assert "construction" in s_dom.score_explanation.lower()
    assert s_cips.is_eligible is False
    assert "INELIGIBLE" in s_cips.score_explanation
    assert s_cips.overall_score <= 39.0


def test_workflow_enforces_preparation_threshold_and_eligibility(audit_db):
    db, src, cand = audit_db
    job = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="LowScore Co",
        location="London, UK",
        job_url="https://www.linkedin.com/jobs/view/501/",
        canonical_url="https://www.linkedin.com/jobs/view/501",
        description_raw="Procurement Manager in London requiring Python, SQL, Capex, Opex, Incoterms, Tendering, and ERP.",
    )
    db.add(job)
    db.commit()

    sc = JobMatcher().evaluate_and_record_score(db, job.id, cand.id)
    assert sc.is_eligible is True
    assert sc.overall_score < 70.0

    wf = ApplicationWorkflow()
    with patch("app.core.workflow.settings.AGENT_MIN_SCORE", 70.0):
        with pytest.raises(ValueError, match="below preparation threshold"):
            asyncio.run(wf.prepare_application_for_job(db, job.id, cand.id))


def test_quarantine_and_approval_blockers(audit_db):
    from app.database.models import Application, JobScore
    from app.applications.approval_manager import ApprovalManager
    from app.applications.submission_manager import SubmissionManager
    from app.ai.llamacpp_provider import LlamaCppProvider

    db, src, cand = audit_db
    job1 = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="Blocked Co 1",
        location="Dubai, UAE",
        job_url="https://www.linkedin.com/jobs/view/601/",
        canonical_url="https://www.linkedin.com/jobs/view/601",
        description_raw="Procurement Manager in Dubai with 5 years experience.",
    )
    job2 = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="Blocked Co 2",
        location="Dubai, UAE",
        job_url="https://www.linkedin.com/jobs/view/602/",
        canonical_url="https://www.linkedin.com/jobs/view/602",
        description_raw="Procurement Manager in Dubai with 5 years experience.",
    )
    job3 = Job(
        source_id=src.id,
        title="Procurement Manager",
        company="Blocked Co 3",
        location="Dubai, UAE",
        job_url="https://www.linkedin.com/jobs/view/603/",
        canonical_url="https://www.linkedin.com/jobs/view/603",
        description_raw="Procurement Manager in Dubai with 5 years experience.",
    )
    db.add_all([job1, job2, job3])
    db.commit()

    # 1. Quarantined application cannot be approved or submitted
    app1 = Application(job_id=job1.id, candidate_id=cand.id, status="QUEUED_FOR_APPROVAL", notes="Cover letter: test.docx")
    db.add(app1)
    db.commit()

    ApprovalManager.quarantine_application(db, app1.id, "Unsupported food claim")
    assert app1.status == "BLOCKED_HOLD"
    assert "Cover letter: test.docx" in app1.notes
    assert "HOLD_REASON: Unsupported food claim" in app1.notes

    with pytest.raises(ValueError, match="quarantined/blocked"):
        ApprovalManager.approve_application(db, app1.id)
    with pytest.raises(PermissionError, match="not been explicitly approved"):
        asyncio.run(SubmissionManager.submit_application(db, app1.id))

    # 2. NEEDS_USER_INPUT application cannot be approved or submitted
    app2 = Application(job_id=job2.id, candidate_id=cand.id, status="NEEDS_USER_INPUT")
    db.add(app2)
    db.commit()
    with pytest.raises(ValueError, match="quarantined/blocked"):
        ApprovalManager.approve_application(db, app2.id)
    with pytest.raises(PermissionError, match="not been explicitly approved"):
        asyncio.run(SubmissionManager.submit_application(db, app2.id))

    # 3. QUEUED_FOR_APPROVAL with ineligible or sub-threshold score cannot be approved
    app3 = Application(job_id=job3.id, candidate_id=cand.id, status="QUEUED_FOR_APPROVAL")
    db.add(app3)
    db.add(JobScore(job_id=job3.id, candidate_id=cand.id, overall_score=67.3, is_eligible=True, score_explanation="Sub-threshold"))
    db.commit()
    with pytest.raises(ValueError, match="below minimum threshold"):
        ApprovalManager.approve_application(db, app3.id)

    # 4. Inline NEEDS_USER_INPUT: in screening answer must be flagged
    val = LlamaCppProvider.validate_screening_answer(
        "What is your relevant experience?",
        "I have procurement skills.\n\nNEEDS_USER_INPUT: Please provide salary and notice period details.",
        {"certifications": ["CIPS Level 4 (Pursuing)"]},
    )
    assert val["status"] == "NEEDS_USER_INPUT"
