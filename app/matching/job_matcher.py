"""
Job Matcher orchestrator.
Coordinates eligibility evaluation and transparent scoring, persisting results into JobScore.
"""
import json
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session

from app.database.models import Job, Candidate, JobScore, utcnow
from app.matching.eligibility import EligibilityChecker
from app.matching.scoring import JobScorer
from app.documents.profile_manager import ProfileManager
from app.core.logging_config import logger

class JobMatcher:
    def __init__(self, scorer: Optional[JobScorer] = None):
        self.scorer = scorer or JobScorer()

    def evaluate_and_record_score(self, db: Session, job_id: int, candidate_id: int) -> JobScore:
        """
        Evaluate candidate against a specific job, compute transparent score, and record into DB.
        """
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise ValueError(f"Job {job_id} not found")

        candidate_profile = ProfileManager.get_candidate_master_profile(db, candidate_id)

        job_details = {
            "id": job.id,
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "employment_type": job.employment_type,
            "salary_raw": job.salary_raw,
            "salary_min": job.salary_min,
            "salary_max": job.salary_max,
            "description": job.description_raw
        }

        job_reqs = {}
        if job.requirements:
            job_reqs = {
                "extracted_skills": json.loads(job.requirements.extracted_skills or "[]"),
                "required_experience_years": job.requirements.required_experience_years,
                "required_education": job.requirements.required_education,
                "industry": job.requirements.industry,
                "eligibility_flags": json.loads(job.requirements.eligibility_flags or "{}")
            }

        # 1. Hard Eligibility check
        is_eligible, disqualifiers = EligibilityChecker.assess_eligibility(
            candidate_profile=candidate_profile,
            job_requirements=job_reqs
        )

        # 2. Transparent 100-point scoring
        score_data = self.scorer.score_match(
            candidate_profile=candidate_profile,
            job_details=job_details,
            job_requirements=job_reqs
        )

        # If hard eligibility fails, explicitly note in score and explanation
        if not is_eligible:
            score_data["score_explanation"] = f"[DISQUALIFIED: {', '.join(disqualifiers)}] | " + score_data["score_explanation"]

        # 3. Create or update JobScore record
        existing_score = db.query(JobScore).filter(
            JobScore.job_id == job_id,
            JobScore.candidate_id == candidate_id
        ).first()

        if not existing_score:
            score_rec = JobScore(
                job_id=job_id,
                candidate_id=candidate_id,
                overall_score=score_data["overall_score"],
                title_score=score_data["title_score"],
                skills_score=score_data["skills_score"],
                experience_score=score_data["experience_score"],
                industry_score=score_data["industry_score"],
                location_score=score_data["location_score"],
                salary_score=score_data["salary_score"],
                eligibility_score=score_data["eligibility_score"],
                is_eligible=is_eligible,
                matching_skills=json.dumps(score_data["matching_skills"]),
                missing_skills=json.dumps(score_data["missing_skills"]),
                mismatches=json.dumps(score_data["mismatches"]),
                score_explanation=score_data["score_explanation"],
                calculated_at=utcnow()
            )
            db.add(score_rec)
        else:
            existing_score.overall_score = score_data["overall_score"]
            existing_score.title_score = score_data["title_score"]
            existing_score.skills_score = score_data["skills_score"]
            existing_score.experience_score = score_data["experience_score"]
            existing_score.industry_score = score_data["industry_score"]
            existing_score.location_score = score_data["location_score"]
            existing_score.salary_score = score_data["salary_score"]
            existing_score.eligibility_score = score_data["eligibility_score"]
            existing_score.is_eligible = is_eligible
            existing_score.matching_skills = json.dumps(score_data["matching_skills"])
            existing_score.missing_skills = json.dumps(score_data["missing_skills"])
            existing_score.mismatches = json.dumps(score_data["mismatches"])
            existing_score.score_explanation = score_data["score_explanation"]
            existing_score.calculated_at = utcnow()
            score_rec = existing_score

        db.commit()
        db.refresh(score_rec)
        logger.info("Computed match score %.1f (eligible=%s) for Job #%d, Candidate #%d",
                    score_rec.overall_score, is_eligible, job_id, candidate_id)
        return score_rec
