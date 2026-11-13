"""
Unit tests for transparent 100-point job scoring and criteria breakdown.
"""
from app.matching.scoring import JobScorer

def test_job_scorer_perfect_match():
    scorer = JobScorer()
    candidate = {
        "preferred_titles": ["Senior Python Developer"],
        "skills": ["Python", "FastAPI", "SQLAlchemy", "Docker", "PostgreSQL"],
        "total_experience_years": 5.0,
        "preferred_industries": ["Fintech"],
        "preferred_locations": ["Dubai"],
        "work_preference": "hybrid"
    }

    job = {
        "title": "Senior Python Developer",
        "company": "Apex Financial",
        "location": "Dubai",
        "employment_type": "Full-time",
        "industry": "Fintech"
    }

    reqs = {
        "extracted_skills": ["Python", "FastAPI", "SQLAlchemy"],
        "required_experience_years": 4.0,
        "industry": "Fintech"
    }

    score_data = scorer.score_match(candidate, job, reqs)
    assert score_data["overall_score"] >= 90.0
    assert score_data["title_score"] == 20.0
    assert score_data["skills_score"] == 25.0
    assert len(score_data["matching_skills"]) == 3
    assert len(score_data["missing_skills"]) == 0
    assert "explanation" in score_data["score_explanation"].lower() or "title match" in score_data["score_explanation"].lower()

def test_job_scorer_penalties_and_missing_skills():
    scorer = JobScorer()
    candidate = {
        "preferred_titles": ["Data Analyst"],
        "skills": ["Python", "Pandas"],
        "total_experience_years": 1.0,
        "preferred_locations": ["London"]
    }

    job = {
        "title": "Cloud Infrastructure Architect",
        "company": "Tech Horizons",
        "location": "Singapore"
    }

    reqs = {
        "extracted_skills": ["Kubernetes", "Terraform", "AWS", "Golang"],
        "required_experience_years": 6.0
    }

    score_data = scorer.score_match(candidate, job, reqs)
    assert score_data["overall_score"] < 50.0
    assert score_data["skills_score"] == 0.0
    assert len(score_data["missing_skills"]) == 4
    assert "experience" in score_data["mismatches"]
