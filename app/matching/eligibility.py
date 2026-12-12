"""
Hard eligibility evaluation engine with 3-state outcomes:
- ELIGIBLE: All mandatory criteria verified and met.
- INELIGIBLE: Explicitly unmet mandatory qualification, severe experience deficit, or unrelated role function.
- NEEDS_CONFIRMATION: No hard disqualifier, but critical candidate info (e.g. work authorization or experience) is missing.
"""
import re
from typing import Dict, Any, List, Tuple, Optional


_GENERIC_TITLE_STOPWORDS = {
    "senior", "junior", "lead", "head", "manager", "director", "specialist",
    "officer", "executive", "coordinator", "analyst", "associate", "engineer",
    "principal", "staff", "vp", "chief", "assistant", "intern", "of", "the", "and",
}


class EligibilityChecker:
    @staticmethod
    def _domain_tokens(text: str) -> set:
        tokens = set(re.findall(r"[a-z]{3,}", (text or "").lower())) - _GENERIC_TITLE_STOPWORDS
        # Normalize closely related procurement/sourcing synonyms
        synonyms = {"purchase": "procurement", "purchasing": "procurement", "sourcing": "procurement", "buying": "procurement"}
        return {synonyms.get(t, t) for t in tokens}

    @staticmethod
    def assess_eligibility_detailed(
        candidate_profile: Dict[str, Any],
        job_requirements: Dict[str, Any],
        job_details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Evaluate non-negotiable eligibility criteria and return:
        {
            "state": "ELIGIBLE" | "INELIGIBLE" | "NEEDS_CONFIRMATION",
            "is_eligible": bool,
            "ineligible_reasons": List[str],
            "confirmation_reasons": List[str],
            "all_reasons": List[str],
        }
        """
        ineligible_reasons: List[str] = []
        confirmation_reasons: List[str] = []
        details = job_details or {}
        reqs = job_requirements or {}

        # 1. Work Authorization & Nationality (Emiratisation) Check across title + description + reqs
        cand_auth = (candidate_profile.get("work_authorization") or "").lower()
        req_auth = (reqs.get("work_authorization_required") or "").lower()
        title_and_desc = f"{details.get('title') or ''} {details.get('description') or details.get('description_raw') or ''}".lower()
        if not req_auth:
            if re.search(r"\b(?:emirati(?:\s+talent)?|emiratisation|uaen(?:\s+only)?|uae\s+nationals?(?:\s+only)?|uae\s+citizens?|nafis)\b", title_and_desc):
                req_auth = "uae national / citizen"
            elif re.search(r"\b(?:valid\s+uae\s+(?:residency|resident\s+visa|visa)|uae\s+residency|uae\s+work\s+authorization)\b", title_and_desc):
                req_auth = "uae residency / work authorization"

        if req_auth:
            is_nationality_req = any(k in req_auth for k in ("citizen", "national", "emirati"))
            if not cand_auth:
                confirmation_reasons.append(
                    f"Unverified work authorization: Role requires '{req_auth}', candidate authorization not specified."
                )
            elif is_nationality_req and not any(k in cand_auth for k in ("citizen", "national", "emirati")):
                ineligible_reasons.append(
                    f"Work authorization mismatch: Role requires '{req_auth}', candidate holds '{cand_auth}'."
                )

        # 2. Strict minimum experience cutoff
        req_exp = float(reqs.get("required_experience_years") or 0.0)
        cand_exp = candidate_profile.get("total_experience_years")
        if req_exp > 0:
            if cand_exp is None:
                confirmation_reasons.append(
                    f"Unverified experience: Role mandates {req_exp} years; candidate experience is missing."
                )
            elif float(cand_exp) < (req_exp * 0.5) or (req_exp >= 10.0 and float(cand_exp) < (req_exp - 2.0)):
                ineligible_reasons.append(
                    f"Experience deficit: Role mandates {req_exp} years; candidate has {cand_exp} years."
                )

        # 2b. Domain-specific / specialized experience check
        spec_exp = float(reqs.get("specialized_experience_years") or 0.0)
        spec_domain = (reqs.get("specialized_experience_domain") or "").strip()
        if spec_exp > 0 and spec_domain:
            confirmation_reasons.append(
                f"Unverified domain-specific experience: Role requires {spec_exp} years in '{spec_domain}'; domain duration is not verified on CV."
            )

        # 3. Mandatory License / Certification / Education
        mandatory_certs = reqs.get("mandatory_certifications") or []
        cand_certs = [c.lower() for c in (candidate_profile.get("certifications") or [])]
        completed_certs = [
            c for c in cand_certs
            if not any(marker in c for marker in ("pursuing", "in progress", "in-progress", "student member", "ethical procurement"))
        ]
        cand_edu = " ".join(str(e).lower() for e in (candidate_profile.get("education") or []))
        cand_summary = (candidate_profile.get("summary") or "").lower()
        cand_evidence = " ".join(completed_certs) + " " + cand_edu + " " + cand_summary
        for mc in mandatory_certs:
            mc_low = str(mc).strip().lower()
            if mc_low and mc_low not in cand_evidence:
                # If candidate has no completed cert matching mc_low, mark INELIGIBLE
                ineligible_reasons.append(f"Missing mandatory qualification/certification: '{mc}'.")

        req_edu = (reqs.get("required_education") or "").strip().lower()
        if req_edu:
            if any(k in req_edu for k in ("phd", "doctorate", "master", "mba", "cpa", "cfa", "cips")):
                if not any(k in cand_evidence for k in req_edu.split() if len(k) >= 3):
                    ineligible_reasons.append(f"Missing required education/credential: '{reqs.get('required_education')}'.")
            # Check specialized degree discipline (e.g. Architecture, Engineering, Quantity Surveying, Law)
            specialized_disciplines = (
                "architecture", "civil engineering", "quantity surveying", "law",
                "mechanical engineering", "electrical engineering", "chemical engineering",
                "industrial engineering", "structural engineering", "aerospace engineering",
            )
            req_disciplines = [d for d in specialized_disciplines if d in req_edu]
            if not req_disciplines and "engineering" in req_edu and not any(
                alt in req_edu for alt in ("business", "supply chain", "operations", "management", "commerce", "any")
            ):
                req_disciplines = ["engineering"]
            if req_disciplines and not any(d in cand_evidence for d in req_disciplines):
                ineligible_reasons.append(
                    f"Degree discipline mismatch: Role requires '{reqs.get('required_education')}', candidate education is {candidate_profile.get('education')}."
                )

        # 4. Mandatory Relocation / In-Office restriction
        job_loc_type = (reqs.get("employment_location_type") or "").lower()
        cand_pref = (candidate_profile.get("work_preference") or "").lower()
        if job_loc_type == "on-site" and cand_pref == "remote_only":
            ineligible_reasons.append("Location requirement conflict: Job is strictly on-site, candidate preference is remote-only.")

        # 5. Functional / Job-Title & Industry Relevance Guardrail
        job_title = (details.get("title") or "").strip()
        pref_titles = candidate_profile.get("preferred_titles") or []
        pref_industries = candidate_profile.get("preferred_industries") or []
        if job_title and pref_titles:
            title_norm = job_title.lower()
            pref_joined = " ".join(pt.lower() for pt in pref_titles)
            distinct_role_markers = (
                "software engineer", "site reliability", "devops", "developer",
                "programmer", "frontend", "backend", "full stack", "fullstack",
                "data scientist", "machine learning engineer", "nurse", "physician",
                "accountant", "auditor", "recruiter", "talent acquisition",
            )
            conflicting_markers = [
                m for m in distinct_role_markers
                if m in title_norm and m not in pref_joined
            ]
            if conflicting_markers:
                ineligible_reasons.append(
                    f"Role function conflict ({', '.join(conflicting_markers)}): '{job_title}' does not align with target roles {pref_titles}."
                )
            else:
                direct_match = any(pt.lower() in title_norm or title_norm in pt.lower() for pt in pref_titles)
                if not direct_match:
                    cand_domain = set()
                    for pt in pref_titles:
                        cand_domain |= EligibilityChecker._domain_tokens(pt)
                    for pi in pref_industries:
                        cand_domain |= EligibilityChecker._domain_tokens(pi)
                    job_domain = EligibilityChecker._domain_tokens(job_title)
                    # Also check responsibility/skill overlap for adjacent commercial/contracts roles
                    req_skill_text = " ".join(str(s) for s in (reqs.get("extracted_skills") or []))
                    desc_text = (details.get("description") or details.get("description_raw") or "")[:1500]
                    cand_skill_tokens = {
                        str(s).lower() for s in (candidate_profile.get("skills") or []) if len(str(s)) >= 4
                    }
                    adjacent_overlap = any(
                        cs in (req_skill_text + " " + desc_text).lower()
                        for cs in cand_skill_tokens
                        if cs in {"contract management", "negotiation", "procurement", "strategic sourcing", "supplier development", "risk management"}
                    )
                    if cand_domain and job_domain and not (cand_domain & job_domain) and not adjacent_overlap:
                        ineligible_reasons.append(
                            f"Role function mismatch: '{job_title}' does not align with candidate's target roles {pref_titles}."
                        )

        if ineligible_reasons:
            state = "INELIGIBLE"
        elif confirmation_reasons:
            state = "NEEDS_CONFIRMATION"
        else:
            state = "ELIGIBLE"

        all_reasons = ineligible_reasons + confirmation_reasons
        return {
            "state": state,
            "is_eligible": state == "ELIGIBLE",
            "ineligible_reasons": ineligible_reasons,
            "confirmation_reasons": confirmation_reasons,
            "all_reasons": all_reasons,
        }

    @staticmethod
    def assess_eligibility(
        candidate_profile: Dict[str, Any],
        job_requirements: Dict[str, Any],
        job_details: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, List[str]]:
        """Backward-compatible tuple wrapper returning (is_eligible, reasons)."""
        res = EligibilityChecker.assess_eligibility_detailed(candidate_profile, job_requirements, job_details)
        return res["is_eligible"], res["all_reasons"]
