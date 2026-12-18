"""
Unit tests for Skill-Gap Aggregation, Score Calibration, Interview Prep Pack,
and Day 3 / 7 / 14 Follow-up Cadence Scheduler.
"""
from datetime import datetime, timedelta, timezone
import json
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.database import Base
from app.database.models import Candidate, Job, JobScore, Application, FollowUp
from app.database.repositories import JobSourceRepository
from app.matching.analytics import compute_skill_gaps, calibrate_scores
from app.applications.interview_prep import generate_interview_prep
from app.core.scheduler import schedule_followup_cadence, get_due_followups


def _seed_sample_data(db):
    JobSourceRepository.ensure_default_sources(db)
    src_li = JobSourceRepository.get_by_code(db, "linkedin")
    src_ng = JobSourceRepository.get_by_code(db, "naukri_gulf")

    cand = Candidate(
        name="Santhosh M. Pillai",
        email="santhosh@example.com",
        location="Dubai, UAE",
        preferred_titles=json.dumps(["Head of Procurement", "Senior Procurement Manager"]),
    )
    db.add(cand)
    db.flush()

    j1 = Job(source_id=src_li.id, title="Head of Procurement", company="Acme", job_url="https://linkedin.com/jobs/1", description_raw="SAP Ariba and LightGBM")
    j2 = Job(source_id=src_ng.id, title="Procurement Manager", company="Beta", job_url="https://naukrigulf.com/jobs/2", description_raw="SAP Ariba and Power BI")
    db.add_all([j1, j2])
    db.flush()

    s1 = JobScore(
        job_id=j1.id, candidate_id=cand.id, overall_score=84.0,
        matching_skills=json.dumps(["SAP Ariba"]),
        missing_skills=json.dumps(["LightGBM", "Power BI"]),
    )
    s2 = JobScore(
        job_id=j2.id, candidate_id=cand.id, overall_score=62.0,
        matching_skills=json.dumps(["SAP Ariba"]),
        missing_skills=json.dumps(["Power BI", "Contract Law"]),
    )
    db.add_all([s1, s2])

    a1 = Application(job_id=j1.id, candidate_id=cand.id, status="INTERVIEW", applied_at=datetime.now(timezone.utc) - timedelta(days=4))
    a2 = Application(job_id=j2.id, candidate_id=cand.id, status="REJECTED", applied_at=datetime.now(timezone.utc) - timedelta(days=10))
    db.add_all([a1, a2])
    db.commit()
    return cand, j1, j2, a1, a2


def test_skill_gaps_and_score_calibration(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'analytics.db'}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    with Session() as db:
        cand, *_ = _seed_sample_data(db)

        gaps = compute_skill_gaps(db, cand.id)
        assert gaps["jobs_analyzed"] == 2
        assert gaps["top_missing_skills"][0]["skill"] == "Power BI"
        assert gaps["top_missing_skills"][0]["count"] == 2

        cal = calibrate_scores(db, cand.id)
        assert cal["total_applications"] == 2
        assert cal["bands"]["70_to_100"]["interviews_or_offers"] == 1
        assert cal["bands"]["50_to_69"]["rejected"] == 1


@pytest.mark.asyncio
async def test_interview_prep_and_followup_cadence(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'prep.db'}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    with Session() as db:
        cand, j1, j2, a1, a2 = _seed_sample_data(db)

        prep = await generate_interview_prep(db, a1.id, ai_provider=None)
        assert prep["company"] == "Acme"
        assert "LightGBM" in prep["gap_bridges"][0]["skill"] or "Power BI" in str(prep["gap_bridges"])
        assert len(prep["likely_questions"]) >= 3

        # Day 3 / 7 / 14 cadence created for active application a1
        created = schedule_followup_cadence(db, a1.id, base_date=datetime.now(timezone.utc) - timedelta(days=4))
        assert len(created) == 3

        # Terminal status REJECTED suppressed
        suppressed = schedule_followup_cadence(db, a2.id)
        assert suppressed == []

        due = get_due_followups(db, as_of=datetime.now(timezone.utc))
        assert len(due) == 1
        assert due[0].application_id == a1.id
