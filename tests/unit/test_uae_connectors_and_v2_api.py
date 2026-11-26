"""
Unit & Integration tests for Bayt & GulfTalent UAE connectors and v2 FastAPI endpoints.
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.database.repositories import JobSourceRepository
from app.browser.connectors.bayt import BaytConnector
from app.browser.connectors.gulftalent import GulfTalentConnector


def test_bayt_and_gulftalent_connector_metadata_and_url_builders():
    bayt = BaytConnector()
    gt = GulfTalentConnector()

    assert bayt.source_code == "bayt"
    assert bayt.base_url == "https://www.bayt.com"
    assert "bayt.com" in bayt.build_search_url({"keywords": "procurement manager", "location": "uae"})

    assert gt.source_code == "gulftalent"
    assert gt.base_url == "https://www.gulftalent.com"
    assert "gulftalent.com" in gt.build_search_url({"keywords": "supply chain", "location": "dubai"})


def test_v2_analytics_and_sources_endpoints(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.database.database import Base, get_db

    engine = create_engine(f"sqlite:///{tmp_path / 'v2_api.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with TestingSessionLocal() as db:
        JobSourceRepository.ensure_default_sources(db)
        codes = {s.code for s in JobSourceRepository.get_all(db)}
        assert {"linkedin", "indeed", "naukri_gulf", "foundit", "bayt", "gulftalent"}.issubset(codes)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        gaps_res = client.get("/api/jobs/analytics/skill-gaps")
        assert gaps_res.status_code == 200
        assert "top_missing_skills" in gaps_res.json()

        cal_res = client.get("/api/jobs/analytics/calibration")
        assert cal_res.status_code == 200
        assert "bands" in cal_res.json()

        due_res = client.get("/api/applications/followups/due")
        assert due_res.status_code == 200
        assert isinstance(due_res.json(), list)
    finally:
        app.dependency_overrides.clear()
