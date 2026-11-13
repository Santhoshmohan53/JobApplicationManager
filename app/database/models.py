"""
SQLAlchemy ORM models for JobApplicationManager.
Enforces foreign keys, indexes, uniqueness, and auditable history.
"""
from datetime import datetime, timezone
import uuid
from sqlalchemy import (
    Column, Integer, String, Float, Boolean, Text, DateTime, ForeignKey, Index, UniqueConstraint
)
from sqlalchemy.orm import relationship
from app.database.database import Base

def utcnow():
    return datetime.now(timezone.utc)

class Candidate(Base):
    __tablename__ = "candidates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=False, unique=True, index=True)
    phone = Column(String(50), nullable=True)
    location = Column(String(255), nullable=True)
    notice_period = Column(String(100), nullable=True)
    salary_expectations = Column(String(100), nullable=True)
    work_authorization = Column(String(255), nullable=True)
    preferred_titles = Column(Text, nullable=True)        # JSON array
    preferred_industries = Column(Text, nullable=True)    # JSON array
    preferred_locations = Column(Text, nullable=True)     # JSON array
    work_preference = Column(String(50), default="any")   # remote, hybrid, office, any
    raw_profile_data = Column(Text, nullable=True)        # JSON master details
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    resumes = relationship("Resume", back_populates="candidate", cascade="all, delete-orphan")
    skills = relationship("Skill", back_populates="candidate", cascade="all, delete-orphan")
    applications = relationship("Application", back_populates="candidate", cascade="all, delete-orphan")
    job_scores = relationship("JobScore", back_populates="candidate", cascade="all, delete-orphan")


class Resume(Base):
    __tablename__ = "resumes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    candidate_id = Column(Integer, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    version_name = Column(String(255), nullable=False)
    file_name = Column(String(255), nullable=False)
    file_path = Column(String(1024), nullable=False)
    file_hash = Column(String(64), nullable=False, index=True)  # SHA-256
    file_type = Column(String(10), nullable=False)              # pdf, docx
    raw_text = Column(Text, nullable=False)
    parsed_data = Column(Text, nullable=True)                   # JSON structured data
    is_primary = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="resumes")
    applications = relationship("Application", back_populates="resume")


class Skill(Base):
    __tablename__ = "skills"

    id = Column(Integer, primary_key=True, autoincrement=True)
    candidate_id = Column(Integer, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_name = Column(String(100), nullable=False, index=True)
    category = Column(String(100), nullable=True)
    years_of_experience = Column(Float, default=0.0)
    proficiency = Column(String(50), default="intermediate")
    created_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="skills")
    __table_args__ = (UniqueConstraint("candidate_id", "skill_name", name="uq_candidate_skill"),)


class JobSource(Base):
    __tablename__ = "job_sources"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(50), nullable=False, unique=True, index=True)  # linkedin, indeed, naukri_gulf, foundit
    name = Column(String(100), nullable=False)
    base_url = Column(String(500), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    config = Column(Text, nullable=True)                               # JSON config
    last_search_at = Column(DateTime, nullable=True)

    jobs = relationship("Job", back_populates="source")
    browser_sessions = relationship("BrowserSession", back_populates="source")
    search_runs = relationship("SearchRun", back_populates="source")


class Job(Base):
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, ForeignKey("job_sources.id"), nullable=False, index=True)
    external_job_id = Column(String(255), nullable=True, index=True)
    title = Column(String(255), nullable=False, index=True)
    company = Column(String(255), nullable=False, index=True)
    location = Column(String(255), nullable=True)
    employment_type = Column(String(100), nullable=True)
    salary_raw = Column(String(255), nullable=True)
    salary_min = Column(Float, nullable=True)
    salary_max = Column(Float, nullable=True)
    job_url = Column(Text, nullable=False)
    canonical_url = Column(String(1024), nullable=True, index=True)
    description_raw = Column(Text, nullable=False)
    description_normalized = Column(Text, nullable=True)
    date_posted = Column(DateTime, nullable=True)
    discovered_at = Column(DateTime, default=utcnow, nullable=False)
    duplicate_of_id = Column(Integer, ForeignKey("jobs.id"), nullable=True, index=True)

    source = relationship("JobSource", back_populates="jobs")
    requirements = relationship("JobRequirement", uselist=False, back_populates="job", cascade="all, delete-orphan")
    scores = relationship("JobScore", back_populates="job", cascade="all, delete-orphan")
    applications = relationship("Application", back_populates="job", cascade="all, delete-orphan")
    duplicates = relationship("Job", backref="master_job", remote_side=[id])

    __table_args__ = (
        Index("ix_jobs_company_title", "company", "title"),
    )


class JobRequirement(Base):
    __tablename__ = "job_requirements"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    extracted_skills = Column(Text, nullable=True)        # JSON list
    required_experience_years = Column(Float, default=0.0)
    required_education = Column(String(255), nullable=True)
    industry = Column(String(255), nullable=True)
    eligibility_flags = Column(Text, nullable=True)       # JSON dict of requirements
    created_at = Column(DateTime, default=utcnow, nullable=False)

    job = relationship("Job", back_populates="requirements")


