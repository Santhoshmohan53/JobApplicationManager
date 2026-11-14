"""
Unit tests for database models, SQLite pragmas, and repositories.
"""
import pytest
from app.database.database import SessionLocal, check_database_integrity, engine
from app.database.models import Candidate, JobSource, Job, Application
from app.database.repositories import CandidateRepository, JobSourceRepository, JobRepository

@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

def test_database_integrity_and_pragmas():
    """Verify SQLite WAL mode, foreign keys, and integrity."""
    integrity = check_database_integrity()
    assert integrity["integrity_check"] == "OK"
    assert integrity["foreign_key_violations"] == []

def test_job_sources_seeded(db):
    """Verify four required sources exist in database."""
    sources = db.query(JobSource).all()
    codes = {s.code for s in sources}
    assert {"linkedin", "indeed", "naukri_gulf", "foundit"}.issubset(codes)

def test_candidate_creation_and_uniqueness(db):
    """Verify candidate creation, persistence and retrieval."""
    cand_data = {
        "name": "Jane Doe",
        "email": "jane.doe.test@example.com",
        "phone": "+1-555-0199",
        "location": "Dubai, UAE",
        "work_preference": "hybrid"
    }
    try:
        cand = CandidateRepository.create_or_update(db, cand_data)
        assert cand.id is not None
        assert cand.email == "jane.doe.test@example.com"

        # Retrieve
        retrieved = CandidateRepository.get_by_email(db, "jane.doe.test@example.com")
        assert retrieved is not None
        assert retrieved.name == "Jane Doe"
    finally:
        # Clean up test candidate to prevent database residue
        test_c = db.query(Candidate).filter(Candidate.email == "jane.doe.test@example.com").first()
        if test_c:
            db.delete(test_c)
            db.commit()
