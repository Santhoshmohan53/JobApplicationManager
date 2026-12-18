"""
Document generator for tailored CV copies, ATS PDFs, and drafter-reviewer cover letters.
Never overwrites original candidate CVs.
"""
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
from docx import Document
from docx.shared import Pt

from app.ai.prompts import templates
from app.ai.provider_base import AIProviderBase
from app.config import settings
from app.core.logging_config import logger
from app.documents.cv_tailor import _prioritize_skills, render_ats_cv_html, render_html_to_pdf
from app.documents.fact_verifier import verify_generated_claims, verify_pdf_ats


def _safe_slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text or "Company").strip("_") or "Company"


def _strip_salutation_and_signoff(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines()]
    while lines and (not lines[0] or re.match(r"^(?:dear|hello|hi)\b.*[,:]$", lines[0], re.IGNORECASE)):
        lines.pop(0)
    while lines and (not lines[-1] or re.match(r"^(?:sincerely|regards|best\s+regards|yours\s+truly)[,.]?$", lines[-1], re.IGNORECASE)):
        lines.pop()
    return "\n".join(lines).strip()


def _deterministic_cover_letter_paragraphs(candidate_profile: Dict[str, Any], job_details: Dict[str, Any]) -> List[str]:
    comp = job_details.get("company", "Hiring Team")
    title = job_details.get("title", "Position")
    paragraphs = [
        (
            f"I am writing to express my interest in the {title} position at {comp}. "
            "With verified experience aligned to your operational requirements, I am ready to contribute immediately."
        )
    ]
    skills = candidate_profile.get("skills", [])
    if skills:
        job_text = f"{title} {job_details.get('description') or ''}".lower()
        # Prioritize skills relevant to the vacancy text rather than arbitrary alphabetical order
        ranked_skills = sorted(
            skills,
            key=lambda s: (
                0 if str(s).lower() in job_text else 1,
                str(s).lower() in ("python", "sql", "data analysis"),
                str(s).lower(),
            ),
        )
        top_skills = ", ".join(ranked_skills[:6])
        paragraphs.append(
            f"Across my career, I have delivered results in key areas including {top_skills}, "
            "directly supporting the core objectives outlined for this role."
        )
    paragraphs.append(
        f"Thank you for your time and consideration. I welcome the opportunity to discuss how my background "
        f"can support the continued success of {comp}."
    )
    return paragraphs


