"""
Document generator for tailored CV copies and cover letters using python-docx.
Never overwrites original candidate CVs.
"""
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from docx import Document
from docx.shared import Pt, Inches, RGBColor

from app.config import settings
from app.core.logging_config import logger

class DocumentGenerator:
    @staticmethod
    def generate_cover_letter(candidate_profile: Dict[str, Any], job_details: Dict[str, Any], output_filename: Optional[str] = None) -> Path:
        """
        Generate a professional cover letter DOCX based strictly on candidate facts and target job details.
        """
        doc = Document()

        # Styles
        style = doc.styles['Normal']
        font = style.font
        font.name = 'Calibri'
        font.size = Pt(11)

        # Header
        name_p = doc.add_paragraph()
        name_run = name_p.add_run(candidate_profile.get("name", "Applicant"))
        name_run.bold = True
        name_run.font.size = Pt(16)

        contact_p = doc.add_paragraph()
        contact_parts = [
            candidate_profile.get("email", ""),
            candidate_profile.get("phone", ""),
            candidate_profile.get("location", "")
        ]
        contact_p.add_run(" | ".join([p for p in contact_parts if p]))

        doc.add_paragraph()  # Spacing

        # Date
        today = datetime.now(timezone.utc).strftime("%B %d, %Y")
        doc.add_paragraph(today)

        # Recipient
        comp = job_details.get("company", "Hiring Team")
        title = job_details.get("title", "Position")
        rec_p = doc.add_paragraph()
        rec_p.add_run(f"Hiring Manager\n{comp}")

        # Salutation
        doc.add_paragraph(f"Dear Hiring Manager,")

        # Body paragraphs
        p1 = doc.add_paragraph(
            f"I am writing to express my enthusiastic interest in the {title} position at {comp}. "
            f"With a strong background matching your requirements, I am confident in my ability to contribute effectively to your team."
        )

        skills = candidate_profile.get("skills", [])
        if skills:
            top_skills = ", ".join(skills[:6])
            doc.add_paragraph(
                f"Throughout my professional background, I have developed verified proficiency in key domains including {top_skills}. "
                f"My experience directly aligns with the technical needs described for this role."
            )

        doc.add_paragraph(
            f"Thank you for your time and consideration. I welcome the opportunity to discuss how my background and qualifications "
            f"can support the continued success of {comp}."
        )

        doc.add_paragraph("Sincerely,\n" + candidate_profile.get("name", "Applicant"))

        # Save to generated directory
        filename = output_filename or f"Cover_Letter_{comp}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.docx"
        output_path = settings.GENERATED_DOCS_DIR / filename
        doc.save(str(output_path))
        logger.info("Generated tailored cover letter saved to %s", output_path)
        return output_path
