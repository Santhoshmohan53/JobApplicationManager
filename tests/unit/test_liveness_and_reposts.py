"""
Unit tests for Posting Liveness, Repost/Ghost-Job Detection, and Role Change Radar.
"""
from datetime import datetime, timedelta, timezone
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database.database import Base
from app.database.models import Job
from app.database.repositories import JobSourceRepository
from app.matching.liveness import classify_posting_liveness, detect_repost_and_changes


def test_classify_posting_liveness_detects_closed_expired_and_live():
    assert classify_posting_liveness("<html><body>Apply now for Head of Procurement</body></html>", status_code=200)["status"] == "live"
    assert classify_posting_liveness("This job is no longer accepting applications.", status_code=200)["status"] == "closed"
    assert classify_posting_liveness("Not Found", status_code=404)["status"] == "closed"
    assert classify_posting_liveness(
        "Explore all open roles",
        status_code=200,
        requested_url="https://acme.com/jobs/12345",
        final_url="https://acme.com/careers/",
    )["status"] == "closed"
    assert classify_posting_liveness("", status_code=403)["status"] == "uncertain"


def test_detect_repost_and_jd_changes(tmp_path):
    db_file = tmp_path / "liveness_test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    with Session() as db:
        JobSourceRepository.ensure_default_sources(db)
        src = JobSourceRepository.get_by_code(db, "linkedin")

        old_job = Job(
            source_id=src.id,
            title="Senior Procurement Manager",
            company="Emaar Hospitality",
            job_url="https://www.linkedin.com/jobs/view/1001",
            canonical_url="https://www.linkedin.com/jobs/view/1001",
            description_raw="Manage hospitality procurement, SAP, vendor contracts.",
            discovered_at=datetime.now(timezone.utc) - timedelta(days=12),
        )
        db.add(old_job)
        db.commit()

        report = detect_repost_and_changes(
            db,
            company="Emaar Hospitality",
            title="Senior Procurement Manager",
            canonical_url="https://www.linkedin.com/jobs/view/2002",
            description_text="Manage hospitality procurement, SAP Ariba, vendor contracts, LightGBM forecasting.",
            window_days=30,
        )

        assert report["is_repost"] is True
        assert report["repost_count"] == 1
        assert report["jd_changed"] is True
        assert "lightgbm" in report["added_keywords"]
