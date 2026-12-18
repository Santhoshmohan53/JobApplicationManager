"""
High-Performance llama.cpp AI Provider implementing AIProviderBase.
Directly interfaces with bare-metal llama-server via OpenAI-compatible endpoints (:8089).
Features:
- Thinking-mode suppression (chat_template_kwargs.enable_thinking=False) for low-latency JSON/text
- Native response_format={"type": "json_object"} for structured outputs
- Bounded LRU response cache to eliminate redundant inference
- Batched screening-question drafting in a single inference call
"""
from collections import OrderedDict
import hashlib
import json
import asyncio
from typing import Any, Dict, List, Optional, Type
import httpx
import re
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.config import settings
from app.ai.provider_base import AIProviderBase
from app.ai.prompts import templates
from app.core.logging_config import logger


class ExtractedRequirementsSchema(BaseModel):
    skills: List[str] = Field(default_factory=list)
    required_experience_years: Optional[float] = None
    experience_requirement_status: str = "NONE_STATED"  # EXPLICIT | NONE_STATED | AMBIGUOUS | EXTRACTION_FAILED
    required_education: Optional[str] = None
    industry: Optional[str] = None
    work_mode: Optional[str] = None
    eligibility_constraints: List[str] = Field(default_factory=list)

    @field_validator("skills", "eligibility_constraints", mode="before")
    @classmethod
    def _coerce_list(cls, v: Any) -> List[str]:
        if v is None:
            return []
        if isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()]
        if isinstance(v, str):
            return [s.strip() for s in re.split(r"[,;\n]+", v) if s.strip()]
        return [str(v).strip()]

    @field_validator("required_experience_years", mode="before")
    @classmethod
    def _coerce_years(cls, v: Any) -> Optional[float]:
        if v is None or isinstance(v, (int, float)):
            return float(v) if v is not None else None
        m = re.search(r"\d+(?:\.\d+)?", str(v))
        return float(m.group(0)) if m else None


class JobMatchSchema(BaseModel):
    match_score: int = Field(ge=0, le=100)
    matching_skills: List[str] = Field(default_factory=list)
    missing_skills: List[str] = Field(default_factory=list)
    summary: str = ""


class BatchedAnswersSchema(BaseModel):
    answers: Dict[str, str] = Field(default_factory=dict)


