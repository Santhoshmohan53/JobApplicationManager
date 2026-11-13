"""
Unit tests for duplicate detection across multiple signals.
"""
import pytest
from app.database.database import SessionLocal
from app.database.models import Job, JobSource
from app.matching.duplicate_detector import DuplicateDetector

@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

def test_canonicalize_url():
    """Verify tracking parameters are properly stripped."""
    raw1 = "https://www.linkedin.com/jobs/view/12345678?utm_source=share&utm_medium=member_desktop&refId=abc123"
    raw2 = "https://www.linkedin.com/jobs/view/12345678"
    assert DuplicateDetector.canonicalize_url(raw1) == DuplicateDetector.canonicalize_url(raw2)

def test_text_similarity():
    """Verify description token overlap calculation."""
    desc1 = "Senior Python Engineer needed with FastAPI and SQLite experience."
    desc2 = "Senior Python Engineer required with FastAPI and SQLite background."
    sim = DuplicateDetector.calculate_text_similarity(desc1, desc2)
    assert sim >= 0.60

def test_duplicate_detection_against_db(db):
    """Test duplicate detection against stored jobs."""
    # Clean up any leftover test jobs from previous runs
    db.query(Job).filter(Job.company == "Global FinTech Corp").delete()
    db.commit()

    source = db.query(JobSource).first()
    
    # Ingest original job
    original_job = Job(
        source_id=source.id,
        title="Lead Backend Architect",
        company="Global FinTech Corp",
        location="Dubai",
        job_url="https://www.indeed.com/viewjob?jk=987654321&utm_campaign=jobalert",
        canonical_url=DuplicateDetector.canonicalize_url("https://www.indeed.com/viewjob?jk=987654321&utm_campaign=jobalert"),
        description_raw="Lead Backend Architect to oversee high-frequency distributed microservices in Python."
    )
    db.add(original_job)
    db.commit()
    db.refresh(original_job)

    # Test exact URL match duplicate
    incoming_same_url = {
        "job_url": "https://www.indeed.com/viewjob?jk=987654321&utm_source=email",
        "company": "Global FinTech Corp",
        "title": "Lead Backend Architect",
        "description_raw": "Lead Backend Architect to oversee high-frequency distributed microservices in Python."
    }
    is_dup, master_id, conf, reason = DuplicateDetector.check_duplicate(db, incoming_same_url)
    assert is_dup is True
    assert master_id == original_job.id
    assert conf == 1.0

    # Test cross-platform same company & title with high description overlap
    incoming_cross_platform = {
        "job_url": "https://www.linkedin.com/jobs/view/55555555",
        "company": "Global FinTech Corp",
        "title": "Lead Backend Architect",
        "location": "Dubai",
        "description_raw": "Lead Backend Architect to oversee high-frequency distributed microservices in Python."
    }
    is_dup2, master_id2, conf2, reason2 = DuplicateDetector.check_duplicate(db, incoming_cross_platform)
    assert is_dup2 is True
    assert master_id2 == original_job.id
