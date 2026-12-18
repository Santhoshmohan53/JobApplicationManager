"""
Database repositories providing safe transactional operations and query primitives.
"""
from datetime import datetime, timezone
from typing import List, Optional, Tuple
import json
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_, desc
from app.database.models import (
    Candidate, Resume, Skill, JobSource, Job, JobRequirement,
    JobScore, Application, ApplicationAnswer, ApplicationEvent,
    Approval, BrowserSession, SearchRun, FollowUp, SystemEvent, utcnow
)

class CandidateRepository:
    @staticmethod
    def get_by_id(db: Session, candidate_id: int) -> Optional[Candidate]:
        return db.query(Candidate).filter(Candidate.id == candidate_id).first()

    @staticmethod
    def get_by_email(db: Session, email: str) -> Optional[Candidate]:
        return db.query(Candidate).filter(Candidate.email == email).first()

    @staticmethod
    def get_primary_candidate(db: Session) -> Optional[Candidate]:
        # Prioritize real candidate with active resumes (excluding synthetic test accounts)
        cand = db.query(Candidate).join(Resume)\
            .filter(~Candidate.email.like("%@example.com"), ~Candidate.email.like("%@acceptance-test.org"))\
            .order_by(desc(Resume.created_at)).first()
        if not cand:
            # Fallback to any candidate with active resumes
            cand = db.query(Candidate).join(Resume).order_by(desc(Resume.created_at)).first()
        if not cand:
            cand = db.query(Candidate).order_by(desc(Candidate.updated_at), desc(Candidate.id)).first()
        return cand

    @staticmethod
    def list_all(db: Session) -> List[Candidate]:
        return db.query(Candidate).order_by(desc(Candidate.updated_at)).all()

    @staticmethod
    def create_or_update(db: Session, candidate_data: dict) -> Candidate:
        email = candidate_data.get("email")
        candidate = db.query(Candidate).filter(Candidate.email == email).first()
        if not candidate:
            candidate = Candidate(**candidate_data)
            db.add(candidate)
        else:
            for key, val in candidate_data.items():
                if hasattr(candidate, key):
                    setattr(candidate, key, val)
            candidate.updated_at = utcnow()
        db.commit()
        db.refresh(candidate)
        return candidate


class ResumeRepository:
    @staticmethod
    def get_by_hash(db: Session, file_hash: str) -> Optional[Resume]:
        return db.query(Resume).filter(Resume.file_hash == file_hash).first()

    @staticmethod
    def get_by_id(db: Session, resume_id: int) -> Optional[Resume]:
        return db.query(Resume).filter(Resume.id == resume_id).first()

    @staticmethod
    def list_by_candidate(db: Session, candidate_id: int) -> List[Resume]:
        return db.query(Resume).filter(Resume.candidate_id == candidate_id).order_by(desc(Resume.created_at)).all()

    @staticmethod
    def create_resume(db: Session, resume_data: dict) -> Resume:
        # If this is marked as primary, un-mark previous primary resumes
        if resume_data.get("is_primary"):
            db.query(Resume).filter(Resume.candidate_id == resume_data["candidate_id"]).update({"is_primary": False})
        resume = Resume(**resume_data)
        db.add(resume)
        db.commit()
        db.refresh(resume)
        return resume


class JobSourceRepository:
    @staticmethod
    def get_all(db: Session) -> List[JobSource]:
        return db.query(JobSource).all()

    @staticmethod
    def get_by_code(db: Session, code: str) -> Optional[JobSource]:
        return db.query(JobSource).filter(JobSource.code == code).first()

    @staticmethod
    def ensure_default_sources(db: Session) -> None:
        default_sources = [
            {"code": "linkedin", "name": "LinkedIn", "base_url": "https://www.linkedin.com"},
            {"code": "indeed", "name": "Indeed", "base_url": "https://www.indeed.com"},
            {"code": "naukri_gulf", "name": "Naukri Gulf", "base_url": "https://www.naukrigulf.com"},
            {"code": "foundit", "name": "Foundit", "base_url": "https://www.founditgulf.com"},
            {"code": "bayt", "name": "Bayt", "base_url": "https://www.bayt.com"},
            {"code": "gulftalent", "name": "GulfTalent", "base_url": "https://www.gulftalent.com"},
        ]
        for src in default_sources:
            existing = db.query(JobSource).filter(JobSource.code == src["code"]).first()
            if not existing:
                db.add(JobSource(
                    code=src["code"],
                    name=src["name"],
                    base_url=src["base_url"],
                    is_active=True,
                    config=json.dumps({"rate_limit_per_min": 10})
                ))
        db.commit()


