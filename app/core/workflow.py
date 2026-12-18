"""
Workflow orchestrator coordinating discovery, posting sanitization, duplicate detection,
scoring, and application queuing.
"""
from typing import Dict, Any, Optional
import json
from sqlalchemy.orm import Session

from app.matching.duplicate_detector import DuplicateDetector
from app.matching.job_matcher import JobMatcher
from app.matching.posting_guard import analyze_posting
from app.matching.liveness import detect_repost_and_changes
from app.applications.application_manager import ApplicationManager
from app.database.models import Application
from app.database.repositories import JobRepository, CandidateRepository
from app.config import settings
from app.core.logging_config import logger


class ApplicationWorkflow:
    def __init__(self):
        self.matcher = JobMatcher()

    async def ingest_job(self, db: Session, job_data: dict, auto_score_candidate_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Ingest a discovered job listing:
        1. PostingGuard sanitization & ATS host check (before dedup/storage)
        2. Multi-signal duplicate detection & repost check
        3. Ingestion into database (with guard metadata persisted)
        4. Match scoring if candidate provided and not duplicate
        """
        raw_desc = job_data.get("description_raw", "")
        guard_result = analyze_posting(raw_desc, job_url=job_data.get("job_url"))
        sanitized_text = guard_result["cleaned_text"]

        sanitized_job_data = dict(job_data)
        sanitized_job_data["description_raw"] = sanitized_text

        is_dup, master_id, confidence, reason = DuplicateDetector.check_duplicate(db, sanitized_job_data)
        canonical_url = DuplicateDetector.canonicalize_url(job_data.get("job_url", ""))
        repost_info = detect_repost_and_changes(
            db,
            company=job_data["company"],
            title=job_data["title"],
            canonical_url=canonical_url,
            description_text=sanitized_text,
        )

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
            "description_raw": sanitized_text,
            "description_normalized": DuplicateDetector.normalize_text(sanitized_text),
            "duplicate_of_id": master_id if is_dup else None,
        }

        security_findings = {
            "instruction_lines": guard_result["instruction_lines"],
            "tampering_flags": guard_result["tampering_flags"],
            "mixed_script_words": guard_result["mixed_script_words"],
            "hidden_blocks_count": len(guard_result["hidden_blocks"]),
        }

        reqs = job_data.get("requirements") or {}
        elig_flags = dict(reqs.get("eligibility", {}))
        elig_flags["_security_verdict"] = guard_result["verdict"]
        elig_flags["_host_classification"] = guard_result["host_check"]["classification"]
        elig_flags["_security_findings"] = security_findings

        reqs_data = {
            "extracted_skills": json.dumps(reqs.get("skills", [])),
            "required_experience_years": reqs.get("experience_years", 0.0),
            "required_education": reqs.get("education"),
            "industry": reqs.get("industry"),
            "eligibility_flags": json.dumps(elig_flags),
        }

        job = JobRepository.create_job(db, job_record_data, reqs_data)
        logger.info(
            "Ingested Job #%d ('%s' at '%s') - Duplicate=%s Guard=%s Host=%s",
            job.id, job.title, job.company, is_dup,
            guard_result["verdict"], guard_result["host_check"]["classification"],
        )

        score_rec = None
        if auto_score_candidate_id and not is_dup:
            score_rec = self.matcher.evaluate_and_record_score(db, job.id, auto_score_candidate_id)

        return {
            "job_id": job.id,
            "is_duplicate": is_dup,
            "master_job_id": master_id,
            "duplicate_reason": reason,
            "score": score_rec.overall_score if score_rec else None,
            "security_verdict": guard_result["verdict"],
            "host_classification": guard_result["host_check"]["classification"],
            "security_findings": security_findings,
            "repost_info": repost_info,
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
