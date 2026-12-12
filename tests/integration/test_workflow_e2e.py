"""
End-to-End Workflow Integration Test executing the complete 12-step acceptance sequence
defined in Section 18 of the specification.
"""
import pytest
import fitz
from pathlib import Path
from app.database.database import SessionLocal, init_db, check_database_integrity
from app.database.models import Candidate, Resume, Job, JobSource, Application, JobScore
from app.documents.profile_manager import ProfileManager
from app.core.workflow import ApplicationWorkflow
from app.applications.approval_manager import ApprovalManager
from app.applications.submission_manager import SubmissionManager
from app.core.recovery import reconcile_application_states

@pytest.mark.asyncio
async def test_full_12_step_end_to_end_demonstration(tmp_path):
    """
    Execute the mandatory 12-step acceptance workflow:
    1. Load a sample candidate profile.
    2. Import a sample CV.
    3. Import at least five sample jobs.
    4. Identify duplicate jobs.
    5. Calculate match scores.
    6. Display suitable jobs.
    7. Generate a sample application.
    8. Place it in the approval queue.
    9. Approve a test application.
    10. Verify that the application workflow records the correct state.
    11. Restart the application (simulated restart & state reconciliation).
    12. Verify that all records and states remain intact.
    """
    db = SessionLocal()
    workflow = ApplicationWorkflow()

    try:
        # Clean up any leftover test data from previous runs to ensure clean idempotency
        existing_cand = db.query(Candidate).filter(Candidate.email == "marcus.vance@acceptance-test.org").first()
        if existing_cand:
            db.query(Application).filter(Application.candidate_id == existing_cand.id).delete(synchronize_session=False)
            db.delete(existing_cand)
            db.commit()

        job_ids = [j.id for j in db.query(Job).filter(Job.company.in_(["Apex Pay Global", "CloudWave Systems", "Legacy Systems Corp", "DesignCraft Studios"])).all()]
        if job_ids:
            db.query(Application).filter(Application.job_id.in_(job_ids)).delete(synchronize_session=False)
            db.query(JobScore).filter(JobScore.job_id.in_(job_ids)).delete(synchronize_session=False)
            db.query(Job).filter(Job.id.in_(job_ids)).delete(synchronize_session=False)
            db.commit()

        # Step 1: Load a sample candidate profile
        candidate_data = {
            "name": "Marcus Vance",
            "email": "marcus.vance@acceptance-test.org",
            "phone": "+971-55-9876543",
            "location": "Dubai, UAE",
            "notice_period": "30 days",
            "salary_expectations": "30,000 AED / month",
            "work_authorization": "UAE Resident Visa",
            "preferred_titles": '["Senior Python Engineer", "Backend Architect"]',
            "preferred_industries": '["Fintech", "Cloud Software"]',
            "preferred_locations": '["Dubai", "Remote"]',
            "work_preference": "hybrid"
        }
        cand = Candidate(**candidate_data)
        db.add(cand)
        db.commit()
        db.refresh(cand)
        assert cand.id is not None

        # Step 2: Import a sample CV (generate real PDF on the fly)
        sample_cv_pdf = tmp_path / "Marcus_Vance_CV.pdf"
        doc = fitz.open()
        p = doc.new_page()
        p.insert_text(
            fitz.Point(50, 72),
            "Marcus Vance\nmarcus.vance@acceptance-test.org\n+971-55-9876543\nDubai, UAE\n"
            "Summary: Senior Python Engineer with 6+ years building microservices with FastAPI, PostgreSQL, Docker.\n"
            "Technical Skills: Python, FastAPI, Docker, PostgreSQL, Redis, Kubernetes, AWS, Git.\n"
            "Education: Bachelor of Science in Computer Science."
        )
        doc.save(str(sample_cv_pdf))
        doc.close()

        resume = ProfileManager.upload_cv(
            db=db,
            file_path=sample_cv_pdf,
            candidate_id=cand.id,
            version_name="Senior Engineer CV v1"
        )
        assert resume.id is not None
        assert resume.is_primary is True
        assert "FastAPI" in resume.raw_text

        # Step 3: Import at least five sample jobs
        source = db.query(JobSource).filter(JobSource.code == "linkedin").first()
        sample_jobs = [
            {
                "source_id": source.id,
                "external_job_id": "JOB-001",
                "title": "Senior Python Engineer",
                "company": "Apex Pay Global",
                "location": "Dubai, UAE",
                "employment_type": "Full-time",
                "job_url": "https://www.linkedin.com/jobs/view/9001?trk=public_jobs",
                "description_raw": "Seeking a Senior Python Engineer with strong FastAPI, PostgreSQL, and Docker experience.",
                "requirements": {"skills": ["Python", "FastAPI", "PostgreSQL", "Docker"], "experience_years": 5.0, "industry": "Fintech"}
            },
            {
                "source_id": source.id,
                "external_job_id": "JOB-002",
                "title": "Backend Microservices Architect",
                "company": "CloudWave Systems",
                "location": "Dubai, UAE",
                "employment_type": "Full-time",
                "job_url": "https://www.linkedin.com/jobs/view/9002?trk=public_jobs",
                "description_raw": "Looking for Backend Architect skilled in Python, Redis, and AWS.",
                "requirements": {"skills": ["Python", "AWS", "Redis"], "experience_years": 6.0, "industry": "Cloud Software"}
            },
            {
                "source_id": source.id,
                "external_job_id": "JOB-003",
                "title": "Java Spring Developer",
                "company": "Legacy Systems Corp",
                "location": "Abu Dhabi, UAE",
                "employment_type": "Full-time",
                "job_url": "https://www.linkedin.com/jobs/view/9003",
                "description_raw": "Java Spring Boot developer required with Hibernate and Oracle DB experience.",
                "requirements": {"skills": ["Java", "Spring Boot", "Oracle"], "experience_years": 4.0, "industry": "Banking"}
            },
            {
                "source_id": source.id,
                "external_job_id": "JOB-004",
                "title": "Frontend React Specialist",
                "company": "DesignCraft Studios",
                "location": "Remote",
                "employment_type": "Full-time",
                "job_url": "https://www.linkedin.com/jobs/view/9004",
                "description_raw": "React, Tailwind, and Next.js frontend UI specialist.",
                "requirements": {"skills": ["React", "TypeScript", "Tailwind"], "experience_years": 3.0, "industry": "Design"}
            },
            {
                # Job 5 is an intentional duplicate of Job 1 on another platform / URL
                "source_id": source.id,
                "external_job_id": "JOB-005",
                "title": "Senior Python Engineer",
                "company": "Apex Pay Global",
                "location": "Dubai, UAE",
                "employment_type": "Full-time",
                "job_url": "https://www.linkedin.com/jobs/view/9001?utm_source=email&refId=cross_alert",
                "description_raw": "Seeking a Senior Python Engineer with strong FastAPI, PostgreSQL, and Docker experience.",
                "requirements": {"skills": ["Python", "FastAPI", "PostgreSQL", "Docker"], "experience_years": 5.0, "industry": "Fintech"}
            }
        ]

        ingest_results = []
        for job_data in sample_jobs:
            res = await workflow.ingest_job(db, job_data, auto_score_candidate_id=cand.id)
            ingest_results.append(res)

        # Step 4: Identify duplicate jobs
        assert len(ingest_results) == 5
        job1_res = ingest_results[0]
        job5_res = ingest_results[4]
        assert job1_res["is_duplicate"] is False
        assert job5_res["is_duplicate"] is True
        assert job5_res["master_job_id"] == job1_res["job_id"]

        # Step 5: Calculate match scores
        score_job1 = db.query(JobScore).filter(JobScore.job_id == job1_res["job_id"]).first()
        score_job3 = db.query(JobScore).filter(JobScore.job_id == ingest_results[2]["job_id"]).first()
        assert score_job1 is not None
        assert score_job1.overall_score >= 85.0  # High match
        assert score_job3 is not None
        assert score_job3.overall_score < 50.0   # Low match (Java vs Python)

        # Step 6: Display suitable jobs
        suitable_scores = db.query(JobScore).filter(
            JobScore.candidate_id == cand.id,
            JobScore.overall_score >= 70.0
        ).all()
        assert len(suitable_scores) >= 1

        # Step 7 & 8: Generate a sample application & place in approval queue
        target_job_id = job1_res["job_id"]
        application = await workflow.prepare_application_for_job(db, target_job_id, cand.id)
        assert application.id is not None
        assert application.status == "QUEUED_FOR_APPROVAL"
        assert len(application.answers) > 0

        # Step 9: Approve a test application (explicit human decision)
        approved_app = ApprovalManager.approve_application(
            db=db,
            application_id=application.id,
            approved_by="Lead Reviewer",
            comments="Verified alignment with candidate goals and salary"
        )
        assert approved_app.status == "APPROVED"

        # Step 10: Verify application workflow records correct state (manual submission handoff)
        submitted_app = await SubmissionManager.submit_application(
            db=db,
            application_id=approved_app.id,
            submission_method="MANUAL_ASSISTED"
        )
        assert submitted_app.status == "REQUIRES_MANUAL_APPLY"
        assert submitted_app.applied_at is None

        # Step 11: Restart the application (simulate clean restart & state reconciliation)
        db.close()
        # Simulated fresh startup:
        init_db()
        reconciliation_res = reconcile_application_states()
        assert reconciliation_res["database_integrity"] == "OK"

        # Step 12: Verify that all records and states remain intact
        db_fresh = SessionLocal()
        reloaded_app = db_fresh.query(Application).filter(Application.id == submitted_app.id).first()
        assert reloaded_app is not None
        assert reloaded_app.status == "REQUIRES_MANUAL_APPLY"
        assert reloaded_app.job.title == "Senior Python Engineer"
        assert len(reloaded_app.approvals) == 1
        assert reloaded_app.approvals[0].decision == "APPROVED"
        assert len(reloaded_app.events) >= 3

    finally:
        # Clean up synthetic test records
        try:
            cand_test = db.query(Candidate).filter(Candidate.email == "marcus.vance@acceptance-test.org").first()
            if cand_test:
                db.query(Application).filter(Application.candidate_id == cand_test.id).delete(synchronize_session=False)
                db.query(Resume).filter(Resume.candidate_id == cand_test.id).delete(synchronize_session=False)
                db.delete(cand_test)
                db.commit()
        except Exception:
            pass
        db.close()
