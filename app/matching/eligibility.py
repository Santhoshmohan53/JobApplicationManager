"""
Hard eligibility evaluation engine.
Distinguishes absolute disqualifiers (e.g., work authorization, missing mandatory criteria)
from soft scoring penalties.
"""
from typing import Dict, Any, List, Tuple
from app.core.logging_config import logger

class EligibilityChecker:
    @staticmethod
    def assess_eligibility(candidate_profile: Dict[str, Any], job_requirements: Dict[str, Any]) -> Tuple[bool, List[str]]:
        """
        Evaluate non-negotiable eligibility criteria.
        Returns: (is_eligible: bool, disqualifying_reasons: List[str])
        """
        reasons = []

        # 1. Work Authorization Check
        cand_auth = (candidate_profile.get("work_authorization") or "").lower()
        req_auth = (job_requirements.get("work_authorization_required") or "").lower()
        if req_auth and "citizen" in req_auth and cand_auth and "citizen" not in cand_auth:
            reasons.append(f"Work authorization mismatch: Role requires '{req_auth}', candidate holds '{cand_auth}'.")

        # 2. Strict minimum experience cutoff
        req_exp = job_requirements.get("required_experience_years", 0.0)
        cand_exp = candidate_profile.get("total_experience_years", 0.0)
        if req_exp > 0 and cand_exp > 0:
            # If candidate experience is less than half the hard required experience, flag hard failure
            if cand_exp < (req_exp * 0.5):
                reasons.append(f"Severe experience deficit: Role mandates {req_exp} years; candidate has {cand_exp} years.")

        # 3. Mandatory License / Certification if explicitly flagged as blocking
        mandatory_certs = job_requirements.get("mandatory_certifications", [])
        cand_certs = [c.lower() for c in candidate_profile.get("certifications", [])]
        for mc in mandatory_certs:
            if not any(mc.lower() in cc for cc in cand_certs):
                reasons.append(f"Missing mandatory certification: '{mc}'.")

        # 4. Mandatory Relocation / In-Office restriction
        job_loc_type = (job_requirements.get("employment_location_type") or "").lower()  # on-site, remote, hybrid
        cand_pref = (candidate_profile.get("work_preference") or "").lower()
        if job_loc_type == "on-site" and cand_pref == "remote_only":
            reasons.append("Location requirement conflict: Job is strictly on-site, candidate preference is remote-only.")

        is_eligible = len(reasons) == 0
        return is_eligible, reasons
