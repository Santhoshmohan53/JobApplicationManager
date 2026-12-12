"""
Stage D.6.1 Emiratisation, Title-Level Nationality, and Residency Distinction Tests.
Tests:
- UAE National (title and description)
- Emirati Talent (title-only, e.g. 'Category Lead, IT | Emirati Talent')
- UAE nationals only
- UAE citizens
- UAE residency requirements (must NOT be confused with UAE nationality)
"""
from app.matching.eligibility import EligibilityChecker


def _cand(auth=None):
    return {
        "work_authorization": auth,
        "total_experience_years": 11.0,
        "preferred_titles": ["Procurement Manager", "Category Lead"],
        "preferred_industries": ["Procurement", "Supply Chain"],
        "skills": ["Procurement", "Strategic Sourcing", "Contract Management"],
        "education": ["MBA", "Bachelor of Computer Applications"],
        "certifications": [],
        "summary": "Procurement Manager with 11+ years of experience.",
    }


def test_emirati_talent_in_title_only_triggers_needs_confirmation_when_auth_missing():
    res = EligibilityChecker.assess_eligibility_detailed(
        _cand(None),
        {"required_experience_years": 0.0},
        {"title": "Category Lead, IT | Emirati Talent", "description": "Own IT procurement categories."},
    )
    assert res["state"] == "NEEDS_CONFIRMATION"
    assert any("emirati" in r.lower() or "national" in r.lower() for r in res["confirmation_reasons"])


def test_emirati_talent_rejects_non_citizen_resident_visa():
    res = EligibilityChecker.assess_eligibility_detailed(
        _cand("UAE Resident Visa"),
        {"required_experience_years": 0.0},
        {"title": "Category Lead, IT | Emirati Talent", "description": "Own IT procurement categories."},
    )
    assert res["state"] == "INELIGIBLE"
    assert any("mismatch" in r.lower() for r in res["ineligible_reasons"])


def test_uae_national_and_uae_nationals_only():
    for phrase in ("UAE National", "UAE nationals only", "UAE citizens"):
        res_missing = EligibilityChecker.assess_eligibility_detailed(
            _cand(None),
            {},
            {"title": "Procurement Manager", "description": f"Open to {phrase}."},
        )
        assert res_missing["state"] == "NEEDS_CONFIRMATION"

        res_resident = EligibilityChecker.assess_eligibility_detailed(
            _cand("UAE Residency Visa"),
            {},
            {"title": "Procurement Manager", "description": f"Open to {phrase}."},
        )
        assert res_resident["state"] == "INELIGIBLE"

        res_citizen = EligibilityChecker.assess_eligibility_detailed(
            _cand("UAE National / Citizen"),
            {},
            {"title": "Procurement Manager", "description": f"Open to {phrase}."},
        )
        assert res_citizen["state"] == "ELIGIBLE"


def test_uae_residency_does_not_require_nationality():
    res = EligibilityChecker.assess_eligibility_detailed(
        _cand("UAE Resident Visa"),
        {},
        {"title": "Procurement Manager", "description": "Candidate must hold valid UAE residency visa."},
    )
    assert res["state"] == "ELIGIBLE"

    res_missing = EligibilityChecker.assess_eligibility_detailed(
        _cand(None),
        {},
        {"title": "Procurement Manager", "description": "Candidate must hold valid UAE residency visa."},
    )
    assert res_missing["state"] == "NEEDS_CONFIRMATION"
