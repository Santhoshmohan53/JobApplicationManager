"""
Unit tests for hard eligibility evaluation and disqualification separation.
"""
from app.matching.eligibility import EligibilityChecker

def test_eligibility_work_authorization_mismatch():
    candidate = {
        "work_authorization": "Student Visa",
        "total_experience_years": 4.0
    }
    reqs = {
        "work_authorization_required": "Must be citizen or permanent resident",
        "required_experience_years": 3.0
    }
    is_eligible, reasons = EligibilityChecker.assess_eligibility(candidate, reqs)
    assert is_eligible is False
    assert any("work authorization" in r.lower() for r in reasons)

def test_eligibility_pass():
    candidate = {
        "work_authorization": "Citizen",
        "total_experience_years": 6.0,
        "certifications": ["PMP"]
    }
    reqs = {
        "work_authorization_required": "Citizen",
        "required_experience_years": 4.0,
        "mandatory_certifications": ["PMP"]
    }
    is_eligible, reasons = EligibilityChecker.assess_eligibility(candidate, reqs)
    assert is_eligible is True
    assert len(reasons) == 0