class JobScore(Base):
    __tablename__ = "job_scores"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    candidate_id = Column(Integer, ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    overall_score = Column(Float, nullable=False)
    title_score = Column(Float, default=0.0)
    skills_score = Column(Float, default=0.0)
    experience_score = Column(Float, default=0.0)
    industry_score = Column(Float, default=0.0)
    location_score = Column(Float, default=0.0)
    salary_score = Column(Float, default=0.0)
    eligibility_score = Column(Float, default=0.0)
    is_eligible = Column(Boolean, default=True, nullable=False)
    matching_skills = Column(Text, nullable=True)         # JSON list
    missing_skills = Column(Text, nullable=True)          # JSON list
    mismatches = Column(Text, nullable=True)              # JSON dict
    score_explanation = Column(Text, nullable=True)
    calculated_at = Column(DateTime, default=utcnow, nullable=False)

    job = relationship("Job", back_populates="scores")
    candidate = relationship("Candidate", back_populates="job_scores")

    __table_args__ = (
        UniqueConstraint("job_id", "candidate_id", name="uq_job_candidate_score"),
    )


class Application(Base):
    __tablename__ = "applications"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False, index=True)
    candidate_id = Column(Integer, ForeignKey("candidates.id"), nullable=False, index=True)
    resume_id = Column(Integer, ForeignKey("resumes.id"), nullable=True)
    status = Column(String(50), default="DRAFT", nullable=False, index=True)
    # Valid statuses: DRAFT, QUEUED_FOR_APPROVAL, APPROVED, SUBMITTED, REQUIRES_VERIFICATION, REJECTED, INTERVIEW, OFFER, WITHDRAWN
    submission_method = Column(String(50), default="MANUAL_ASSISTED")  # MANUAL_ASSISTED, AUTOMATED
    submission_result = Column(Text, nullable=True)
    applied_at = Column(DateTime, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    job = relationship("Job", back_populates="applications")
    candidate = relationship("Candidate", back_populates="applications")
    resume = relationship("Resume", back_populates="applications")
    answers = relationship("ApplicationAnswer", back_populates="application", cascade="all, delete-orphan")
    events = relationship("ApplicationEvent", back_populates="application", cascade="all, delete-orphan")
    approvals = relationship("Approval", back_populates="application", cascade="all, delete-orphan")
    followups = relationship("FollowUp", back_populates="application", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("job_id", "candidate_id", name="uq_application_job_candidate"),
    )


class ApplicationAnswer(Base):
    __tablename__ = "application_answers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    application_id = Column(String(36), ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True)
    question_text = Column(Text, nullable=False)
    drafted_answer = Column(Text, nullable=False)
    final_answer = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    application = relationship("Application", back_populates="answers")


class ApplicationEvent(Base):
    __tablename__ = "application_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    application_id = Column(String(36), ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(50), nullable=False)
    old_status = Column(String(50), nullable=True)
    new_status = Column(String(50), nullable=False)
    details = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    application = relationship("Application", back_populates="events")


class Approval(Base):
    __tablename__ = "approvals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    application_id = Column(String(36), ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True)
    decision = Column(String(50), nullable=False)  # APPROVED, REJECTED, MODIFIED
    approved_by = Column(String(100), default="user", nullable=False)
    comments = Column(Text, nullable=True)
    decided_at = Column(DateTime, default=utcnow, nullable=False)

    application = relationship("Application", back_populates="approvals")


class BrowserSession(Base):
    __tablename__ = "browser_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, ForeignKey("job_sources.id"), nullable=False, index=True)
    session_name = Column(String(100), nullable=False)
    profile_dir = Column(String(1024), nullable=False)
    last_active_at = Column(DateTime, nullable=True)
    status = Column(String(50), default="ACTIVE")  # ACTIVE, EXPIRED, LOCKED, ERROR
    is_logged_in = Column(Boolean, default=False)
    failure_count = Column(Integer, default=0)

    source = relationship("JobSource", back_populates="browser_sessions")


class SearchRun(Base):
    __tablename__ = "search_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, ForeignKey("job_sources.id"), nullable=False, index=True)
    criteria = Column(Text, nullable=True)  # JSON criteria
    jobs_found = Column(Integer, default=0)
    jobs_ingested = Column(Integer, default=0)
    duplicates_found = Column(Integer, default=0)
    started_at = Column(DateTime, default=utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)
    status = Column(String(50), default="RUNNING")  # RUNNING, COMPLETED, FAILED
    error_message = Column(Text, nullable=True)

    source = relationship("JobSource", back_populates="search_runs")


class FollowUp(Base):
    __tablename__ = "followups"

    id = Column(Integer, primary_key=True, autoincrement=True)
    application_id = Column(String(36), ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True)
    due_date = Column(DateTime, nullable=False)
    action_required = Column(String(255), nullable=False)
    completed = Column(Boolean, default=False, nullable=False)
    completed_at = Column(DateTime, nullable=True)
    notes = Column(Text, nullable=True)

    application = relationship("Application", back_populates="followups")


class SystemEvent(Base):
    __tablename__ = "system_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String(100), nullable=False)
    severity = Column(String(50), default="INFO", nullable=False)  # INFO, WARNING, ERROR, CRITICAL
    message = Column(Text, nullable=False)
    context_data = Column(Text, nullable=True)  # JSON
    created_at = Column(DateTime, default=utcnow, nullable=False)