class DocumentGenerator:
    @staticmethod
    def generate_cover_letter(
        candidate_profile: Dict[str, Any],
        job_details: Dict[str, Any],
        output_filename: Optional[str] = None,
        custom_body: Optional[str] = None,
        body_paragraphs: Optional[List[str]] = None,
    ) -> Path:
        """
        Generate a professional cover letter DOCX based strictly on candidate facts and target job details.
        Uses LLM-generated vacancy-specific custom_body when provided; otherwise selects role-relevant skills.
        """
        doc = Document()

        style = doc.styles["Normal"]
        font = style.font
        font.name = "Calibri"
        font.size = Pt(11)

        name_p = doc.add_paragraph()
        name_run = name_p.add_run(candidate_profile.get("name", "Applicant"))
        name_run.bold = True
        name_run.font.size = Pt(16)

        contact_p = doc.add_paragraph()
        contact_parts = [
            candidate_profile.get("email", ""),
            candidate_profile.get("phone", ""),
            candidate_profile.get("location", ""),
        ]
        contact_p.add_run(" | ".join([p for p in contact_parts if p]))

        doc.add_paragraph()
        today = datetime.now(timezone.utc).strftime("%B %d, %Y")
        doc.add_paragraph(today)

        # Recipient & Subject
        comp = job_details.get("company", "Hiring Team")
        rec_p = doc.add_paragraph()
        rec_p.add_run(f"Hiring Manager\n{comp}")
        title = job_details.get("title", "Position")
        subj_p = doc.add_paragraph()
        subj_run = subj_p.add_run(f"Re: Application for {title}")
        subj_run.bold = True

        doc.add_paragraph("Dear Hiring Manager,")

        if body_paragraphs:
            paragraphs = body_paragraphs
        elif custom_body and custom_body.strip():
            paragraphs = [p.strip() for p in custom_body.strip().split("\n\n") if p.strip()]
        else:
            paragraphs = _deterministic_cover_letter_paragraphs(candidate_profile, job_details)
        for para in paragraphs:
            if para.strip():
                doc.add_paragraph(para.strip())

        doc.add_paragraph("Sincerely,\n" + candidate_profile.get("name", "Applicant"))

        settings.GENERATED_DOCS_DIR.mkdir(parents=True, exist_ok=True)
        filename = output_filename or f"Cover_Letter_{_safe_slug(comp)}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.docx"
        output_path = settings.GENERATED_DOCS_DIR / filename
        doc.save(str(output_path))
        logger.info("Generated tailored cover letter saved to %s", output_path)
        return output_path

    @staticmethod
    async def draft_and_review_cover_letter_body(
        candidate_profile: Dict[str, Any],
        job_details: Dict[str, Any],
        ai_provider: Optional[AIProviderBase] = None,
        source_cv_text: str = "",
    ) -> tuple[List[str], Dict[str, Any]]:
        """
        Execute a 2-pass Drafter -> Reviewer loop via local AI provider, falling back to
        deterministic paragraphs if AI is offline or fails verification.
        """
        fallback_paras = _deterministic_cover_letter_paragraphs(candidate_profile, job_details)
        if ai_provider is None:
            text = "\n\n".join(fallback_paras)
            return fallback_paras, verify_generated_claims(text, candidate_profile, source_cv_text)

        try:
            drafter_prompt = templates.build_cover_letter_drafter_prompt(candidate_profile, job_details)
            raw_draft = await ai_provider.generate(drafter_prompt)
            if not raw_draft or raw_draft.startswith("[AI "):
                raise RuntimeError("AI provider unavailable for drafting")
            draft = _strip_salutation_and_signoff(raw_draft)

            reviewer_prompt = templates.build_cover_letter_reviewer_prompt(draft, candidate_profile, job_details)
            raw_revised = await ai_provider.generate(reviewer_prompt)
            revised = _strip_salutation_and_signoff(raw_revised) if raw_revised and not raw_revised.startswith("[AI ") else ""

            candidate_text = revised or draft
            verification = verify_generated_claims(candidate_text, candidate_profile, source_cv_text)
            if not verification["passed"] and revised and draft:
                draft_ver = verify_generated_claims(draft, candidate_profile, source_cv_text)
                if draft_ver["passed"]:
                    candidate_text = draft
                    verification = draft_ver

            if not verification["passed"]:
                logger.warning("AI cover letter failed fact verification (%s); falling back to grounded template.", verification)
                fallback_text = "\n\n".join(fallback_paras)
                return fallback_paras, verify_generated_claims(fallback_text, candidate_profile, source_cv_text)

            paras = [p.strip() for p in candidate_text.split("\n\n") if p.strip()]
            return (paras or fallback_paras), verification
        except Exception as exc:
            logger.warning("Drafter-reviewer cover letter fallback triggered: %s", exc)
            text = "\n\n".join(fallback_paras)
            return fallback_paras, verify_generated_claims(text, candidate_profile, source_cv_text)

    @classmethod
    async def generate_tailored_application_docs(
        cls,
        candidate_profile: Dict[str, Any],
        job_details: Dict[str, Any],
        ai_provider: Optional[AIProviderBase] = None,
        source_cv_text: str = "",
        render_pdf: bool = True,
    ) -> Dict[str, Any]:
        """
        Generate tailored cover letter (.docx) and ATS-optimized CV (.html + .pdf) with
        fact verification and ATS text-layer verification.
        """
        settings.GENERATED_DOCS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = _safe_slug(job_details.get("company", "Company"))

        paras, fact_report = await cls.draft_and_review_cover_letter_body(
            candidate_profile=candidate_profile,
            job_details=job_details,
            ai_provider=ai_provider,
            source_cv_text=source_cv_text,
        )
        cover_docx = cls.generate_cover_letter(
            candidate_profile=candidate_profile,
            job_details=job_details,
            output_filename=f"Cover_Letter_{slug}_{stamp}.docx",
            body_paragraphs=paras,
        )

        cv_html_str = render_ats_cv_html(candidate_profile, job_details, source_cv_text=source_cv_text)
        cv_html_path = settings.GENERATED_DOCS_DIR / f"CV_Tailored_{slug}_{stamp}.html"
        cv_html_path.write_text(cv_html_str, encoding="utf-8")

        cv_pdf_path = settings.GENERATED_DOCS_DIR / f"CV_Tailored_{slug}_{stamp}.pdf"
        ats_report: Dict[str, Any] = {"passed": False, "skipped": True}
        if render_pdf:
            await render_html_to_pdf(cv_html_str, cv_pdf_path)
            prioritized_kws = _prioritize_skills(
                list(candidate_profile.get("skills") or []),
                job_details.get("description", ""),
            )[:12]
            ats_report = verify_pdf_ats(
                cv_pdf_path,
                expected_email=candidate_profile.get("email"),
                target_keywords=prioritized_kws,
            )

        return {
            "cover_letter_docx": cover_docx,
            "cv_html": cv_html_path,
            "cv_pdf": cv_pdf_path if render_pdf else None,
            "fact_verification": fact_report,
            "ats_verification": ats_report,
            "tailored_body": "\n\n".join(paras),
        }
