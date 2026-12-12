"""
Job Matcher orchestrator.
Coordinates eligibility evaluation and transparent scoring, persisting results into JobScore.
"""
import json
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session

from app.database.models import Job, Candidate, JobScore, JobRequirement, utcnow
from app.matching.eligibility import EligibilityChecker
from app.matching.scoring import JobScorer
from app.documents.profile_manager import ProfileManager
from app.ai.llamacpp_provider import LlamaCppProvider
from app.core.logging_config import logger


_PROCUREMENT_SKILL_KEYWORDS = (
    "strategic sourcing", "contract management", "supplier development", "negotiation",
    "procurement analytics", "supply chain", "cost reduction", "risk management",
    "logistics", "vendor management", "category management", "digital transformation",
    "sap", "oracle", "erp", "data analysis", "python", "sql", "rfp", "rfq",
    "tendering", "incoterms", "inventory management", "customs clearance",
    "indirect procurement", "direct procurement", "capex", "opex", "stakeholder management",
)

_INDUSTRY_KEYWORDS = {
    "fmcg": "FMCG",
    "food": "Food & Beverage",
    "hospitality": "Hospitality",
    "real estate": "Real Estate",
    "construction": "Construction",
    "oil & gas": "Oil & Gas",
    "e-commerce": "E-Commerce",
    "retail": "Retail",
    "banking": "Banking",
    "healthcare": "Healthcare",
    "technology": "Technology",
    "automotive": "Automotive",
    "logistics": "Logistics",
    "supply chain": "Supply Chain",
    "procurement": "Procurement",
}

