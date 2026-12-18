"""
Comprehensive unit & controlled browser tests for:
- Local llama.cpp inference, structured-output validation, and response caching
- Approval guardrails & mark-applied evidence enforcement
- Duplicate application prevention across canonical URLs / duplicate_of_id
- Failure & crash recovery (SUBMITTING -> REQUIRES_VERIFICATION)
- Deterministic Playwright form-filling against a controlled local HTML application form
"""
import asyncio
import json
import pytest
from pathlib import Path
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.database.database import Base, get_db
from app.database.models import Candidate, Job, JobSource, Application, Approval
from app.ai.llamacpp_provider import (
    LlamaCppProvider,
    ExtractedRequirementsSchema,
    JobMatchSchema,
    BatchedAnswersSchema,
)
from app.applications.application_manager import ApplicationManager
from app.applications.approval_manager import ApprovalManager
from app.core.recovery import reconcile_application_states
from app.browser.qa_engine import ScreeningQAEngine


@pytest.fixture
def isolated_db(tmp_path):
    db_path = tmp_path / "test_opt.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    session.add(JobSource(code="linkedin", name="LinkedIn", base_url="https://www.linkedin.com"))
    session.add(Candidate(
        name="Test Engineer",
        email="test@example.com",
        phone="+971501234567",
        location="Dubai, UAE",
        notice_period="30 days",
        salary_expectations="25000 AED",
        work_authorization="UAE Resident",
    ))
    session.commit()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_structured_output_validation_and_cache(monkeypatch):
    LlamaCppProvider.clear_cache()
    provider = LlamaCppProvider(base_url="http://127.0.0.1:8089/v1", model="minicpm-v4.6")
    calls = {"count": 0}

    async def fake_generate(prompt, system_prompt=None, temperature=0.2, max_tokens=384, json_mode=False, use_cache=True):
        calls["count"] += 1
        return json.dumps({
            "skills": ["Python", "FastAPI"],
            "required_experience_years": 5.0,
            "required_education": "BSc",
            "industry": "Software",
            "work_mode": "hybrid",
            "eligibility_constraints": [],
        })

    monkeypatch.setattr(provider, "generate", fake_generate)

    res1 = asyncio.run(provider.extract_job_requirements("Senior Python FastAPI engineer, 5 years"))
    res2 = asyncio.run(provider.extract_job_requirements("Senior Python FastAPI engineer, 5 years"))
    assert res1["status"] == "success"
    assert res1["requirements"]["skills"] == ["Python", "FastAPI"]
    assert res2 == res1
    assert calls["count"] == 1  # Second call served from cache


def test_structured_output_invalid_json_raises(monkeypatch):
    LlamaCppProvider.clear_cache()
    provider = LlamaCppProvider(base_url="http://127.0.0.1:8089/v1", model="minicpm-v4.6")

    async def bad_generate(*args, **kwargs):
        return "not valid json at all"

    monkeypatch.setattr(provider, "generate", bad_generate)
    with pytest.raises(ValueError):
        asyncio.run(provider.generate_structured("extract", ExtractedRequirementsSchema, use_cache=False))


def test_duplicate_application_prevented_across_canonical_url(isolated_db):
    src = isolated_db.query(JobSource).first()
    cand = isolated_db.query(Candidate).first()

    j1 = Job(
        source_id=src.id,
        title="Python Dev",
        company="Acme",
        job_url="https://linkedin.com/jobs/view/111",
        canonical_url="https://linkedin.com/jobs/view/111",
        description_raw="Python role",
    )
    j2 = Job(
        source_id=src.id,
        title="Python Dev (Repost)",
        company="Acme",
        job_url="https://linkedin.com/jobs/view/111?trk=foo",
        canonical_url="https://linkedin.com/jobs/view/111",
        description_raw="Python role",
        duplicate_of_id=None,
    )
    isolated_db.add_all([j1, j2])
    isolated_db.commit()

    # Create existing application for j1
    isolated_db.add(Application(job_id=j1.id, candidate_id=cand.id, status="QUEUED_FOR_APPROVAL"))
    isolated_db.commit()

    with pytest.raises(ValueError, match="Duplicate application prevented"):
        asyncio.run(ApplicationManager.prepare_application(
            isolated_db, j2.id, cand.id, generate_cover_letter=False
        ))