class JobRepository:
    @staticmethod
    def get_by_id(db: Session, job_id: int) -> Optional[Job]:
        return db.query(Job).filter(Job.id == job_id).first()

    @staticmethod
    def get_by_canonical_url(db: Session, canonical_url: str) -> Optional[Job]:
        return db.query(Job).filter(Job.canonical_url == canonical_url).first()

    @staticmethod
    def find_potential_duplicates(db: Session, company: str, title: str) -> List[Job]:
        return db.query(Job).filter(
            Job.company.ilike(company.strip()),
            Job.title.ilike(title.strip())
        ).all()

    @staticmethod
    def create_job(db: Session, job_data: dict, requirements_data: Optional[dict] = None) -> Job:
        job = Job(**job_data)
        db.add(job)
        db.flush()
        if requirements_data:
            requirements_data["job_id"] = job.id
            req = JobRequirement(**requirements_data)
            db.add(req)
        db.commit()
        db.refresh(job)
        return job

    @staticmethod
    def list_jobs(db: Session, limit: int = 100, offset: int = 0, source_code: Optional[str] = None) -> List[Job]:
        query = db.query(Job)
        if source_code:
            query = query.join(JobSource).filter(JobSource.code == source_code)
        return query.order_by(desc(Job.discovered_at)).offset(offset).limit(limit).all()


class ApplicationRepository:
    @staticmethod
    def get_by_id(db: Session, application_id: str) -> Optional[Application]:
        return db.query(Application).filter(Application.id == application_id).first()

    @staticmethod
    def get_by_job_and_candidate(db: Session, job_id: int, candidate_id: int) -> Optional[Application]:
        return db.query(Application).filter(
            Application.job_id == job_id,
            Application.candidate_id == candidate_id
        ).first()

    @staticmethod
    def create_application(db: Session, job_id: int, candidate_id: int, resume_id: Optional[int] = None, notes: str = "") -> Application:
        existing = ApplicationRepository.get_by_job_and_candidate(db, job_id, candidate_id)
        if existing:
            raise ValueError(f"Application already exists for job {job_id} and candidate {candidate_id}")

        app = Application(
            job_id=job_id,
            candidate_id=candidate_id,
            resume_id=resume_id,
            status="QUEUED_FOR_APPROVAL",
            submission_method="MANUAL_ASSISTED",
            notes=notes
        )
        db.add(app)
        db.flush()

        event = ApplicationEvent(
            application_id=app.id,
            event_type="CREATED",
            old_status=None,
            new_status="QUEUED_FOR_APPROVAL",
            details="Application drafted and queued for mandatory user approval"
        )
        db.add(event)
        db.commit()
        db.refresh(app)
        return app

    @staticmethod
    def update_status(db: Session, application_id: str, new_status: str, details: str = "") -> Application:
        app = ApplicationRepository.get_by_id(db, application_id)
        if not app:
            raise ValueError(f"Application {application_id} not found")

        old_status = app.status
        app.status = new_status
        app.updated_at = utcnow()
        if new_status == "SUBMITTED":
            app.applied_at = utcnow()

        event = ApplicationEvent(
            application_id=app.id,
            event_type="STATUS_CHANGE",
            old_status=old_status,
            new_status=new_status,
            details=details
        )
        db.add(event)
        db.commit()
        db.refresh(app)
        return app


class SystemEventRepository:
    @staticmethod
    def log_event(db: Session, event_type: str, severity: str, message: str, context: Optional[dict] = None) -> SystemEvent:
        evt = SystemEvent(
            event_type=event_type,
            severity=severity,
            message=message,
            context_data=json.dumps(context) if context else None
        )
        db.add(evt)
        db.commit()
        db.refresh(evt)
        return evt
