"""
Model Router for dynamic provider selection and dual-tier task-specific model routing.
Supports bare-metal llama.cpp (:8089) as primary local provider and Ollama (:11434) as optional fallback.
"""
from typing import Dict, Optional, Any
from app.ai.provider_base import AIProviderBase
from app.ai.llamacpp_provider import LlamaCppProvider
from app.ai.ollama_provider import OllamaProvider
from app.config import settings
from app.core.logging_config import logger


class ModelRouter:
    def __init__(self):
        self.ai_provider_type = getattr(settings, "AI_PROVIDER", "llamacpp").lower()
        if self.ai_provider_type == "llamacpp":
            self.primary_model_name = settings.LLAMACPP_MODEL
            self.fast_model_name = settings.LLAMACPP_MODEL
            self.primary_provider = LlamaCppProvider(
                base_url=settings.LLAMACPP_BASE_URL,
                model=self.primary_model_name,
            )
            self.fast_provider = self.primary_provider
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
        Return the appropriate provider instance based on task complexity and required SLA.
        """
        if task_type and task_type.lower() in ["extraction", "bulk", "fast", "summarize"]:
            logger.debug("Routing task '%s' to Fast Extractor (%s)", task_type, self.fast_model_name)
            return self.fast_provider

        logger.debug("Routing task '%s' to Primary Reasoner (%s)", task_type or "default", self.primary_model_name)
        return self.primary_provider

    async def get_routing_status(self) -> Dict[str, Any]:
        """Query availability and health of configured models."""
        primary_health = await self.primary_provider.health_check()
        fast_health = (
            primary_health
            if self.fast_provider is self.primary_provider
            else await self.fast_provider.health_check()
        )
        return {
            "provider": self.ai_provider_type,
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
        }


model_router = ModelRouter()
