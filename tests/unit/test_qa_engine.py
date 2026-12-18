import pytest

from app.browser.qa_engine import ScreeningQAEngine


def test_qa_engine_resolves_candidate_and_screening_patterns():
    candidate = {
        "name": "SANTHOSH M. PILLAI",
        "email": "santhoshmohan53@gmail.com",
        "phone": "+971 54 79 56 423",
        "location": "Dubai, UAE",
        "notice_period": "30 days",
        "salary_expectations": "18000 AED",
        "experience_years": 11,
        "requires_sponsorship": False,
        "work_authorization": "Authorized to work in UAE",
        "willing_to_relocate": True,
        "education": ["MBA", "BCA"],
        "languages": ["English"],
    }
    drafted = [
        {"question": "Why are you interested in this procurement role?", "answer": "11+ years in UAE procurement."}
    ]
    qa = ScreeningQAEngine(candidate=candidate, drafted_answers=drafted)

    assert qa.resolve_answer("First Name") == "SANTHOSH"
    assert qa.resolve_answer("Email address") == "santhoshmohan53@gmail.com"
    assert qa.resolve_answer("Mobile Phone Number") == "+971 54 79 56 423"
    assert qa.resolve_answer("What is your notice period?", input_type="number") == "30"
    assert qa.resolve_answer("Expected salary per month?", input_type="number") == "18000"
    assert qa.resolve_answer("How many years of experience do you have?", input_type="number") == "11"
    assert qa.resolve_answer("Do you require visa sponsorship?") == "No"
    assert qa.resolve_answer("Are you legally authorized to work in UAE?") == "Yes"
    assert qa.resolve_answer("Are you willing to relocate?") == "Yes"
    assert qa.resolve_answer("Do you have a bachelor degree?") == "Yes"
    assert qa.resolve_answer("English proficiency level?") == "Fluent"
    assert qa.resolve_answer("Why are you interested in this procurement role?") == "11+ years in UAE procurement."


def test_qa_engine_never_guesses_missing_or_unverified_fields():
    qa = ScreeningQAEngine(candidate={
        "name": "SANTHOSH M. PILLAI",
        "work_authorization": "UNVERIFIED",
    })

    assert qa.resolve_answer("Current city?") is None
    assert qa.resolve_answer("What is your notice period?", input_type="number") is None
    assert qa.resolve_answer("Expected salary?", input_type="number") is None
    assert qa.resolve_answer("Last drawn salary?", input_type="number") is None
    assert qa.resolve_answer("How many years of experience?", input_type="number") is None
    assert qa.resolve_answer("Do you require visa sponsorship?") is None
    assert qa.resolve_answer("Are you legally authorized to work in UAE?") is None
    assert qa.resolve_answer("Are you willing to relocate?") is None
    assert qa.resolve_answer("Do you have a bachelor degree?") is None
    assert qa.resolve_answer("English proficiency?") is None


def test_qa_engine_handles_expired_grace_visa_immediate_and_last_drawn_salary():
    qa = ScreeningQAEngine(candidate={
        "name": "SANTHOSH M. PILLAI",
        "notice_period": "Immediate",
        "salary_expectations": "15000 AED",
        "last_drawn_salary": "13000 AED",
        "experience_years": 11,
        "requires_sponsorship": True,
        "work_authorization": "UAE work visa expired (currently in grace period) - requires employer sponsorship",
    })

    assert qa.resolve_answer("Notice period in days?", input_type="number") == "0"
    assert qa.resolve_answer("Notice period?") == "Immediate"
    assert qa.resolve_answer("Last drawn salary?", input_type="number") == "13000"
    assert qa.resolve_answer("Current salary?") == "13000 AED"
    assert qa.resolve_answer("Expected salary?", input_type="number") == "15000"
    assert qa.resolve_answer("Do you require visa sponsorship?") == "Yes"
    assert qa.resolve_answer("Are you legally authorized to work in UAE?") == "No"
