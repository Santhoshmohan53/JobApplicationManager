"""
Unit tests for AI Model Router.
Verifies bare-metal llama.cpp (:8089) routing and optional Ollama fallback routing.
"""
import pytest
from app.ai.model_router import ModelRouter
from app.config import settings


def test_model_router_llamacpp_routing(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "llamacpp")
    router = ModelRouter()

    assert router.get_provider("reasoning").model == settings.LLAMACPP_MODEL
    assert router.get_provider("matching").model == settings.LLAMACPP_MODEL
    assert router.get_provider("drafting").model == settings.LLAMACPP_MODEL
    assert router.get_provider(None).model == settings.LLAMACPP_MODEL
    assert router.get_provider("extraction").model == settings.LLAMACPP_MODEL
    assert router.get_provider("bulk").model == settings.LLAMACPP_MODEL


def test_model_router_ollama_fallback_routing(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "ollama")
    router = ModelRouter()

    assert router.get_provider("reasoning").model == settings.OLLAMA_MODEL
    assert router.get_provider("extraction").model == settings.OLLAMA_FAST_MODEL


@pytest.mark.asyncio
async def test_model_router_status_reporting():
    router = ModelRouter()
    status = await router.get_routing_status()
    assert "tier1_primary_reasoner" in status
    assert "tier2_fast_extractor" in status
    assert status["tier1_primary_reasoner"]["model"] == router.primary_model_name
    assert status["tier2_fast_extractor"]["model"] == router.fast_model_name
