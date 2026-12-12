"""
Workflow orchestrator coordinating discovery, duplicate detection, scoring,
and application queuing.
"""
from typing import Dict, Any, List, Optional
import json
from sqlalchemy.orm import Session

from app.database.models import Job, JobRequirement, JobScore, Application, JobSource, utcnow
from app.matching.duplicate_detector import DuplicateDetector
from app.matching.job_matcher import JobMatcher
from app.applications.application_manager import ApplicationManager
from app.database.repositories import JobRepository, CandidateRepository
from app.config import settings
from app.core.logging_config import logger

class ApplicationWorkflow:
    def __init__(self):
        self.matcher = JobMatcher()

    async def ingest_job(self, db: Session, job_data: dict, auto_score_candidate_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Ingest a discovered job listing:
        1. Multi-signal duplicate detection
        2. Ingestion into database
        3. Match scoring if candidate provided and not duplicate
        """
        is_dup, master_id, confidence, reason = DuplicateDetector.check_duplicate(db, job_data)
        
        canonical_url = DuplicateDetector.canonicalize_url(job_data.get("job_url", ""))
        
        job_record_data = {
            "source_id": job_data["source_id"],
            "external_job_id": job_data.get("external_job_id"),
            "title": job_data["title"],
            "company": job_data["company"],
            "location": job_data.get("location"),
            "employment_type": job_data.get("employment_type"),
            "salary_raw": job_data.get("salary_raw"),
            "salary_min": job_data.get("salary_min"),
            "salary_max": job_data.get("salary_max"),
            "job_url": job_data["job_url"],
            "canonical_url": canonical_url,
            "description_raw": job_data["description_raw"],
            "description_normalized": DuplicateDetector.normalize_text(job_data["description_raw"]),
            "duplicate_of_id": master_id if is_dup else None
        }

        # Extracted requirements if provided
        reqs_data = None
        if "requirements" in job_data:
            reqs = job_data["requirements"]
            reqs_data = {
                "extracted_skills": json.dumps(reqs.get("skills", [])),
                "required_experience_years": reqs.get("experience_years", 0.0),
                "required_education": reqs.get("education"),
                "industry": reqs.get("industry"),
                "eligibility_flags": json.dumps(reqs.get("eligibility", {}))
            }

        job = JobRepository.create_job(db, job_record_data, reqs_data)
        logger.info("Ingested Job #%d ('%s' at '%s') - Duplicate=%s", job.id, job.title, job.company, is_dup)

        score_rec = None
        if auto_score_candidate_id and not is_dup:
            score_rec = self.matcher.evaluate_and_record_score(db, job.id, auto_score_candidate_id)

        return {
            "job_id": job.id,
            "is_duplicate": is_dup,
            "master_job_id": master_id,
            "duplicate_reason": reason,
            "score": score_rec.overall_score if score_rec else None
        }

    async def prepare_application_for_job(
        self,
        db: Session,
        job_id: int,
        candidate_id: int,
        min_score: Optional[float] = None,
    ) -> Application:
        """Prepare application and queue for mandatory approval, enforcing preparation score threshold."""
        threshold = float(settings.AGENT_MIN_SCORE) if min_score is None else float(min_score)
        return await ApplicationManager.prepare_application(
            db, job_id, candidate_id, min_score=threshold
        )