class JobMatcher:
    def __init__(self, scorer: Optional[JobScorer] = None):
        self.scorer = scorer or JobScorer()

    def evaluate_and_record_score(
        self,
        db: Session,
        job_id: int,
        candidate_id: int,
        force_recalculate: bool = False,
    ) -> JobScore:
        """
        Evaluate candidate against a specific job, compute transparent score, and record into DB.
        Returns cached JobScore immediately when already computed unless force_recalculate=True.
        """
        if not force_recalculate:
            cached_score = db.query(JobScore).filter(
                JobScore.job_id == job_id,
                JobScore.candidate_id == candidate_id
            ).first()
            if cached_score is not None:
                job_obj = db.query(Job).filter(Job.id == job_id).first()
                is_stale = False
                if job_obj is not None:
                    desc_now = (job_obj.description_raw or "").strip()
                    now_stub = (
                        not desc_now
                        or len(desc_now) < 80
                        or (len(desc_now) < 160 and desc_now.startswith(("Title:", "Job Title:")))
                    )
                    mm_cached = json.loads(cached_score.mismatches or "{}")
                    if mm_cached.get("evaluation_status") == "DESCRIPTION_PENDING" and not now_stub:
                        is_stale = True
                    elif not now_stub and job_obj.requirements is None:
                        is_stale = True
                    elif job_obj.requirements is not None and cached_score.calculated_at is not None:
                        req_ts = job_obj.requirements.created_at
                        calc_ts = cached_score.calculated_at
                        if req_ts is not None and req_ts.replace(tzinfo=None) > calc_ts.replace(tzinfo=None):
                            is_stale = True
                if not is_stale:
                    return cached_score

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

        desc_raw = (job.description_raw or "").strip()
        is_stub_desc = (
            not desc_raw
            or len(desc_raw) < 80
            or (len(desc_raw) < 160 and desc_raw.startswith(("Title:", "Job Title:")))
        )

        # Extract and persist deterministic requirements from full description when missing
        if not job.requirements and not is_stub_desc:
            det = LlamaCppProvider._extract_deterministic_facts(desc_raw)
            desc_low = desc_raw.lower()
            extracted_skills = [kw.title() for kw in _PROCUREMENT_SKILL_KEYWORDS if kw in desc_low]
            industry = ""
            for kw, label in _INDUSTRY_KEYWORDS.items():
                if kw in desc_low:
                    industry = label
                    break
            elig_flags = {
                "mandatory_certifications": det.get("mandatory_certifications", []),
                "preferred_certifications": det.get("preferred_certifications", []),
                "compliance_standards": det.get("compliance_standards", []),
                "specialized_experience_years": det.get("specialized_experience_years"),
                "specialized_experience_domain": det.get("specialized_experience_domain"),
                "experience_requirement_status": det.get("experience_requirement_status"),
                "education_requirement_type": det.get("education_requirement_type"),
                "unclear_requirements": det.get("unclear_requirements", []),
            }
            req_row = JobRequirement(
                job_id=job.id,
                extracted_skills=json.dumps(extracted_skills),
                required_experience_years=float(det.get("required_experience_years") or 0.0),
                required_education=det.get("required_education"),
                industry=industry or None,
                eligibility_flags=json.dumps(elig_flags),
            )
            db.add(req_row)
            db.flush()
            db.refresh(job)

        job_reqs = {}
        if job.requirements:
            elig_flags = json.loads(job.requirements.eligibility_flags or "{}")
            job_reqs = {
                "extracted_skills": json.loads(job.requirements.extracted_skills or "[]"),
                "required_experience_years": job.requirements.required_experience_years,
                "required_education": job.requirements.required_education,
                "industry": job.requirements.industry,
                "eligibility_flags": elig_flags,
                "mandatory_certifications": elig_flags.get("mandatory_certifications", []),
                "preferred_certifications": elig_flags.get("preferred_certifications", []),
                "compliance_standards": elig_flags.get("compliance_standards", []),
                "work_authorization_required": elig_flags.get("work_authorization_required"),
                "employment_location_type": elig_flags.get("employment_location_type"),
                "specialized_experience_years": elig_flags.get("specialized_experience_years"),
                "specialized_experience_domain": elig_flags.get("specialized_experience_domain"),
            }

        # 1. Hard Eligibility check (3-state: ELIGIBLE / INELIGIBLE / NEEDS_CONFIRMATION)
        elig_res = EligibilityChecker.assess_eligibility_detailed(
            candidate_profile=candidate_profile,
            job_requirements=job_reqs,
            job_details=job_details,
        )
        elig_state = elig_res["state"]
        is_eligible = elig_res["is_eligible"]
        disqualifiers = list(elig_res["all_reasons"])

        # Gate incomplete descriptions: never grant ELIGIBLE or a silent default score without full description
        if is_stub_desc and not job.requirements:
            if elig_state == "ELIGIBLE":
                elig_state = "NEEDS_CONFIRMATION"
                is_eligible = False
            disqualifiers.append("DESCRIPTION_PENDING: Full vacancy description not extracted; cannot verify mandatory requirements.")
            score_data = {
                "overall_score": 0.0,
                "title_score": 0.0,
                "skills_score": 0.0,
                "experience_score": 0.0,
                "industry_score": 0.0,
                "location_score": 0.0,
                "salary_score": 0.0,
                "eligibility_score": 0.0,
                "matching_skills": [],
                "missing_skills": [],
                "mismatches": {
                    "eligibility_state": elig_state,
                    "evaluation_status": "DESCRIPTION_PENDING",
                },
                "score_explanation": f"[DESCRIPTION_PENDING / {elig_state}: {', '.join(disqualifiers)}]",
            }
        else:
            # 2. Transparent 100-point scoring
            score_data = self.scorer.score_match(
                candidate_profile=candidate_profile,
                job_details=job_details,
                job_requirements=job_reqs
            )
            score_data["mismatches"]["eligibility_state"] = elig_state
            score_data["mismatches"]["evaluation_status"] = "EVALUATED"

            # High numerical score can NEVER override INELIGIBLE or NEEDS_CONFIRMATION
            if elig_state == "INELIGIBLE":
                score_data["overall_score"] = min(float(score_data["overall_score"]), 39.0)
                score_data["eligibility_score"] = 0.0
                score_data["score_explanation"] = f"[INELIGIBLE: {', '.join(disqualifiers)}] | " + score_data["score_explanation"]
            elif elig_state == "NEEDS_CONFIRMATION":
                prev_elig = float(score_data.get("eligibility_score") or 0.0)
                score_data["eligibility_score"] = 0.0
                score_data["overall_score"] = round(max(0.0, float(score_data["overall_score"]) - prev_elig), 1)
                score_data["score_explanation"] = f"[NEEDS_CONFIRMATION: {', '.join(disqualifiers)}] | " + score_data["score_explanation"]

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
