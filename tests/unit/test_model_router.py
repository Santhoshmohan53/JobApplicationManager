"""
Unit tests for Dual-Tier AI Model Router.
Verifies task routing between Primary Reasoner (qwen3.5:4b) and Fast Extractor (minicpm-v4.6).
"""
import pytest
from app.ai.model_router import ModelRouter

def test_model_router_tier_routing():
    router = ModelRouter()
    
    # Test primary reasoning tasks
    reasoning_provider = router.get_provider("reasoning")
    assert reasoning_provider.model == "qwen3.5:4b"

    matching_provider = router.get_provider("matching")
    assert matching_provider.model == "qwen3.5:4b"

    drafting_provider = router.get_provider("drafting")
    assert drafting_provider.model == "qwen3.5:4b"

    default_provider = router.get_provider(None)
    assert default_provider.model == "qwen3.5:4b"

    # Test high-throughput extraction tasks
    extraction_provider = router.get_provider("extraction")
    assert extraction_provider.model == "openbmb/minicpm-v4.6:latest"

    bulk_provider = router.get_provider("bulk")
    assert bulk_provider.model == "openbmb/minicpm-v4.6:latest"

@pytest.mark.asyncio
async def test_model_router_status_reporting():
    router = ModelRouter()
    status = await router.get_routing_status()
    assert "tier1_primary_reasoner" in status
    assert status["tier1_primary_reasoner"]["model"] == "qwen3.5:4b"
    assert "tier2_fast_extractor" in status
    assert status["tier2_fast_extractor"]["model"] == "openbmb/minicpm-v4.6:latest"
