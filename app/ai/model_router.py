"""
Model Router for dynamic provider selection and dual-tier task-specific model routing.
Supports:
- 'ollama': Dual-tier Ollama routing (qwen3.5:4b reasoner + minicpm-v4.6 fast extractor)
- 'llamacpp': Bare-metal llama-server OpenAI-compatible provider (:8089)
- 'auto': Try primary configured provider, fall back to whichever local engine is online
"""
from typing import Dict, Optional, Any
from app.ai.provider_base import AIProviderBase
from app.ai.llamacpp_provider import LlamaCppProvider
from app.ai.ollama_provider import OllamaProvider
from app.config import settings
from app.core.logging_config import logger


class ModelRouter:
    def __init__(self, provider_mode: Optional[str] = None):
        self.provider_mode = (provider_mode or getattr(settings, "AI_PROVIDER", "llamacpp") or "llamacpp").lower()
        self.ai_provider_type = self.provider_mode
        self.llamacpp_model_name = settings.LLAMACPP_MODEL
        self.llamacpp_provider = LlamaCppProvider(
            base_url=settings.LLAMACPP_BASE_URL,
            model=self.llamacpp_model_name,
        )
        if self.provider_mode == "llamacpp":
            self.primary_model_name = settings.LLAMACPP_MODEL
            self.fast_model_name = settings.LLAMACPP_MODEL
            self.primary_provider = self.llamacpp_provider
            self.fast_provider = self.llamacpp_provider
        else:
            self.primary_model_name = settings.OLLAMA_MODEL
            self.fast_model_name = settings.OLLAMA_FAST_MODEL
            self.primary_provider = OllamaProvider(
                base_url=settings.OLLAMA_BASE_URL,
                model=self.primary_model_name,
            )
            self.fast_provider = OllamaProvider(
                base_url=settings.OLLAMA_BASE_URL,
                model=self.fast_model_name,
            )

    def get_provider(self, task_type: Optional[str] = None) -> AIProviderBase:
        """
        Return the configured provider synchronously based on provider_mode and task complexity.
        """
        if self.provider_mode == "llamacpp":
            logger.debug("Routing task '%s' to llama.cpp (%s)", task_type or "default", self.llamacpp_model_name)
            return self.llamacpp_provider

        if task_type and task_type.lower() in ["extraction", "bulk", "fast", "summarize"]:
            logger.debug("Routing task '%s' to Fast Extractor (%s)", task_type, self.fast_model_name)
            return self.fast_provider

        logger.debug("Routing task '%s' to Primary Reasoner (%s)", task_type or "default", self.primary_model_name)
        return self.primary_provider

    async def resolve_active_provider(self, task_type: Optional[str] = None) -> AIProviderBase:
        """
        Return the active provider, checking health when provider_mode == 'auto'.
        """
        if self.provider_mode != "auto":
            return self.get_provider(task_type)

        candidate = self.get_provider(task_type)
        cand_health = await candidate.health_check()
        if cand_health.get("status") == "online":
            return candidate

        llama_health = await self.llamacpp_provider.health_check()
        if llama_health.get("status") == "online":
            logger.info("Ollama offline; auto-routing task '%s' to llama.cpp (%s)", task_type or "default", self.llamacpp_model_name)
            return self.llamacpp_provider

        return candidate

    async def get_routing_status(self) -> Dict[str, Any]:
        """Query availability and health of configured local AI providers."""
        primary_health = await self.primary_provider.health_check()
        fast_health = (
            primary_health
            if self.fast_provider is self.primary_provider
            else await self.fast_provider.health_check()
        )
        llamacpp_health = (
            primary_health
            if self.llamacpp_provider is self.primary_provider
            else await self.llamacpp_provider.health_check()
        )
        return {
            "provider": self.provider_mode,
            "provider_mode": self.provider_mode,
            "tier1_primary_reasoner": {
                "model": self.primary_model_name,
                "role": "Evaluation, Matching, Drafting, Safety Gates",
                "health": primary_health,
            },
            "tier2_fast_extractor": {
                "model": self.fast_model_name,
                "role": "High-Speed Structured Job Requirements Extraction",
                "health": fast_health,
            },
            "llamacpp_provider": {
                "model": self.llamacpp_model_name,
                "base_url": settings.LLAMACPP_BASE_URL,
                "role": "Bare-Metal AVX2 Local Inference (:8089)",
                "health": llamacpp_health,
            },
        }


model_router = ModelRouter()
