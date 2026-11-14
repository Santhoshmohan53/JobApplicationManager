"""
High-Performance llama.cpp AI Provider implementing AIProviderBase.
Directly interfaces with bare-metal llama-server via OpenAI-compatible endpoints (:8089).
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

class LlamaCppProvider(AIProviderBase):
    def __init__(self, base_url: Optional[str] = None, model: Optional[str] = None):
        self.base_url = (base_url or getattr(settings, "LLAMACPP_BASE_URL", "http://127.0.0.1:8089/v1")).rstrip("/")
        self.model = model or getattr(settings, "LLAMACPP_MODEL", "minicpm-v4.6")
        self.timeout = settings.AI_TIMEOUT_SECONDS
        self.max_retries = settings.AI_MAX_RETRIES

    async def health_check(self) -> Dict[str, Any]:
        """Check if llama.cpp server is reachable and query loaded model."""
        try:
            root_url = self.base_url.replace("/v1", "")
            async with httpx.AsyncClient(timeout=3.0) as client:
                res = await client.get(f"{root_url}/health")
                if res.status_code == 200:
                    models_res = await client.get(f"{self.base_url}/models")
                    models = []
                    if models_res.status_code == 200:
                        m_data = models_res.json()
                        models = [m.get("id") for m in m_data.get("data", [])]
                    return {
                        "status": "online",
                        "engine": "llama.cpp bare-metal",
                        "base_url": self.base_url,
                        "configured_model": self.model,
                        "available_models": models
                    }
                return {"status": "degraded", "code": res.status_code, "configured_model": self.model}
        except Exception as e:
            return {"status": "offline", "error": str(e), "configured_model": self.model}

    async def generate(self, prompt: str, system_prompt: Optional[str] = None, temperature: float = 0.2) -> str:
        """Execute text generation against /v1/chat/completions."""
        url = f"{self.base_url}/chat/completions"
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": 1024
        }

        delay = 1.0
        for attempt in range(1, self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(url, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        choice = data.get("choices", [{}])[0].get("message", {})
                        content = choice.get("content") or choice.get("reasoning_content") or ""
                        # If thoughts are enclosed in <think> tags, extract final answer if present
                        if "</think>" in content:
                            parts = content.split("</think>")
                            if len(parts) > 1 and parts[1].strip():
                                content = parts[1].strip()
                        return content.strip()
                    else:
                        logger.warning("llama-server HTTP %d on attempt %d: %s", resp.status_code, attempt, resp.text)
            except (httpx.TimeoutException, httpx.NetworkError) as e:
                logger.warning("llama-server network error on attempt %d/%d: %s", attempt, self.max_retries, e)
                if attempt == self.max_retries:
                    raise
                await asyncio.sleep(delay)
                delay *= 2.0
            except Exception as e:
                logger.error("Unexpected error in llama-server generate: %s", e)
                raise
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
        cleaned = raw.strip()
        if "```json" in cleaned:
            cleaned = cleaned.split("```json")[1].split("```")[0].strip()
        elif "```" in cleaned:
            cleaned = cleaned.split("```")[1].split("```")[0].strip()
        
        # Ensure we locate JSON bracket boundaries
        if "{" in cleaned and "}" in cleaned:
            start = cleaned.find("{")
            end = cleaned.rfind("}") + 1
            cleaned = cleaned[start:end]

        try:
            parsed_json = json.loads(cleaned)
            return schema.model_validate(parsed_json)
        except (json.JSONDecodeError, ValidationError) as err:
            logger.warning("Failed to validate structured JSON from llama.cpp: %s. Raw was: %s", err, raw[:200])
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
            prompt = (
                f"Draft a concise, factual answer to this application question based STRICTLY on the candidate profile:\n"
                f"Question: {q}\n\n"
                f"Candidate Profile: {json.dumps(candidate_profile, default=str)}\n\n"
                f"RULE: Never invent past companies, degrees, dates, skills, or achievements. If unknown, state clearly that it is not specified."
            )
            ans = await self.generate(prompt)
            answers[q] = ans.strip()
        return answers
