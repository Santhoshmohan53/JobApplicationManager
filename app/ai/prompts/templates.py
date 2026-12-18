"""
Centralized AI prompt templates and echo-trap vocabulary rules.
Adapted from ai-job-search (10-echo-traps.md, drafter-reviewer) and career-ops (evidence rules).
"""
import json
from typing import Any, Dict, List

# Recruiter voice fluff / buzzwords to avoid parroting back in generated documents
ECHO_TRAP_VOICE_WORDS = frozenset({
    "rockstar",
    "ninja",
    "guru",
    "wizard",
    "10x",
    "synergy",
    "disruptive",
    "self-starter",
    "passionate",
    "hit the ground running",
    "wear many hats",
    "fast-paced environment",
    "think outside the box",
    "move the needle",
    "best-in-class",
})


def build_evaluate_match_prompts(candidate_profile: Dict[str, Any], job_details: Dict[str, Any]) -> tuple[str, str]:
    """Return (system_prompt, user_prompt) for factual candidate-to-job match evaluation."""
    system_prompt = (
        "You are an objective hiring analyst. Never assume, infer, or invent qualifications, "
        "metrics, degrees, or employers not explicitly present in the candidate profile."
    )
    user_prompt = (
        "Evaluate candidate profile for this job.\n\n"
        f"Candidate: {json.dumps(candidate_profile, default=str)}\n\n"
        f"Job Details: {json.dumps(job_details, default=str)}\n\n"
        "Assess matching skills, missing skills, and provide an objective evaluation."
    )
    return system_prompt, user_prompt


def build_extract_requirements_prompts(job_description: str) -> tuple[str, str]:
    """Return (system_prompt, user_prompt) for extracting factual requirements from a JD."""
    system_prompt = "Extract only factual requirements stated in the text. Do not hallucinate."
    user_prompt = (
        "Extract technical skills, required experience, education, and eligibility constraints "
        f"from this job description:\n\n{job_description}"
    )
    return system_prompt, user_prompt


def build_application_answer_prompt(question: str, candidate_profile: Dict[str, Any], job_details: Dict[str, Any]) -> str:
    """Build factual prompt for answering a single application questionnaire prompt."""
    return (
        "Draft a concise, factual answer to this application question based STRICTLY on the candidate profile:\n"
        f"Question: {question}\n\n"
        f"Target Role: {job_details.get('title', 'Role')} at {job_details.get('company', 'Company')}\n"
        f"Candidate Profile: {json.dumps(candidate_profile, default=str)}\n\n"
        "RULE: Never invent past companies, degrees, dates, skills, or achievements. "
        "If unknown, state clearly that it is not specified."
    )


def build_cover_letter_drafter_prompt(candidate_profile: Dict[str, Any], job_details: Dict[str, Any]) -> str:
    """Build drafter prompt enforcing factual grounding and echo-trap avoidance."""
    traps = ", ".join(sorted(ECHO_TRAP_VOICE_WORDS))
    return (
        "Draft a concise, forward-looking 3-paragraph cover letter body (plain paragraphs, no markdown headings).\n"
        "RULES:\n"
        "1. NEVER fabricate skills, employers, titles, dates, or numerical metrics not in Candidate Profile.\n"
        "2. Reuse concrete domain/technical keywords from the job description ONLY where supported by Candidate Profile.\n"
        f"3. Do NOT echo recruiter voice clichés ({traps}).\n"
        "4. Focus on what the candidate can deliver for the employer.\n\n"
        f"Target Role: {job_details.get('title', 'Position')} at {job_details.get('company', 'Company')}\n"
        f"Job Description:\n{str(job_details.get('description', ''))[:2500]}\n\n"
        f"Candidate Profile:\n{json.dumps(candidate_profile, default=str)}"
    )


def build_cover_letter_reviewer_prompt(
    draft_text: str, candidate_profile: Dict[str, Any], job_details: Dict[str, Any]
) -> str:
    """Build reviewer critique prompt verifying factual accuracy and keyword alignment."""
    return (
        "You are a strict application reviewer. Inspect the cover letter draft against the Candidate Profile and Job.\n"
        "Check for:\n"
        "1. Any claim, number, company, or skill NOT supported by Candidate Profile (flag and remove).\n"
        "2. Generic fluff or echoed buzzwords.\n"
        "3. Missed genuine strengths from Candidate Profile that align with the Job.\n\n"
        f"Draft:\n{draft_text}\n\n"
        f"Candidate Profile:\n{json.dumps(candidate_profile, default=str)}\n\n"
        f"Job Title/Company: {job_details.get('title', '')} at {job_details.get('company', '')}\n\n"
        "Return ONLY the revised, improved 3-paragraph cover letter body."
    )


def build_interview_prep_prompt(
    candidate_profile: Dict[str, Any], job_details: Dict[str, Any], missing_skills: List[str]
) -> str:
    """Build prompt for generating stage-specific interview preparation talking points."""
    return (
        "Generate concise interview preparation notes for this candidate and role.\n"
        "RULES: Base all strengths and STAR examples strictly on Candidate Profile. "
        "For missing skills, provide honest bridge-answer framing without inventing experience.\n\n"
        f"Role: {job_details.get('title', '')} at {job_details.get('company', '')}\n"
        f"Job Description:\n{str(job_details.get('description', ''))[:2000]}\n\n"
        f"Candidate Profile:\n{json.dumps(candidate_profile, default=str)}\n\n"
        f"Identified Skill Gaps: {json.dumps(missing_skills)}"
    )
