"""
API endpoints for Job discovery, filtering, inspection, and match scoring.
"""
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import desc

from app.database.database import get_db
from app.database.models import Job, JobSource, JobScore, Candidate
from app.matching.job_matcher import JobMatcher
from app.matching.liveness import probe_url_liveness, detect_repost_and_changes
from app.matching.posting_guard import verify_source_host
from app.matching.analytics import compute_skill_gaps, calibrate_scores
from app.core.workflow import ApplicationWorkflow
from app.browser.connectors.linkedin import LinkedInConnector
from app.browser.connectors.indeed import IndeedConnector
from app.browser.connectors.naukri_gulf import NaukriGulfConnector
from app.browser.connectors.foundit import FounditConnector

router = APIRouter()
workflow = ApplicationWorkflow()

@router.get("")
def list_jobs(
    source: Optional[str] = None,
    location: Optional[str] = None,
    min_score: Optional[float] = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    """List discovered jobs with platform, location, and score filtering."""
    query = db.query(Job)
    if source:
        query = query.join(JobSource).filter(JobSource.code == source)
    if location:
        query = query.filter(Job.location.ilike(f"%{location}%"))

    jobs = query.order_by(desc(Job.discovered_at)).offset(offset).limit(limit).all()

    results = []
    for j in jobs:
        score_rec = db.query(JobScore).filter(JobScore.job_id == j.id).first()
        score_val = score_rec.overall_score if score_rec else None
        
        if min_score is not None and (score_val is None or score_val < min_score):
            continue

        results.append({
            "id": j.id,
            "title": j.title,
            "company": j.company,
            "location": j.location,
            "employment_type": j.employment_type,
            "source": j.source.code if j.source else "unknown",
            "source_name": j.source.name if j.source else "Unknown",
            "job_url": j.job_url,
            "is_duplicate": j.duplicate_of_id is not None,
            "duplicate_of_id": j.duplicate_of_id,
            "overall_score": score_val,
            "is_eligible": score_rec.is_eligible if score_rec else True,
            "discovered_at": j.discovered_at
        })
    return results


@router.get("/analytics/skill-gaps")
def get_skill_gaps(candidate_id: Optional[int] = None, top_n: int = 15, db: Session = Depends(get_db)):
    """Aggregate missing skills across scored jobs to guide upskilling."""
    return compute_skill_gaps(db, candidate_id=candidate_id, top_n=top_n)


@router.get("/analytics/calibration")
def get_score_calibration(candidate_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Advisory calibration of match score bands and portals against interview/offer outcomes."""
    return calibrate_scores(db, candidate_id=candidate_id)


@router.get("/{job_id}")
def get_job_detail(job_id: int, db: Session = Depends(get_db)):
    """Retrieve full job details including extracted requirements and score explanation."""
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    score_rec = db.query(JobScore).filter(JobScore.job_id == job.id).first()
    repost_info = detect_repost_and_changes(
        db,
        company=job.company,
        title=job.title,
        canonical_url=job.canonical_url,
        description_text=job.description_raw,
        exclude_job_id=job.id,
        reference_discovered_at=job.discovered_at,
    )
    host_check = verify_source_host(job.job_url)

    security_verdict = "clean"
    security_findings = {}
    if job.requirements and job.requirements.eligibility_flags:
        import json as _json
        try:
            eflags = _json.loads(job.requirements.eligibility_flags)
            if isinstance(eflags, dict):
                security_verdict = eflags.get("_security_verdict", "clean")
                security_findings = eflags.get("_security_findings", {})
        except Exception:
            pass

    return {
        "id": job.id,
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "employment_type": job.employment_type,
        "salary_raw": job.salary_raw,
        "job_url": job.job_url,
        "canonical_url": job.canonical_url,
        "description_raw": job.description_raw,
        "source": job.source.name if job.source else "Unknown",
        "is_duplicate": job.duplicate_of_id is not None,
        "duplicate_of_id": job.duplicate_of_id,
        "host_classification": host_check["classification"],
        "security_verdict": security_verdict,
        "security_findings": security_findings,
        "repost_info": repost_info,
        "discovered_at": job.discovered_at,
        "score": {
            "overall_score": score_rec.overall_score,
            "title_score": score_rec.title_score,
            "skills_score": score_rec.skills_score,
            "experience_score": score_rec.experience_score,
            "industry_score": score_rec.industry_score,
            "location_score": score_rec.location_score,
            "salary_score": score_rec.salary_score,
            "eligibility_score": score_rec.eligibility_score,
            "is_eligible": score_rec.is_eligible,
            "explanation": score_rec.score_explanation
        } if score_rec else None
    }

@router.post("/discover")
async def trigger_discovery(
    candidate_id: int,
    keywords: str,
    location: str = "",
    portals: Optional[List[str]] = Query(default=None),
    max_details_per_portal: int = 10,
):
    """Run unified multi-portal discovery, scoring, and preparation from the dashboard API."""
    from app.services.discovery_service import run_multi_portal_discovery

    return await run_multi_portal_discovery(
        candidate_id=candidate_id,
        criteria={"keywords": keywords, "location": location},
        portals=portals,
        max_details_per_portal=max_details_per_portal,
    )


@router.post("/ingest")
async def ingest_job(job_data: dict, candidate_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Ingest a new job posting, check duplicates, and score against candidate profile."""
    # Ensure source exists
    source_code = job_data.get("source_code", "linkedin")
    source = db.query(JobSource).filter(JobSource.code == source_code).first()
    if not source:
        raise HTTPException(status_code=400, detail=f"Source '{source_code}' not found")

    job_data["source_id"] = source.id
    res = await workflow.ingest_job(db, job_data, auto_score_candidate_id=candidate_id)
    return res

@router.post("/{job_id}/score")
def recalculate_score(job_id: int, candidate_id: int, db: Session = Depends(get_db)):
    """Force re-score of a job against candidate profile."""
    matcher = JobMatcher()
    score_rec = matcher.evaluate_and_record_score(db, job_id, candidate_id)
    return {
        "job_id": job_id,
        "candidate_id": candidate_id,
        "overall_score": score_rec.overall_score,
        "is_eligible": score_rec.is_eligible,
        "explanation": score_rec.score_explanation
    }


@router.get("/{job_id}/liveness")
async def check_job_liveness(job_id: int, db: Session = Depends(get_db)):
    """Probe the posting URL to check whether the listing is live, closed, or uncertain."""
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    liveness = await probe_url_liveness(job.job_url)
    repost_info = detect_repost_and_changes(
        db,
        company=job.company,
        title=job.title,
        canonical_url=job.canonical_url,
        description_text=job.description_raw,
        exclude_job_id=job.id,
        reference_discovered_at=job.discovered_at,
    )
    return {"job_id": job_id, "liveness": liveness, "repost_info": repost_info}