class LlamaCppProvider(AIProviderBase):
    _cache: "OrderedDict[str, Any]" = OrderedDict()
    _cache_max_size: int = 512

    def __init__(self, base_url: Optional[str] = None, model: Optional[str] = None):
        self.base_url = (base_url or getattr(settings, "LLAMACPP_BASE_URL", "http://127.0.0.1:8089/v1")).rstrip("/")
        self.model = model or getattr(settings, "LLAMACPP_MODEL", "minicpm-v4.6")
        self.timeout = settings.AI_TIMEOUT_SECONDS
        self.max_retries = settings.AI_MAX_RETRIES

    @classmethod
    def clear_cache(cls) -> None:
        cls._cache.clear()

    @classmethod
    def _cache_get(cls, key: str) -> Optional[Any]:
        if key in cls._cache:
            cls._cache.move_to_end(key)
            return cls._cache[key]
        return None

    @classmethod
    def _cache_set(cls, key: str, value: Any) -> None:
        cls._cache[key] = value
        cls._cache.move_to_end(key)
        while len(cls._cache) > cls._cache_max_size:
            cls._cache.popitem(last=False)

    def _make_cache_key(self, kind: str, *parts: Any) -> str:
        raw = json.dumps([self.model, kind, *parts], sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _compact_candidate(candidate_profile: Dict[str, Any]) -> Dict[str, Any]:
        """Keep only grounded, high-signal fields to minimize prompt tokens."""
        return {
            "name": candidate_profile.get("name"),
            "location": candidate_profile.get("location"),
            "total_experience_years": candidate_profile.get("total_experience_years"),
            "notice_period": candidate_profile.get("notice_period"),
            "salary_expectations": candidate_profile.get("salary_expectations"),
            "work_authorization": candidate_profile.get("work_authorization"),
            "education": candidate_profile.get("education") or [],
            "certifications": candidate_profile.get("certifications") or [],
            "skills": (candidate_profile.get("skills") or [])[:20],
            "preferred_titles": (candidate_profile.get("preferred_titles") or [])[:5],
            "experience_summary": str(candidate_profile.get("summary") or candidate_profile.get("raw_text") or "")[:700],
        }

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
                        "available_models": models,
                    }
                return {"status": "degraded", "code": res.status_code, "configured_model": self.model}
        except Exception as e:
            return {"status": "offline", "error": str(e), "configured_model": self.model}

    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 384,
        json_mode: bool = False,
        use_cache: bool = True,
    ) -> str:
        """Execute text generation against /v1/chat/completions."""
        cache_key = self._make_cache_key("generate", system_prompt or "", prompt, temperature, max_tokens, json_mode)
        if use_cache:
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached

        url = f"{self.base_url}/chat/completions"
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        delay = 0.5
        for attempt in range(1, self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(url, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        choice = data.get("choices", [{}])[0].get("message", {})
                        content = choice.get("content") or choice.get("reasoning_content") or ""
                        if "</think>" in content:
                            parts = content.split("</think>")
                            if len(parts) > 1 and parts[1].strip():
                                content = parts[1].strip()
                            else:
                                content = content.replace("<think>", "").replace("</think>", "").strip()
                        result = content.strip()
                        if use_cache and result:
                            self._cache_set(cache_key, result)
                        return result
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

    async def generate_structured(
        self,
        prompt: str,
        schema: Type[BaseModel],
        system_prompt: Optional[str] = None,
        max_tokens: int = 512,
        use_cache: bool = True,
    ) -> BaseModel:
        """Request structured JSON and parse into the provided Pydantic schema."""
        cache_key = self._make_cache_key("structured", schema.__name__, system_prompt or "", prompt)
        if use_cache:
            cached = self._cache_get(cache_key)
            if cached is not None:
                return schema.model_validate(cached)

        field_spec = {
            name: (str(info.annotation.__name__) if hasattr(info.annotation, "__name__") else str(info.annotation))
            for name, info in schema.model_fields.items()
        }
        json_prompt = (
            f"{prompt}\n\n"
            f"Reply with ONLY a single flat JSON object with these exact top-level keys:\n"
            f"{json.dumps(field_spec)}"
        )
        sys_p = ((system_prompt or "") + "\nOutput raw valid JSON only. No markdown or commentary.").strip()

        raw = await self.generate(
            json_prompt,
            system_prompt=sys_p,
            temperature=0.1,
            max_tokens=max_tokens,
            json_mode=True,
            use_cache=use_cache,
        )
        cleaned = raw.strip()
        if "```json" in cleaned:
            cleaned = cleaned.split("```json")[1].split("```")[0].strip()
        elif "```" in cleaned:
            cleaned = cleaned.split("```")[1].split("```")[0].strip()

        if "{" in cleaned and "}" in cleaned:
            start = cleaned.find("{")
            end = cleaned.rfind("}") + 1
            cleaned = cleaned[start:end]

        try:
            parsed_json = json.loads(cleaned)
            if (
                isinstance(parsed_json, dict)
                and "properties" in parsed_json
                and "properties" not in schema.model_fields
                and isinstance(parsed_json["properties"], dict)
            ):
                parsed_json = parsed_json["properties"]
            validated = schema.model_validate(parsed_json)
            if use_cache:
                self._cache_set(cache_key, validated.model_dump())
            return validated
        except (json.JSONDecodeError, ValidationError) as err:
            logger.warning("Failed to validate structured JSON from llama.cpp: %s. Raw was: %s", err, raw[:200])
            raise ValueError(f"Failed to produce valid structured response matching {schema.__name__}: {err}")

    async def evaluate_job_match(self, candidate_profile: Dict[str, Any], job_details: Dict[str, Any]) -> Dict[str, Any]:
        """Evaluate candidate match against job requirements using structured JSON."""
        compact_cand = self._compact_candidate(candidate_profile)
        compact_job = {
            "title": job_details.get("title"),
            "company": job_details.get("company"),
            "location": job_details.get("location"),
            "description": str(job_details.get("description") or job_details.get("description_raw") or "")[:1200],
        }
        prompt = (
            f"Score candidate-job fit (0-100) and list matching_skills and missing_skills.\n"
            f"Candidate: {json.dumps(compact_cand, default=str)}\n"
            f"Job: {json.dumps(compact_job, default=str)}"
        )
        sys_p = "Objective hiring analyst. Never invent qualifications not present in the candidate profile."
        try:
            res = await self.generate_structured(prompt, JobMatchSchema, system_prompt=sys_p, max_tokens=384)
            return {"status": "success", "analysis": res.model_dump()}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    @staticmethod
    def _extract_deterministic_facts(job_description: str) -> Dict[str, Any]:
        """Extract experience years/status and education/certifications across the FULL description."""
        text = job_description or ""
        # Match patterns like "Minimum 12-15 years", "8+ years of experience", "5 years"
        yr_matches = re.findall(
            r"(?:minimum|at\s+least|min\.?)?\s*(\d{1,2})\s*(?:[-–to]+\s*\d{1,2})?\s*\+?\s*years?(?:\s+of)?\s+(?:[a-z]+\s+){0,4}(?:experience|procurement|contract|sourcing|purchasing|supply)",
            text,
            re.IGNORECASE,
        )
        if not yr_matches:
            yr_matches = re.findall(r"(\d{1,2})\s*(?:[-–to]+\s*\d{1,2})?\s*\+?\s*years?\s+of\s+experience", text, re.IGNORECASE)

        if yr_matches:
            years_val: Optional[float] = float(min(int(y) for y in yr_matches))
            exp_status = "EXPLICIT"
        elif re.search(r"\b(?:substantial|extensive|proven|significant|seasoned)\s+(?:experience|track\s+record)\b", text, re.IGNORECASE):
            years_val = None
            exp_status = "AMBIGUOUS"
        else:
            years_val = None
            exp_status = "NONE_STATED"

        # Distinguish general vs domain-specific experience
        spec_domain = None
        spec_years: Optional[float] = None
        spec_match = re.search(
            r"(?:minimum|at\s+least|min\.?)?\s*(\d{1,2})\s*(?:[-–to]+\s*\d{1,2})?\s*\+?\s*years?(?:\s+of)?\s+(?:relevant\s+)?(?:experience\s+in\s+)([^\n.;,]{3,60})",
            text,
            re.IGNORECASE,
        )
        if spec_match:
            raw_dom = spec_match.group(2).strip()
            dom_low = raw_dom.lower()
            # Ignore generic procurement/contracts phrasing or "preferably ..."
            if not re.search(r"\bpreferabl|\bdesired\b|\boptional\b", text[max(0, spec_match.start() - 20):spec_match.end()], re.IGNORECASE):
                for domain_kw in ("electronic components", "food commodity", "food commodities", "construction", "real estate", "fit-out", "fit out", "civil", "mep", "aviation"):
                    if domain_kw in dom_low:
                        spec_years = float(spec_match.group(1))
                        spec_domain = domain_kw
                        break

        edu_matches = re.findall(
            r"(?:bachelor'?s?|master'?s?|mba|phd|degree)\s+(?:degree\s+)?(?:or\s+above\s+)?in\s+[^\n.;]{3,80}",
            text,
            re.IGNORECASE,
        )
        general_edu = re.search(r"\b(?:bachelor'?s?|master'?s?)\s+degree\b", text, re.IGNORECASE)
        req_edu_str = edu_matches[0].strip() if edu_matches else (general_edu.group(0).strip() if general_edu else None)
        if edu_matches:
            edu_type = "NAMED_DISCIPLINE"
        elif general_edu:
            edu_type = "GENERAL_DEGREE"
        else:
            edu_type = "NONE_STATED"

        # Classify certifications: A. mandatory personal, B. preferred personal, C. departmental compliance standards
        mandatory_certs: List[str] = []
        preferred_certs: List[str] = []
        compliance_standards: List[str] = []
        for cert in ("CIPS", "MCIPS", "FCCM", "PMP", "CPSM", "CFA", "CPA", "EcoVadis", "ICV", "ISO"):
            for m in re.finditer(rf"\b{cert}\b", text, re.IGNORECASE):
                line_start = text.rfind("\n", 0, m.start()) + 1
                line_end = text.find("\n", m.end())
                if line_end == -1:
                    line_end = len(text)
                ctx = text[max(line_start, m.start() - 120):min(line_end, m.end() + 120)].lower()
                if any(w in ctx for w in ("standard", "standards", "compliance", "policy", "policies", "including but not limited to", "ecovadis", "icv", "iso")):
                    if cert not in compliance_standards:
                        compliance_standards.append(cert)
                elif any(w in ctx for w in ("prefer", "advantage", "plus", "desirable", "nice to have", "working towards")):
                    if cert not in preferred_certs and cert not in ("EcoVadis", "ICV", "ISO"):
                        preferred_certs.append(cert)
                else:
                    if cert not in mandatory_certs and cert not in ("EcoVadis", "ICV", "ISO"):
                        mandatory_certs.append(cert)

        unclear_reqs: List[str] = []
        if exp_status == "AMBIGUOUS":
            unclear_reqs.append("Ambiguous experience requirement (qualitative wording without explicit years)")

        return {
            "required_experience_years": years_val,
            "experience_requirement_status": exp_status,
            "specialized_experience_years": spec_years,
            "specialized_experience_domain": spec_domain,
            "required_education": req_edu_str,
            "education_requirement_type": edu_type,
            "mandatory_certifications": mandatory_certs,
            "preferred_certifications": preferred_certs,
            "compliance_standards": compliance_standards,
            "unclear_requirements": unclear_reqs,
        }

    async def extract_job_requirements(self, job_description: str) -> Dict[str, Any]:
        """Extract structured technical skills and requirements using full-text deterministic facts + LLM."""
        det_facts = self._extract_deterministic_facts(job_description)
        # Focus LLM context on skills/requirements (use tail+head if long so requirements aren't truncated)
        if len(job_description) > 2400:
            snippet = job_description[:1000] + "\n...\n" + job_description[-1400:]
        else:
            snippet = job_description

        prompt = (
            f"Extract specific technical/domain skills (NOT job titles), industry, work_mode, "
            f"and eligibility_constraints from this job description:\n\n{snippet}"
        )
        sys_p = "Extract only factual requirements stated in the text. Do not hallucinate."
        try:
            res = await self.generate_structured(prompt, ExtractedRequirementsSchema, system_prompt=sys_p, max_tokens=384)
            data = res.model_dump()
            # Prefer deterministic full-text extraction for years/education/certs so truncation never drops them
            if det_facts["required_experience_years"] is not None:
                data["required_experience_years"] = det_facts["required_experience_years"]
                data["experience_requirement_status"] = "EXPLICIT"
            elif data.get("required_experience_years") is not None:
                data["experience_requirement_status"] = "EXPLICIT"
            else:
                data["experience_requirement_status"] = det_facts["experience_requirement_status"]

            if det_facts["required_education"]:
                data["required_education"] = det_facts["required_education"]
            data["education_requirement_type"] = det_facts.get("education_requirement_type", "NONE_STATED")
            data["specialized_experience_years"] = det_facts.get("specialized_experience_years")
            data["specialized_experience_domain"] = det_facts.get("specialized_experience_domain")
            data["mandatory_certifications"] = det_facts.get("mandatory_certifications", [])
            data["preferred_certifications"] = det_facts.get("preferred_certifications", [])
            data["compliance_standards"] = det_facts.get("compliance_standards", [])
            data["unclear_requirements"] = det_facts.get("unclear_requirements", [])
            # Remove employer compliance standards from personal eligibility_constraints
            comp_low = {s.lower() for s in data["compliance_standards"]}
            data["eligibility_constraints"] = [
                c for c in (data.get("eligibility_constraints") or [])
                if c.strip().lower() not in comp_low
            ]
            if det_facts["mandatory_certifications"]:
                existing = set(data["eligibility_constraints"])
                for c in det_facts["mandatory_certifications"]:
                    if c not in existing:
                        data["eligibility_constraints"].append(c)
            return {"status": "success", "requirements": data}
        except Exception as e:
            return {"status": "error", "error": str(e), "deterministic_fallback": det_facts}

    @staticmethod
    def validate_screening_answer(
        question: str, answer: str, candidate_profile: Dict[str, Any]
    ) -> Dict[str, str]:
        """
        Validate a drafted screening answer against candidate facts and anti-placeholder rules.
        Returns {"status": "VERIFIED"|"VERIFIED_WITH_CAVEAT"|"NEEDS_USER_INPUT"|"UNSUPPORTED", "reason": str}.
        """
        ans = (answer or "").strip()
        low = ans.lower()
        placeholders = (
            "fact-based draft aligned with candidate profile",
            "fact-based draft aligned with master profile",
            "placeholder",
        )
        if not ans or len(ans) < 15 or any(p in low for p in placeholders) or "i can assume" in low:
            return {"status": "UNSUPPORTED", "reason": "Empty, speculative, or generic placeholder answer"}
        if "needs_user_input:" in low or "not specified in" in low or "requires confirmation" in low:
            return {"status": "NEEDS_USER_INPUT", "reason": ans}
        # Reject fabricated MCIPS when candidate only has CIPS Level 4 pursuing
        certs_str = " ".join(str(c).lower() for c in (candidate_profile.get("certifications") or []))
        if "mcips" in low and "mcips" not in certs_str:
            return {"status": "UNSUPPORTED", "reason": "Fabricated MCIPS claim not in candidate certifications"}
        # Check third-person or second-person phrasing
        if any(tp in low for tp in ("the candidate", "candidate's", "applicant has", "your experience", "your detailed", "your certifications")):
            return {"status": "VERIFIED_WITH_CAVEAT", "reason": "Non-first-person phrasing ('candidate'/'your')"}
        return {"status": "VERIFIED", "reason": "Grounded first-person answer"}

    async def draft_cover_letter_body(
        self,
        candidate_profile: Dict[str, Any],
        job_details: Dict[str, Any],
    ) -> str:
        """
        Generate 3 vacancy-specific, first-person cover letter body paragraphs grounded in candidate_profile.
        Raises ValueError if generation fails or produces generic/unsupported output.
        """
        compact_cand = self._compact_candidate(candidate_profile)
        title = job_details.get("title", "Position")
        company = job_details.get("company", "the organization")
        desc = str(job_details.get("description") or job_details.get("description_raw") or "")[:1500]
        prompt = (
            f"Write ONLY 3 concise, professional cover letter body paragraphs (no header, no date, no 'Dear...', no 'Sincerely') "
            f"in first person ('I', 'my') for the role '{title}' at '{company}'.\n"
            f"Vacancy details:\n{desc}\n\n"
            f"Verified candidate profile:\n{json.dumps(compact_cand, default=str)}\n\n"
            f"STRICT RULES:\n"
            f"1. Open with a role-relevant procurement/commercial hook tailored to {company} and {title}.\n"
            f"2. Highlight 2-3 verified strengths from the candidate profile that directly connect to this vacancy's domain and responsibilities.\n"
            f"3. Do NOT lead with Python/SQL/Data Analysis unless the role specifically asks for data analytics.\n"
            f"4. If mentioning CIPS, state 'CIPS Level 4 (Pursuing)' — NEVER claim MCIPS or completed CIPS.\n"
            f"5. NEVER invent achievements, percentages, contract values, employers, or degrees not in the profile.\n"
            f"6. Separate the 3 paragraphs with blank lines."
        )
        sys_p = "Senior executive career writer. Strictly factual, first-person, tailored to the vacancy."
        raw = await self.generate(
            prompt,
            system_prompt=sys_p,
            temperature=0.2,
            max_tokens=480,
            json_mode=False,
            use_cache=True,
        )
        body = (raw or "").strip()
        if not body or len(body) < 120:
            raise ValueError("Cover letter generation returned empty or too-short body")
        certs_str = " ".join(str(c).lower() for c in (candidate_profile.get("certifications") or []))
        if "mcips" in body.lower() and "mcips" not in certs_str:
            raise ValueError("Cover letter validation failed: fabricated MCIPS")
        return body

    async def draft_application_answers(
        self,
        questions: List[str],
        candidate_profile: Dict[str, Any],
        job_details: Dict[str, Any],
    ) -> Dict[str, str]:
        """Draft fact-based first-person answers to all screening questions in a batched call with missing-key retry."""
        if not questions:
            return {}

        compact_cand = self._compact_candidate(candidate_profile)
        compact_job = {
            "title": job_details.get("title"),
            "company": job_details.get("company"),
            "location": job_details.get("location"),
            "description_excerpt": str(job_details.get("description") or "")[:600],
        }
        indexed_qs = {f"q{i}": q for i, q in enumerate(questions)}
        example_keys = ", ".join(f'"{k}": "1-2 sentence first-person answer"' for k in indexed_qs)
        prompt = (
            f"Draft concise, factual, FIRST-PERSON ('I', 'my') answers (1-2 sentences each) for EVERY numbered question.\n"
            f"Questions: {json.dumps(indexed_qs)}\n"
            f"Candidate: {json.dumps(compact_cand, default=str)}\n"
            f"Job: {json.dumps(compact_job, default=str)}\n"
            f"RULES:\n"
            f"- Always write in first person ('I have...', 'My experience...'), NEVER 'The candidate...'.\n"
            f"- Never invent past companies, degrees, dates, skills, or salary figures.\n"
            f"- If a question asks for missing info (e.g. notice_period, salary_expectations, work_authorization when null), reply 'NEEDS_USER_INPUT: <missing field>'.\n"
            f"- You MUST include every key {{{', '.join(indexed_qs.keys())}}} in the JSON output.\n"
            f"Reply with ONLY a JSON object with keys {{{example_keys}}}."
        )
        sys_p = "Factual career assistant. Output raw valid JSON only with all requested keys."

        def _parse_json_obj(raw_txt: str) -> Dict[str, Any]:
            cleaned = (raw_txt or "").strip()
            if "```json" in cleaned:
                cleaned = cleaned.split("```json")[1].split("```")[0].strip()
            elif "```" in cleaned:
                cleaned = cleaned.split("```")[1].split("```")[0].strip()
            if "{" in cleaned and "}" in cleaned:
                cleaned = cleaned[cleaned.find("{"):cleaned.rfind("}") + 1]
            obj = json.loads(cleaned)
            if isinstance(obj, dict) and "answers" in obj and isinstance(obj["answers"], dict):
                obj = obj["answers"]
            return obj if isinstance(obj, dict) else {}

        parsed: Dict[str, Any] = {}
        try:
            raw = await self.generate(
                prompt,
                system_prompt=sys_p,
                temperature=0.1,
                max_tokens=512,
                json_mode=True,
                use_cache=True,
            )
            parsed = _parse_json_obj(raw)
        except Exception as e:
            logger.warning("Batched draft_application_answers initial call failed: %s", e)

        out: Dict[str, str] = {}
        missing_indices: List[int] = []
        for i, q in enumerate(questions):
            key = f"q{i}"
            ans = parsed.get(key) or parsed.get(q) or parsed.get(str(i))
            ans_str = str(ans).strip() if ans else ""
            val = self.validate_screening_answer(q, ans_str, candidate_profile)
            if val["status"] in ("VERIFIED", "VERIFIED_WITH_CAVEAT", "NEEDS_USER_INPUT"):
                out[q] = ans_str
            else:
                missing_indices.append(i)

        # Single targeted retry for any missing/invalid question(s)
        for i in missing_indices:
            q = questions[i]
            retry_prompt = (
                f"Answer this single job screening question in 1-2 concise FIRST-PERSON ('I', 'my') sentences "
                f"based strictly on the candidate profile.\n"
                f"Question: {q}\n"
                f"Role: {compact_job['title']} at {compact_job['company']}\n"
                f"Candidate: {json.dumps(compact_cand, default=str)}\n"
                f"If required info (salary, notice period, visa) is null, reply 'NEEDS_USER_INPUT: <missing field>'.\n"
                f"Output ONLY the answer text."
            )
            try:
                retry_raw = await self.generate(
                    retry_prompt,
                    system_prompt="Factual career assistant. First-person ('I') only. No placeholders.",
                    temperature=0.1,
                    max_tokens=180,
                    json_mode=False,
                    use_cache=True,
                )
                retry_ans = (retry_raw or "").strip().strip('"')
                val = self.validate_screening_answer(q, retry_ans, candidate_profile)
                if val["status"] != "UNSUPPORTED":
                    out[q] = retry_ans
                else:
                    logger.error("Retry for screening question %d failed validation: %s", i, val["reason"])
                    out[q] = f"NEEDS_USER_INPUT: Unable to draft verified answer for '{q}'."
            except Exception as e:
                logger.error("Retry for screening question %d errored: %s", i, e)
                out[q] = f"NEEDS_USER_INPUT: Generation failed ({e})."

        return out
