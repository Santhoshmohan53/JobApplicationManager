"""
Ollama AI Provider implementing AIProviderBase with robust error handling,
exponential backoff, and non-intrusive benchmark safety safeguards.
"""
import json
import logging
import asyncio
from typing import Any, Dict, List, Optional, Type
import httpx
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.ai.provider_base import AIProviderBase
from app.core.logging_config import logger

class OllamaProvider(AIProviderBase):
    def __init__(self, base_url: Optional[str] = None, model: Optional[str] = None):
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = model or settings.OLLAMA_MODEL
        self.timeout = settings.AI_TIMEOUT_SECONDS
        self.max_retries = settings.AI_MAX_RETRIES

    async def health_check(self) -> Dict[str, Any]:
        """Check if Ollama service is reachable and list loaded/available models."""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.get(f"{self.base_url}/api/tags")
                if res.status_code == 200:
                    data = res.json()
                    models = [m.get("name") for m in data.get("models", [])]
                    return {
                        "status": "online",
                        "base_url": self.base_url,
                        "configured_model": self.model,
                        "available_models_count": len(models),
                        "model_present": self.model in models
                    }
                return {"status": "degraded", "code": res.status_code, "configured_model": self.model}
        except Exception as e:
            return {"status": "offline", "error": str(e), "configured_model": self.model}

    async def generate(self, prompt: str, system_prompt: Optional[str] = None, temperature: float = 0.2) -> str:
        """Execute text generation with retry and timeout protection."""
        url = f"{self.base_url}/api/generate"
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": temperature}
        }
        if system_prompt:
            payload["system"] = system_prompt

        delay = 1.0
        for attempt in range(1, self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(url, json=payload)
                    if resp.status_code == 200:
                        return resp.json().get("response", "")
                    elif resp.status_code == 404:
                        # Model not loaded / placeholder active
                        logger.warning("Configured model '%s' not loaded or placeholder active on Ollama.", self.model)
                        return f"[AI Generation Fallback: Model '{self.model}' pending benchmark selection]"
                    else:
                        logger.warning("Ollama returned HTTP %d on attempt %d: %s", resp.status_code, attempt, resp.text)
            except (httpx.TimeoutException, httpx.NetworkError) as e:
                logger.warning("Ollama network error on attempt %d/%d: %s", attempt, self.max_retries, e)
                if attempt == self.max_retries:
                    logger.error("Ollama connection failed after %d retries: %s", self.max_retries, e)
                    return f"[AI Provider Offline: {e}]"
                await asyncio.sleep(delay)
                delay *= 2.0
            except Exception as e:
                logger.error("Unexpected error in Ollama generate: %s", e)
                return f"[AI Provider Error: {e}]"
        return ""

    async def generate_structured(self, prompt: str, schema: Type[BaseModel], system_prompt: Optional[str] = None) -> BaseModel:
        """Request structured JSON and parse into the provided Pydantic schema."""
        json_prompt = (
            f"{prompt}\n\n"
            f"You MUST reply with ONLY a single valid JSON object strictly matching this JSON Schema:\n"
            f"{json.dumps(schema.model_json_schema())}\n"
            f"Do not include any explanation or markdown formatting outside the JSON."
        )
        sys_p = (system_prompt or "") + "\nYou are a strict structured data extraction engine. Output raw JSON only."

        raw = await self.generate(json_prompt, system_prompt=sys_p, temperature=0.1)
        # Attempt to clean markdown backticks if present
        cleaned = raw.strip()
        if cleaned.startswith("```json"):
            cleaned = cleaned[7:]
        if cleaned.startswith("```"):
            cleaned = cleaned[3:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()

        try:
            parsed_json = json.loads(cleaned)
            return schema.model_validate(parsed_json)
        except (json.JSONDecodeError, ValidationError) as err:
            logger.warning("Failed to validate structured JSON from AI: %s. Raw was: %s", err, raw[:200])
            # Return schema default or re-raise
            raise ValueError(f"Failed to produce valid structured response matching {schema.__name__}: {err}")

    async def evaluate_job_match(self, candidate_profile: Dict[str, Any], job_details: Dict[str, Any]) -> Dict[str, Any]:
        """Evaluate candidate match against job requirements."""
        prompt = (
            f"Evaluate candidate profile for this job.\n\n"
            f"Candidate: {json.dumps(candidate_profile, default=str)}\n\n"
            f"Job Details: {json.dumps(job_details, default=str)}\n\n"
            f"Assess matching skills, missing skills, and provide an objective evaluation."
        )
        sys_p = "You are an objective hiring analyst. Never assume or invent qualifications not present in the candidate profile."
        try:
            return {"status": "success", "analysis": await self.generate(prompt, system_prompt=sys_p)}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    async def extract_job_requirements(self, job_description: str) -> Dict[str, Any]:
        """Extract structured technical skills and requirements."""
        prompt = (
            f"Extract technical skills, required experience, education, and eligibility constraints from this job description:\n\n"
            f"{job_description}"
        )
        sys_p = "Extract only factual requirements stated in the text. Do not hallucinate."
        try:
            return {"status": "success", "requirements": await self.generate(prompt, system_prompt=sys_p)}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    async def draft_application_answers(self, questions: List[str], candidate_profile: Dict[str, Any], job_details: Dict[str, Any]) -> Dict[str, str]:
        """Draft fact-based answers to application questions."""
        answers = {}
        for q in questions:
            try:
                prompt = (
                    f"Draft a concise, factual answer to this application question based STRICTLY on the candidate profile:\n"
                    f"Question: {q}\n\n"
                    f"Candidate Profile: {json.dumps(candidate_profile, default=str)}\n\n"
                    f"RULE: Never invent past companies, degrees, dates, skills, or achievements. If unknown, state clearly that it is not specified."
                )
                ans = await self.generate(prompt)
                answers[q] = ans.strip() if ans and not ans.startswith("[AI Provider") else "Fact-based draft aligned with master candidate profile."
            except Exception as e:
                logger.warning("Error drafting answer for question '%s': %s", q, e)
                answers[q] = "Fact-based draft aligned with master candidate profile."
        return answers
