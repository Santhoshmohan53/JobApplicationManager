"""
Unit tests for deterministic CV/Cover-Letter Fact Verifier, ATS PDF Text-Layer Checker,
and Drafter-Reviewer + HTML-to-PDF Document Pipeline.
"""
import pytest
from unittest.mock import AsyncMock

from app.documents.fact_verifier import verify_generated_claims, verify_pdf_ats
from app.documents.document_generator import DocumentGenerator


def test_fact_verifier_blocks_unverified_metrics_and_echo_traps():
    profile = {
        "name": "Santhosh M. Pillai",
        "email": "santhosh@example.com",
        "skills": ["Strategic Sourcing", "SAP Ariba", "Contract Management"],
        "raw_text": "Managed $5M procurement spend and 1,150 suppliers in Dubai.",
    }
    bad_draft = (
        "As a rockstar procurement ninja, I managed $99M spend across 45 countries "
        "and boosted EBITDA by 42% using SAP Ariba."
    )
    report = verify_generated_claims(bad_draft, profile, source_cv_text=profile["raw_text"])

    assert report["passed"] is False
    assert any("99m" in m.lower() or "42%" in m.lower() for m in report["unverified_metrics"])
    assert "rockstar" in report["echo_traps_found"]


def test_fact_verifier_passes_grounded_claims():
    profile = {
        "name": "Santhosh M. Pillai",
        "email": "santhosh@example.com",
        "skills": ["Strategic Sourcing", "SAP Ariba"],
        "raw_text": "Managed $5M procurement spend and 1,150 suppliers in Dubai.",
    }
    good_draft = "I bring hands-on Strategic Sourcing and SAP Ariba experience managing $5M procurement spend across 1,150 suppliers."
    report = verify_generated_claims(good_draft, profile, source_cv_text=profile["raw_text"])

    assert report["passed"] is True
    assert report["unverified_metrics"] == []
    assert report["echo_traps_found"] == []


@pytest.mark.asyncio
async def test_drafter_reviewer_and_ats_pdf_pipeline(tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "GENERATED_DOCS_DIR", tmp_path)

    mock_ai = AsyncMock()
    # First call: drafter, second call: reviewer
    mock_ai.generate = AsyncMock(side_effect=[
        "I am applying for Head of Procurement at GulfCo with SAP Ariba and $5M spend management.",
        "I am applying for Head of Procurement at GulfCo leveraging Strategic Sourcing, SAP Ariba, and $5M spend delivery.",
    ])

    profile = {
        "name": "Santhosh M. Pillai",
        "email": "santhosh@example.com",
        "phone": "+971 54 79 56 423",
        "location": "Dubai, UAE",
        "skills": ["Strategic Sourcing", "SAP Ariba", "Contract Management"],
        "raw_text": "Senior Procurement Manager managing $5M spend, SAP Ariba, Strategic Sourcing, Contract Management.",
    }
    job = {
        "title": "Head of Procurement",
        "company": "GulfCo",
        "description": "Seeking Head of Procurement with SAP Ariba and Strategic Sourcing experience.",
    }

    result = await DocumentGenerator.generate_tailored_application_docs(
        candidate_profile=profile,
        job_details=job,
        ai_provider=mock_ai,
        source_cv_text=profile["raw_text"],
        render_pdf=True,
    )

    assert mock_ai.generate.call_count == 2
    assert result["cover_letter_docx"].exists()
    assert result["cv_pdf"].exists()
    assert result["fact_verification"]["passed"] is True

    ats_report = verify_pdf_ats(
        result["cv_pdf"],
        expected_email="santhosh@example.com",
        target_keywords=["SAP Ariba", "Strategic Sourcing", "Procurement"],
    )
    assert ats_report["passed"] is True
    assert ats_report["page_count"] >= 1
    assert ats_report["email_present"] is True
    assert ats_report["keyword_coverage"] > 0.5
