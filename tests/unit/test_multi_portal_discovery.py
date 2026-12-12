"""Unit tests for multi-portal discovery, access failure tracking, and pipeline integration."""
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from app.browser.connectors.base import JobSourceConnector
from app.browser.connectors.monster import MonsterConnector
from app.services.discovery_service import run_multi_portal_discovery


def test_monster_connector_implements_common_interface():
    conn = MonsterConnector()
    assert isinstance(conn, JobSourceConnector)
    assert conn.source_code == "monster"
    assert conn.base_url == "https://www.monster.com"
    assert conn.last_access_error is None


@pytest.mark.asyncio
async def test_monster_connector_records_http_403_access_failure():
    conn = MonsterConnector()
    fake_page = MagicMock()
    fake_resp = MagicMock()
    fake_resp.status = 403
    fake_page.goto = AsyncMock(return_value=fake_resp)
    fake_page.title = AsyncMock(return_value="monster.com")
    conn.browser_manager.initialize = AsyncMock(return_value=fake_page)
    conn.browser_manager.check_for_captcha_or_challenge = AsyncMock(return_value={"challenge_detected": False})

    ok = await conn.connect()
    assert ok is False
    assert conn.last_access_error is not None
    assert "403" in conn.last_access_error


@pytest.mark.asyncio
async def test_discovery_distinguishes_access_failure_from_zero_results():
    class BlockedConnector:
        def __init__(self):
            self.last_access_error = "HTTP 403 (Blocked - Indeed.com)"

        async def connect(self):
            return False

        async def close(self):
            pass

    class EmptyConnector:
        def __init__(self):
            self.last_access_error = None

        async def connect(self):
            return True

        async def search_jobs(self, criteria):
            return []

        async def close(self):
            pass

    mock_registry = {
        "indeed": BlockedConnector,
        "foundit": EmptyConnector,
    }

    with patch("app.services.discovery_service.CONNECTOR_REGISTRY", mock_registry):
        result = await run_multi_portal_discovery(
            candidate_id=4,
            criteria={"keywords": "Procurement Manager", "location": "Dubai, UAE"},
            portals=["indeed", "foundit"],
            max_details_per_portal=2,
        )

    reports = {r["portal"]: r for r in result["portal_reports"]}
    assert reports["indeed"]["status"] == "access_failed"
    assert "403" in reports["indeed"]["error"]
    assert reports["foundit"]["status"] == "zero_results"
    assert reports["foundit"]["error"] is None
