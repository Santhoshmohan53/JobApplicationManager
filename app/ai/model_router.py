"""
Model Router for dynamic provider selection and dual-tier task-specific model routing.
Tier 1 Reasoner: qwen3.5:4b (Job matching, draft questionnaire answers, structured validation)
Tier 2 Fast Extractor: openbmb/minicpm-v4.6:latest (High-speed bulk extraction at 33.4 t/s)
"""
from typing import Dict, Optional, Any
from app.ai.provider_base import AIProviderBase
from app.ai.ollama_provider import OllamaProvider
from app.config import settings
from app.core.logging_config import logger

class ModelRouter:
    def __init__(self):
        self.primary_model_name = settings.OLLAMA_MODEL
        self.fast_model_name = settings.OLLAMA_FAST_MODEL

        # Primary reasoning provider (qwen3.5:4b - Benchmark Score: 99/100 Above Waterline)
        self.primary_provider = OllamaProvider(
            base_url=settings.OLLAMA_BASE_URL,
            model=self.primary_model_name
        )

        # High-throughput extraction provider (minicpm-v4.6 - Benchmark Score: 89-96/100, 33.4 t/s)
        self.fast_provider = OllamaProvider(
            base_url=settings.OLLAMA_BASE_URL,
            model=self.fast_model_name
        )

    def get_provider(self, task_type: Optional[str] = None) -> AIProviderBase:
        """
        Return the appropriate provider instance based on task complexity and required SLA.
        - 'extraction', 'bulk', 'fast', 'summarize' -> Fast Extractor (minicpm-v4.6)
        - 'reasoning', 'matching', 'drafting', 'evaluation', default -> Primary Reasoner (qwen3.5:4b)
        """
        if task_type and task_type.lower() in ["extraction", "bulk", "fast", "summarize"]:
            logger.debug("Routing task '%s' to Fast Extractor (%s)", task_type, self.fast_model_name)
            return self.fast_provider

        logger.debug("Routing task '%s' to Primary Reasoner (%s)", task_type or "default", self.primary_model_name)
        return self.primary_provider

    async def get_routing_status(self) -> Dict[str, Any]:
        """Query availability and health of both configured models in the dual-tier setup."""
        primary_health = await self.primary_provider.health_check()
        fast_health = await self.fast_provider.health_check()
        return {
            "tier1_primary_reasoner": {
                "model": self.primary_model_name,
                "role": "Evaluation, Matching, Drafting, Safety Gates",
                "benchmark_score": "99/100 (Above Waterline)",
                "health": primary_health
            },
            "tier2_fast_extractor": {
                "model": self.fast_model_name,
                "role": "High-Speed Bulk Job Requirements Extraction",
                "benchmark_score": "89-96/100 (33.4 t/s)",
                "health": fast_health
            }
        }

model_router = ModelRouter()