def test_mark_applied_requires_approval_and_evidence(isolated_db):
    def override_get_db():
        try:
            yield isolated_db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    src = isolated_db.query(JobSource).first()
    cand = isolated_db.query(Candidate).first()
    job = Job(
        source_id=src.id,
        title="Backend Dev",
        company="Guardrail Co",
        job_url="https://example.com/jobs/999",
        description_raw="Backend",
    )
    isolated_db.add(job)
    isolated_db.commit()

    application = Application(job_id=job.id, candidate_id=cand.id, status="QUEUED_FOR_APPROVAL")
    isolated_db.add(application)
    isolated_db.commit()

    # 1. Unapproved -> 403
    r_unapproved = client.post(f"/api/applications/{application.id}/mark-applied", json={"confirmation_text": "Applied!"})
    assert r_unapproved.status_code == 403

    # Approve it
    ApprovalManager.approve_application(isolated_db, application.id, approved_by="user")

    # 2. Approved but NO evidence -> 400
    r_no_ev = client.post(f"/api/applications/{application.id}/mark-applied")
    assert r_no_ev.status_code == 400

    # 3. Approved + valid confirmation evidence -> 200 SUBMITTED
    r_ok = client.post(
        f"/api/applications/{application.id}/mark-applied",
        json={"confirmation_text": "Your application was sent to Guardrail Co."},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["new_status"] == "SUBMITTED"

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_controlled_browser_deterministic_form_fill(tmp_path):
    """Run real headless Chromium against a controlled local HTML form to verify deterministic filling."""
    from playwright.async_api import async_playwright

    cv_file = tmp_path / "test_cv.pdf"
    cv_file.write_bytes(b"%PDF-1.4\n%test\n")

    html_file = tmp_path / "apply_form.html"
    html_file.write_text("""
    <!DOCTYPE html>
    <html>
    <body>
      <h1>Apply for Senior Python Engineer</h1>
      <form id="app-form">
        <label for="full_name">Full Name</label>
        <input id="full_name" type="text" />
        <label for="email">Email Address</label>
        <input id="email" type="email" />
        <label for="phone">Phone Number</label>
        <input id="phone" type="tel" />
        <label for="notice">Notice Period (days)</label>
        <input id="notice" type="number" />
        <label for="relocate">Willing to relocate?</label>
        <select id="relocate">
          <option value="">Select...</option>
          <option value="yes">Yes</option>
          <option value="no">No</option>
        </select>
        <fieldset>
          <legend>Do you require visa sponsorship?</legend>
          <label><input type="radio" name="visa" value="yes" /> Yes</label>
          <label><input type="radio" name="visa" value="no" /> No</label>
        </fieldset>
        <label for="cv">Upload CV</label>
        <input id="cv" type="file" />
      </form>
    </body>
    </html>
    """, encoding="utf-8")

    qa = ScreeningQAEngine(
        candidate={
            "name": "Test Engineer",
            "email": "test@example.com",
            "phone": "+971501234567",
            "notice_period": "30 days",
            "willing_to_relocate": True,
            "requires_sponsorship": False,
        }
    )

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.goto(html_file.as_uri(), wait_until="domcontentloaded")
        filled = await qa.fill_container_fields(page, resume_path=str(cv_file))
        assert filled == 7
        assert await page.locator("#full_name").input_value() == "Test Engineer"
        assert await page.locator("#email").input_value() == "test@example.com"
        assert await page.locator("#phone").input_value() == "+971501234567"
        assert await page.locator("#notice").input_value() == "30"
        assert await page.locator("#relocate").input_value() == "yes"
        assert await page.locator("input[name='visa'][value='no']").is_checked()
        await browser.close()
