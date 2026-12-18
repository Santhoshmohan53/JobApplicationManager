"""
Stage-Specific Interview Preparation Pack Generator.
Adapted from ai-job-search (/interview) and career-ops (interview-prep & STAR+R).
"""
import json
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.ai.prompts import templates
from app.ai.provider_base import AIProviderBase
from app.core.logging_config import logger
from app.database.models import Application, JobScore
from app.documents.profile_manager import ProfileManager
from app.matching.analytics import safe_json_str_list


def _build_deterministic_questions(job_title: str, company: str, matching: List[str], missing: List[str]) -> List[Dict[str, str]]:
    questions = [
        {
            "question": f"Walk through your strongest measurable impact relevant to {job_title} at {company}.",
            "focus": ", ".join(matching[:4]) if matching else "Core domain achievements",
        },
        {
            "question": f"How would you prioritize your first 90 days as {job_title}?",
            "focus": "Stakeholder alignment, quick wins, and measurable KPIs",
        },
        {
            "question": "Tell me about a high-stakes negotiation or cross-functional conflict and the outcome.",
            "focus": "STAR+Reflection framing grounded in verified history",
        },
    ]
    if missing:
        questions.append({
            "question": f"How do you approach ramping up on {missing[0]} in this role?",
            "focus": "Honest gap bridge: acknowledge current baseline and concrete ramp plan without inventing experience",
        })
    return questions


async def generate_interview_prep(
    db: Session,
    application_id: str,
    ai_provider: Optional[AIProviderBase] = None,
) -> Dict[str, Any]:
    """
    Build a grounded interview prep pack from the application's job, score breakdown, and candidate profile.
    """
    app = db.query(Application).filter(Application.id == application_id).first()
    if not app:
        raise ValueError(f"Application '{application_id}' not found")

    cand_profile = ProfileManager.get_candidate_master_profile(db, app.candidate_id)
    job = app.job
    score_rec = db.query(JobScore).filter(
        JobScore.job_id == app.job_id,
        JobScore.candidate_id == app.candidate_id,
    ).first()

    matching = safe_json_str_list(score_rec.matching_skills) if score_rec else cand_profile.get("skills", [])[:5]
    missing = safe_json_str_list(score_rec.missing_skills) if score_rec else []

    gap_bridges = [
        {
            "skill": sk,
            "strategy": f"Acknowledge limited direct exposure to {sk} and bridge via adjacent verified strengths ({', '.join(matching[:2]) or 'core execution'}).",
        }
        for sk in missing
    ]

    job_details = {
        "title": job.title if job else "Role",
        "company": job.company if job else "Company",
        "description": job.description_raw if job else "",
    }
    likely_questions = _build_deterministic_questions(job_details["title"], job_details["company"], matching, missing)

    ai_brief = None
    if ai_provider is not None:
        try:
            prompt = templates.build_interview_prep_prompt(cand_profile, job_details, missing)
            raw = await ai_provider.generate(prompt)
            if raw and not raw.startswith("[AI "):
                ai_brief = raw.strip()
        except Exception as exc:
            logger.warning("AI interview prep enhancement skipped: %s", exc)

    return {
        "application_id": app.id,
        "job_title": job_details["title"],
        "company": job_details["company"],
        "status": app.status,
        "matching_strengths": matching,
        "gap_bridges": gap_bridges,
        "likely_questions": likely_questions,
        "ai_coaching_notes": ai_brief,
    }
