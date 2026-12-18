"""
Skill-Gap Aggregation and Outcome-to-Score Calibration Analytics.
Adapted from career-ops/upskill.mjs, calibrate.mjs, analyze-patterns.mjs and ai-job-search /upskill.
"""
from collections import Counter
import json
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.database.models import Application, JobScore

POST_SUBMISSION_STATUSES = frozenset({
    "SUBMITTED", "REQUIRES_VERIFICATION", "INTERVIEW", "OFFER", "REJECTED", "WITHDRAWN"
})


def safe_json_str_list(raw_val: Optional[str]) -> List[str]:
    """Parse a JSON list of strings safely, returning [] on malformed JSON or wrong types."""
    if not raw_val:
        return []
    try:
        parsed = json.loads(raw_val)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [item.strip() for item in parsed if isinstance(item, str) and item.strip()]


def compute_skill_gaps(db: Session, candidate_id: Optional[int] = None, top_n: int = 15) -> Dict[str, Any]:
    """
    Aggregate missing_skills across scored jobs to prioritize upskilling ROI.
    """
    query = db.query(JobScore)
    if candidate_id is not None:
        query = query.filter(JobScore.candidate_id == candidate_id)

    scores = query.all()
    missing_counter: Counter[str] = Counter()
    matched_counter: Counter[str] = Counter()

    for sc in scores:
        for sk in safe_json_str_list(sc.missing_skills):
            missing_counter[sk] += 1
        for sk in safe_json_str_list(sc.matching_skills):
            matched_counter[sk] += 1

    top_missing = [
        {"skill": skill, "count": count, "coverage_gap_pct": round((count / len(scores)) * 100, 1)}
        for skill, count in missing_counter.most_common(top_n)
    ]

    return {
        "jobs_analyzed": len(scores),
        "top_missing_skills": top_missing,
        "top_matched_skills": [{"skill": s, "count": c} for s, c in matched_counter.most_common(top_n)],
    }


def _score_band(score: Optional[float]) -> str:
    if score is None:
        return "unscored"
    if score >= 70.0:
        return "70_to_100"
    if score >= 50.0:
        return "50_to_69"
    return "below_50"


def calibrate_scores(db: Session, candidate_id: Optional[int] = None) -> Dict[str, Any]:
    """
    Advisory calibration comparing JobScore bands and job sources against post-submission outcomes.
    """
    query = db.query(Application)
    if candidate_id is not None:
        query = query.filter(Application.candidate_id == candidate_id)

    apps = [a for a in query.all() if a.status in POST_SUBMISSION_STATUSES]
    bands: Dict[str, Dict[str, Any]] = {
        "70_to_100": {"total": 0, "interviews_or_offers": 0, "rejected": 0, "advance_rate": 0.0},
        "50_to_69": {"total": 0, "interviews_or_offers": 0, "rejected": 0, "advance_rate": 0.0},
        "below_50": {"total": 0, "interviews_or_offers": 0, "rejected": 0, "advance_rate": 0.0},
        "unscored": {"total": 0, "interviews_or_offers": 0, "rejected": 0, "advance_rate": 0.0},
    }
    by_source: Dict[str, Dict[str, Any]] = {}

    for app in apps:
        score_rec = db.query(JobScore).filter(
            JobScore.job_id == app.job_id,
            JobScore.candidate_id == app.candidate_id,
        ).first()
        band_key = _score_band(score_rec.overall_score if score_rec else None)
        bands[band_key]["total"] += 1

        src_code = app.job.source.code if (app.job and app.job.source) else "unknown"
        if src_code not in by_source:
            by_source[src_code] = {"total": 0, "interviews_or_offers": 0, "rejected": 0, "advance_rate": 0.0}
        by_source[src_code]["total"] += 1

        if app.status in ("INTERVIEW", "OFFER"):
            bands[band_key]["interviews_or_offers"] += 1
            by_source[src_code]["interviews_or_offers"] += 1
        elif app.status == "REJECTED":
            bands[band_key]["rejected"] += 1
            by_source[src_code]["rejected"] += 1

    for bucket in list(bands.values()) + list(by_source.values()):
        if bucket["total"] > 0:
            bucket["advance_rate"] = round(bucket["interviews_or_offers"] / bucket["total"], 3)

    return {
        "total_applications": len(apps),
        "bands": bands,
        "by_source": by_source,
    }
