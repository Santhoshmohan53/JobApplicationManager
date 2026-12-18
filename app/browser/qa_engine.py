"""
Smart screening Q&A engine and human-like browser interaction helpers.
Combines pattern-based screening question resolution (inspired by
multi-platform-job-apply-bot and Auto_job_applier_linkedIn) with
randomized typing/click delays to avoid bot-detection heuristics.
"""
import asyncio
import random
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.logging_config import logger


async def human_pause(min_sec: float = 0.08, max_sec: float = 0.2) -> None:
    """Brief pause for UI event settlement."""
    await asyncio.sleep(random.uniform(min_sec, max_sec))


async def human_type(locator: Any, text: str) -> None:
    """Deterministically fill text input using Playwright's native fill()."""
    value = str(text or "").strip()
    if not value:
        return
    await locator.fill(value)


class ScreeningQAEngine:
    """Resolves job application screening questions from candidate profile and drafted answers."""

    def __init__(
        self,
        candidate: Dict[str, Any],
        drafted_answers: Optional[List[Dict[str, str]]] = None,
        cover_letter: Optional[str] = None,
    ):
        self.candidate = candidate or {}
        self.drafted_answers = drafted_answers or []
        self.cover_letter = (cover_letter or "").strip()

    def resolve_answer(self, question: str, input_type: str = "text") -> Optional[str]:
        """Return the best grounded answer for a screening question label, or None if unknown."""
        q = re.sub(r"\s+", " ", (question or "")).strip().lower()
        if not q:
            return None

        # 1. Check LLM-drafted answers for this specific job first
        for item in self.drafted_answers:
            dq = (item.get("question") or "").strip().lower()
            da = (item.get("answer") or "").strip()
            if dq and da and (dq in q or q in dq or self._token_overlap(q, dq) >= 0.6):
                return da

        # 2. Contact / identity fields
        if any(k in q for k in ("first name", "given name")):
            name = (self.candidate.get("name") or "").strip()
            return name.split()[0] if name else None
        if any(k in q for k in ("last name", "family name", "surname")):
            parts = (self.candidate.get("name") or "").strip().split()
            return parts[-1] if len(parts) > 1 else (parts[0] if parts else None)
        if any(k in q for k in ("full name", "your name", "candidate name")):
            return self.candidate.get("name")
        if "email" in q:
            return self.candidate.get("email")
        if any(k in q for k in ("phone", "mobile", "contact number", "telephone")):
            return self.candidate.get("phone")
        if any(k in q for k in ("city", "location", "current location", "address", "reside")):
            return (self.candidate.get("location") or "").strip() or None

        # 3. Notice period / availability (never guess when unset)
        if any(k in q for k in ("notice period", "how soon", "when can you start", "availability", "join")):
            val = self.candidate.get("notice_period")
            if not val or not str(val).strip():
                return None
            val_str = str(val).strip()
            if input_type == "number":
                if any(w in val_str.lower() for w in ("immediate", "asap", "now")):
                    return "0"
                m = re.search(r"\d+", val_str)
                return m.group(0) if m else None
            return val_str

        # 4. Salary / compensation (distinguish last drawn / current from expected; never guess)
        if any(k in q for k in ("current salary", "last drawn", "last salary", "present salary", "previous salary", "current ctc", "current package")):
            val = self.candidate.get("last_drawn_salary")
            if not val or not str(val).strip():
                return None
            if input_type == "number":
                m = re.search(r"\d+", str(val).replace(",", ""))
                return m.group(0) if m else None
            return str(val).strip()
        if any(k in q for k in ("salary", "compensation", "ctc", "pay", "remuneration")):
            val = self.candidate.get("salary_expectations")
            if not val or not str(val).strip():
                return None
            if input_type == "number":
                m = re.search(r"\d+", str(val).replace(",", ""))
                return m.group(0) if m else None
            return str(val).strip()

        # 5. Experience (years) (never guess when unset)
        if any(k in q for k in ("years of experience", "how many years", "experience in", "total experience")):
            years = self.candidate.get("experience_years")
            if years is None:
                years = self.candidate.get("years_experience")
            if years is None or not str(years).strip():
                return None
            m = re.search(r"\d+", str(years))
            return m.group(0) if m else None

        # 6. Work authorization / sponsorship / relocation / education (grounded only)
        if any(k in q for k in ("visa sponsorship", "require sponsorship", "need sponsorship", "sponsorship")):
            sponsorship = self.candidate.get("requires_sponsorship")
            if isinstance(sponsorship, bool):
                return "Yes" if sponsorship else "No"
            if isinstance(sponsorship, str) and sponsorship.strip().lower() in ("yes", "no"):
                return sponsorship.strip().capitalize()
            return None
        if any(k in q for k in ("authorized to work", "legally authorized", "eligible to work", "right to work")):
            auth = self.candidate.get("work_authorization")
            if not auth or not str(auth).strip():
                return None
            auth_low = str(auth).strip().lower()
            if any(neg in auth_low for neg in ("unverified", "unknown")):
                return None
            if any(neg in auth_low for neg in ("expired", "grace period", "requires employer sponsorship", "not authorized")):
                return "No"
            if auth_low in ("yes", "no"):
                return auth_low.capitalize()
            return "Yes"
        if any(k in q for k in ("relocate", "willing to relocate", "commute", "comfortable commuting", "on-site", "onsite")):
            pref = self.candidate.get("willing_to_relocate")
            if isinstance(pref, bool):
                return "Yes" if pref else "No"
            if isinstance(pref, str) and pref.strip().lower() in ("yes", "no"):
                return pref.strip().capitalize()
            return None
        if any(k in q for k in ("bachelor", "degree", "diploma", "high school", "education")):
            edu = self.candidate.get("education")
            if isinstance(edu, list) and len(edu) > 0:
                return "Yes"
            if isinstance(edu, str) and edu.strip():
                return "Yes"
            return None
        if any(k in q for k in ("english", "proficiency")):
            langs = self.candidate.get("languages")
            if isinstance(langs, list) and any("english" in str(l).lower() for l in langs):
                return "Fluent"
            if isinstance(langs, str) and "english" in langs.lower():
                return "Fluent"
            return None

        # 7. Cover letter / summary
        if any(k in q for k in ("cover letter", "why do you want", "additional information", "summary")):
            return self.cover_letter[:1000] if self.cover_letter else None

        return None

    @staticmethod
    def _token_overlap(a: str, b: str) -> float:
        ta = set(re.findall(r"[a-z0-9]+", a))
        tb = set(re.findall(r"[a-z0-9]+", b))
        if not ta or not tb:
            return 0.0
        return len(ta & tb) / min(len(ta), len(tb))

    async def fill_container_fields(
        self,
        container: Any,
        resume_path: Optional[str] = None,
    ) -> int:
        """Fill visible inputs, textareas, selects, radios, and file inputs inside a form/modal."""
        filled = 0

        # Resume upload
        if resume_path and Path(resume_path).exists():
            file_inputs = container.locator("input[type='file']")
            for i in range(await file_inputs.count()):
                try:
                    await file_inputs.nth(i).set_input_files(str(Path(resume_path).resolve()))
                    filled += 1
                    await human_pause(0.1, 0.2)
                except Exception as exc:
                    logger.debug("File upload skipped: %s", exc)

        # Text / number / email / tel inputs and textareas
        text_fields = container.locator(
            "input[type='text'], input[type='number'], input[type='tel'], input[type='email'], input:not([type]), textarea"
        )
        for i in range(await text_fields.count()):
            field = text_fields.nth(i)
            try:
                if not await field.is_visible() or not await field.is_enabled():
                    continue
                current = (await field.input_value()).strip()
                if current:
                    continue
                label = await self._extract_field_label(container, field)
                itype = (await field.get_attribute("type")) or "text"
                answer = self.resolve_answer(label, input_type=itype.lower())
                if answer:
                    await human_type(field, answer)
                    filled += 1
                    await human_pause(0.05, 0.15)
            except Exception as exc:
                logger.debug("Text field fill skipped: %s", exc)

        # Select dropdowns
        selects = container.locator("select")
        for i in range(await selects.count()):
            sel = selects.nth(i)
            try:
                if not await sel.is_visible() or not await sel.is_enabled():
                    continue
                label = await self._extract_field_label(container, sel)
                answer = self.resolve_answer(label, input_type="select")
                if not answer:
                    continue
                options = sel.locator("option")
                opt_count = await options.count()
                best_val: Optional[str] = None
                ans_low = answer.lower()
                for j in range(opt_count):
                    opt_text = (await options.nth(j).inner_text()).strip()
                    opt_val = await options.nth(j).get_attribute("value")
                    if not opt_val or "select" in opt_text.lower():
                        continue
                    if ans_low == opt_text.lower() or ans_low in opt_text.lower():
                        best_val = opt_val
                        break
                if best_val:
                    await sel.select_option(value=best_val)
                    filled += 1
                    await human_pause(0.05, 0.15)
            except Exception as exc:
                logger.debug("Select fill skipped: %s", exc)

        # Radio fieldsets
        fieldsets = container.locator("fieldset")
        for i in range(await fieldsets.count()):
            fs = fieldsets.nth(i)
            try:
                if not await fs.is_visible():
                    continue
                checked = fs.locator("input[type='radio']:checked")
                if await checked.count() > 0:
                    continue
                legend = ""
                leg_loc = fs.locator("legend, span, label").first
                if await leg_loc.count() > 0:
                    legend = (await leg_loc.inner_text()).strip()
                answer = self.resolve_answer(legend, input_type="radio")
                if not answer:
                    continue
                ans_low = answer.lower()
                radios = fs.locator("label")
                for j in range(await radios.count()):
                    rlabel = (await radios.nth(j).inner_text()).strip().lower()
                    if ans_low == rlabel or ans_low in rlabel:
                        await radios.nth(j).click()
                        filled += 1
                        await human_pause(0.05, 0.15)
                        break
            except Exception as exc:
                logger.debug("Radio fieldset fill skipped: %s", exc)

        return filled

    async def _extract_field_label(self, container: Any, field: Any) -> str:
        """Best-effort label extraction from <label for=...>, aria-label, or placeholder."""
        parts: List[str] = []
        for attr in ("aria-label", "placeholder", "name", "id"):
            val = await field.get_attribute(attr)
            if val:
                parts.append(val)
        fid = await field.get_attribute("id")
        if fid:
            lbl = container.locator(f"label[for='{fid}']").first
            if await lbl.count() > 0:
                parts.insert(0, await lbl.inner_text())
        return " | ".join(parts)
