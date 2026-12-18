"""
Unit tests for dynamic ModelRouter (ollama / llamacpp / auto), shared prompt templates,
and graceful offline fallback in LlamaCppProvider.
"""
import pytest
from unittest.mock import AsyncMock, patch

from app.ai.model_router import ModelRouter
from app.ai.llamacpp_provider import LlamaCppProvider
from app.ai.ollama_provider import OllamaProvider


def test_model_router_selects_llamacpp_provider():
    router = ModelRouter(provider_mode="llamacpp")
    p_reason = router.get_provider("reasoning")
    p_fast = router.get_provider("extraction")

    assert isinstance(p_reason, LlamaCppProvider)
    assert isinstance(p_fast, LlamaCppProvider)


def test_model_router_defaults_to_ollama_when_configured():
    router = ModelRouter(provider_mode="ollama")
    assert isinstance(router.get_provider("reasoning"), OllamaProvider)
    assert isinstance(router.get_provider("extraction"), OllamaProvider)


@pytest.mark.asyncio
async def test_model_router_auto_falls_back_to_online_provider():
    router = ModelRouter(provider_mode="auto")
    with patch.object(OllamaProvider, "health_check", new=AsyncMock(return_value={"status": "offline"})), \
         patch.object(LlamaCppProvider, "health_check", new=AsyncMock(return_value={"status": "online", "engine": "llama.cpp bare-metal"})):
        provider = await router.resolve_active_provider("reasoning")
        assert isinstance(provider, LlamaCppProvider)


def test_prompt_templates_include_echo_trap_and_grounding_rules():
    from app.ai.prompts import templates

    prompt = templates.build_cover_letter_drafter_prompt(
        candidate_profile={"name": "Santhosh", "skills": ["Procurement", "SAP"]},
        job_details={"title": "Head of Procurement", "company": "Acme", "description": "Need fast-paced rockstar with SAP experience"},
    )
    assert "Santhosh" in prompt
    assert "Acme" in prompt
    assert "never" in prompt.lower() or "fabricate" in prompt.lower()
    assert hasattr(templates, "ECHO_TRAP_VOICE_WORDS")
    assert "rockstar" in templates.ECHO_TRAP_VOICE_WORDS


@pytest.mark.asyncio
async def test_llamacpp_draft_answers_graceful_fallback_on_error():
    provider = LlamaCppProvider(base_url="http://127.0.0.1:59999/v1", model="test-model")
    provider.max_retries = 1
    answers = await provider.draft_application_answers(
        ["Why this role?"],
        {"name": "Alex", "skills": ["Python"]},
        {"title": "Engineer", "company": "TestCo"},
    )
    assert "Why this role?" in answers
    assert len(answers["Why this role?"]) > 0
