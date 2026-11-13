"""
AI Provider Base Interface defining the contract for all LLM providers.
Decouples application logic from specific model architectures.
"""
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional
from pydantic import BaseModel

class AIProviderBase(ABC):
    """Abstract base class for all AI model providers."""

    @abstractmethod
    async def health_check(self) -> Dict[str, Any]:
        """Verify provider availability and operational status."""
        pass

    @abstractmethod
    async def generate(self, prompt: str, system_prompt: Optional[str] = None, temperature: float = 0.2) -> str:
        """Generate unstructured text completion."""
        pass

    @abstractmethod
    async def generate_structured(self, prompt: str, schema: type[BaseModel], system_prompt: Optional[str] = None) -> BaseModel:
        """Generate validated structured JSON output conforming to a Pydantic schema."""
        pass

    @abstractmethod
    async def evaluate_job_match(self, candidate_profile: Dict[str, Any], job_details: Dict[str, Any]) -> Dict[str, Any]:
        """Evaluate alignment between candidate profile and job requirements with detailed scoring."""
        pass

    @abstractmethod
    async def extract_job_requirements(self, job_description: str) -> Dict[str, Any]:
        """Extract structured technical skills, experience requirements, and education from job description."""
        pass

    @abstractmethod
    async def draft_application_answers(self, questions: List[str], candidate_profile: Dict[str, Any], job_details: Dict[str, Any]) -> Dict[str, str]:
        """Draft truthful, fact-based answers to application questionnaire based strictly on candidate profile."""
        pass
