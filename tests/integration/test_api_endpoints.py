"""
Integration tests for FastAPI endpoints and Dashboard API.
"""
import pytest
from fastapi.testclient import TestClient
from app.main import app

@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c

def test_api_health_endpoint(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "healthy"
    assert data["database"]["integrity_check"] == "OK"

def test_dashboard_root_serves_html(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "Job Application Manager" in res.text

def test_system_status_endpoint(client):
    res = client.get("/api/settings/status")
    assert res.status_code == 200
    data = res.json()
    assert data["app_name"] == "JobApplicationManager"
    assert "ai_provider" in data
    assert "sources" in data
    assert len(data["sources"]) >= 4

def test_jobs_list_endpoint(client):
    res = client.get("/api/jobs")
    assert res.status_code == 200
    assert isinstance(res.json(), list)

def test_applications_counts_endpoint(client):
    res = client.get("/api/applications/counts")
    assert res.status_code == 200
    data = res.json()
    assert "QUEUED_FOR_APPROVAL" in data
    assert "SUBMITTED" in data
