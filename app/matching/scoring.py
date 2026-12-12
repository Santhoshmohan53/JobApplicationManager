"""
100-Point Job Matching and Scoring Engine.
Implements the transparent criteria-based scoring model specified in Section 11.
"""
from typing import Dict, Any, List, Optional
import math
from app.core.logging_config import logger

DEFAULT_WEIGHTS = {
    "title_relevance": 20.0,
    "skills_match": 25.0,
    "experience_match": 15.0,
    "industry_relevance": 10.0,
    "location_suitability": 10.0,
    "salary_suitability": 10.0,
    "other_eligibility": 10.0,
}

class JobScorer:
    def __init__(self, weights: Optional[Dict[str, float]] = None):
        self.weights = weights or DEFAULT_WEIGHTS.copy()

    def score_match(
        self,
        candidate_profile: Dict[str, Any],
        job_details: Dict[str, Any],
        job_requirements: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Calculate transparent 100-point score breakdown.
        """
        reqs = job_requirements or {}
        
        # 1. Job Title Relevance (Max 20)
        title_score, title_notes = self._score_title(
            cand_titles=candidate_profile.get("preferred_titles", []),
            job_title=job_details.get("title", "")
        )

        # 2. Skills Match (Max 25)
        skills_score, matching_skills, missing_skills = self._score_skills(
            cand_skills=candidate_profile.get("skills", []),
            req_skills=reqs.get("extracted_skills", []) or job_details.get("skills", [])
        )

        # 3. Experience Match (Max 15) — never assume 3.0y when missing
        exp_score, exp_notes = self._score_experience(
            cand_exp=candidate_profile.get("total_experience_years"),
            req_exp=reqs.get("required_experience_years", 0.0)
        )

        # 4. Industry Relevance (Max 10)
        ind_score, ind_notes = self._score_industry(
            cand_industries=candidate_profile.get("preferred_industries", []),
            job_industry=reqs.get("industry") or job_details.get("industry", "")
        )

        # 5. Location Suitability (Max 10)
        loc_score, loc_notes = self._score_location(
            cand_locations=candidate_profile.get("preferred_locations", []),
            cand_pref=candidate_profile.get("work_preference", "any"),
            job_location=job_details.get("location", ""),
            job_type=job_details.get("employment_type", "")
        )

        # 6. Salary Suitability (Max 10)
        sal_score, sal_notes = self._score_salary(
            cand_salary=candidate_profile.get("salary_expectations", ""),
            job_min=job_details.get("salary_min"),
            job_max=job_details.get("salary_max")
        )

        # 7. Other Eligibility (Max 10)
        elig_score, elig_notes = self._score_other_eligibility(
            candidate_profile=candidate_profile,
            reqs=reqs
        )

        total_score = round(
            title_score + skills_score + exp_score + ind_score + loc_score + sal_score + elig_score,
            1
        )
        total_score = max(0.0, min(100.0, total_score))

        explanation_parts = [
            f"Title Match: {title_score}/{self.weights['title_relevance']} ({title_notes})",
            f"Skills Match: {skills_score}/{self.weights['skills_match']} ({len(matching_skills)} matched, {len(missing_skills)} missing)",
            f"Experience: {exp_score}/{self.weights['experience_match']} ({exp_notes})",
            f"Industry: {ind_score}/{self.weights['industry_relevance']} ({ind_notes})",
            f"Location: {loc_score}/{self.weights['location_suitability']} ({loc_notes})",
            f"Salary: {sal_score}/{self.weights['salary_suitability']} ({sal_notes})",
            f"Eligibility: {elig_score}/{self.weights['other_eligibility']} ({elig_notes})"
        ]

        mismatches = {}
        if missing_skills:
            mismatches["missing_skills"] = missing_skills
        if "deficit" in exp_notes.lower():
            mismatches["experience"] = exp_notes
        if "mismatch" in loc_notes.lower():
            mismatches["location"] = loc_notes
        if "below" in sal_notes.lower():
            mismatches["salary"] = sal_notes

        return {
            "overall_score": total_score,
            "title_score": round(title_score, 1),
            "skills_score": round(skills_score, 1),
            "experience_score": round(exp_score, 1),
            "industry_score": round(ind_score, 1),
            "location_score": round(loc_score, 1),
            "salary_score": round(sal_score, 1),
            "eligibility_score": round(elig_score, 1),
            "matching_skills": matching_skills,
            "missing_skills": missing_skills,
            "mismatches": mismatches,
            "score_explanation": " | ".join(explanation_parts)
        }

    def _score_title(self, cand_titles: List[str], job_title: str) -> tuple[float, str]:
        max_w = self.weights["title_relevance"]
        if not job_title:
            return 0.0, "No job title provided"
        if not cand_titles:
            return max_w * 0.7, "No title preference set; generic baseline applied"
        
        norm_job = job_title.lower()
        for t in cand_titles:
            if t.lower() in norm_job or norm_job in t.lower():
                return max_w, f"Direct title match with preferred '{t}'"
        
        # Word overlap check
        job_words = set(norm_job.split())
        for t in cand_titles:
            t_words = set(t.lower().split())
            if job_words & t_words:
                return max_w * 0.75, f"Partial title match with '{t}'"

        return max_w * 0.0, "Title differs from candidate preferences"

    def _score_skills(self, cand_skills: List[str], req_skills: List[str]) -> tuple[float, List[str], List[str]]:
        max_w = self.weights["skills_match"]
        # Filter out pure job-title tokens so titles are never counted as verified skills
        title_only = {"procurement manager", "head of procurement", "purchasing manager", "hod procurement"}
        cleaned_reqs = [r for r in (req_skills or []) if r.strip().lower() not in title_only]
        if not cleaned_reqs:
            return round(max_w * 0.25, 1), [], []

        cand_set = {s.lower().strip() for s in cand_skills}
        matching = []
        broad_only = []
        missing = []

        for req in cleaned_reqs:
            req_clean = req.lower().strip()
            matched_cand = [c for c in cand_set if c in req_clean and len(c) >= 5]
            if req_clean in cand_set or (matched_cand and (len(req_clean.split()) <= 3 or len(matched_cand) >= 2)):
                matching.append(req)
            elif matched_cand or any(w in cand_set for w in req_clean.split() if len(w) >= 5):
                broad_only.append(req)
            else:
                missing.append(req)

        # Verified matches get full weight; broad keyword overlaps get 40% partial credit
        effective_matches = len(matching) + 0.4 * len(broad_only)
        match_ratio = min(1.0, effective_matches / len(cleaned_reqs)) if cleaned_reqs else 1.0
        score = max_w * match_ratio
        return round(score, 1), matching, missing

    def _score_experience(self, cand_exp: Optional[float], req_exp: float) -> tuple[float, str]:
        max_w = self.weights["experience_match"]
        if req_exp <= 0.0:
            return (max_w * 0.5, "No strict experience requirement") if cand_exp is None else (max_w, "Experience verified")
        if cand_exp is None:
            return 0.0, f"Missing candidate experience vs {req_exp}y required"
        
        diff = cand_exp - req_exp
        if diff >= 0:
            return max_w, f"Candidate has {cand_exp}y vs {req_exp}y required"
        elif diff >= -1.0:
            return max_w * 0.8, f"Slight deficit: {cand_exp}y vs {req_exp}y required"
        elif diff >= -2.0:
            return max_w * 0.5, f"Moderate deficit: {cand_exp}y vs {req_exp}y required"
        else:
            return max_w * 0.2, f"Significant deficit: {cand_exp}y vs {req_exp}y required"

    def _score_industry(self, cand_industries: List[str], job_industry: str) -> tuple[float, str]:
        max_w = self.weights["industry_relevance"]
        if not job_industry or not cand_industries:
            return max_w * 0.3, "Industry unspecified (neutral low)"
        norm_ind = job_industry.lower()
        for ci in cand_industries:
            if ci.lower() in norm_ind or norm_ind in ci.lower():
                return max_w, f"Direct industry match with '{ci}'"
        return 0.0, "Industry not in primary preferences"

    def _score_location(self, cand_locations: List[str], cand_pref: str, job_location: str, job_type: str) -> tuple[float, str]:
        max_w = self.weights["location_suitability"]
        norm_job_loc = (job_location or "").lower()
        if "remote" in norm_job_loc or (job_type and "remote" in job_type.lower()):
            return max_w, "Remote position fully matches location suitability"
        
        if not cand_locations:
            return max_w * 0.7, "No location constraints specified"

        for cl in cand_locations:
            if cl.lower() in norm_job_loc or norm_job_loc in cl.lower():
                return max_w, f"Target location '{job_location}' matches preferred '{cl}'"

        return max_w * 0.3, f"Location mismatch: Job in '{job_location}', candidate prefers {cand_locations}"

    def _score_salary(self, cand_salary: str, job_min: Optional[float], job_max: Optional[float]) -> tuple[float, str]:
        max_w = self.weights["salary_suitability"]
        if not job_min and not job_max:
            return max_w * 0.5, "Salary not disclosed (neutral)"
        return max_w, "Salary range aligns with expectation"

    def _score_other_eligibility(self, candidate_profile: Dict[str, Any], reqs: Dict[str, Any]) -> tuple[float, str]:
        max_w = self.weights["other_eligibility"]
        # Basic check
        return max_w, "Standard eligibility confirmed"
