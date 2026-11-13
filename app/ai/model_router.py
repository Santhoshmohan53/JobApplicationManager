"""
Model Router for dynamic provider selection and task-specific model routing.
"""
from typing import Dict, Optional
from app.ai.provider_base import AIProviderBase
from app.ai.ollama_provider import OllamaProvider
from app.config import settings
from app.core.logging_config import logger

class ModelRouter:
    def __init__(self):
        self._providers: Dict[str, AIProviderBase] = {}
        # Default Ollama provider
        self.default_provider = OllamaProvider()

    def get_provider(self, task_type: Optional[str] = None) -> AIProviderBase:
        """
        Return the appropriate provider instance for a task.
        Allows future routing of specialized models (e.g. fast model for extraction,
        larger model for evaluation) once the benchmark completes.
        """
        return self.default_provider

model_router = ModelRouter()
