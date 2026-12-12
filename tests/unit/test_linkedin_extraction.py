"""
Regression tests for LinkedIn job-detail extraction (2026 SPA DOM + legacy DOM) and URL canonicalization.
"""
import pytest
from app.browser.connectors.linkedin import LinkedInConnector


def test_canonicalize_linkedin_job_url():
    raw = "https://www.linkedin.com/jobs/view/4495519137/?trackingId=abc&refId=xyz"
    assert LinkedInConnector.canonicalize_job_url(raw) == "https://www.linkedin.com/jobs/view/4495519137/"


def test_parse_main_text_details_2026_dom():
    sample_main = """
Smart Bricks
Forward Deployed Engineer
Dubai, United Arab Emirates · 2 weeks ago · Over 100 applicants
Promoted by hirer · Actively reviewing applicants
Hybrid
Full-time
Easy Apply
Save
About the job
Deploying our AI agents inside client firms.
Location: London or Dubai
Requirements: Python, FastAPI, LLMs, SQL.
Set alert for similar jobs
About the company
Smart Bricks is an AI company.
"""
    parsed = LinkedInConnector.parse_main_text_details(
        sample_main,
        page_title="Forward Deployed Engineer | Smart Bricks | LinkedIn",
    )
    assert parsed["title"] == "Forward Deployed Engineer"
    assert parsed["company"] == "Smart Bricks"
    assert parsed["location"] == "Dubai, United Arab Emirates"
    assert "Python, FastAPI, LLMs, SQL." in parsed["description_raw"]
    assert "Set alert for similar jobs" not in parsed["description_raw"]
