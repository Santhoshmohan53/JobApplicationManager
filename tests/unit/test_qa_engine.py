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
        "experience_years": 8,
    }
    drafted = [
        {"question": "Why are you interested in this procurement role?", "answer": "8+ years in UAE procurement."}
    ]
    qa = ScreeningQAEngine(candidate=candidate, drafted_answers=drafted)

    assert qa.resolve_answer("First Name") == "SANTHOSH"
    assert qa.resolve_answer("Email address") == "santhoshmohan53@gmail.com"
    assert qa.resolve_answer("Mobile Phone Number") == "+971 54 79 56 423"
    assert qa.resolve_answer("What is your notice period?", input_type="number") == "30"
    assert qa.resolve_answer("Expected salary per month?", input_type="number") == "18000"
    assert qa.resolve_answer("How many years of experience do you have?", input_type="number") == "8"
    assert qa.resolve_answer("Do you require visa sponsorship?") == "No"
    assert qa.resolve_answer("Are you legally authorized to work in UAE?") == "Yes"
    assert qa.resolve_answer("Are you willing to relocate?") == "Yes"
    assert qa.resolve_answer("Why are you interested in this procurement role?") == "8+ years in UAE procurement."
