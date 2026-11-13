"""
CV and Resume text extraction and parser using PyMuPDF (PDF) and python-docx (Word).
Preserves original documents immutably and extracts structured sections.
"""
import hashlib
import re
from pathlib import Path
from typing import Dict, Any, List, Optional
import fitz  # PyMuPDF
from docx import Document

from app.core.logging_config import logger

class CVParser:
    @staticmethod
    def compute_file_hash(file_path: Path) -> str:
        """Compute SHA-256 hash of a file for integrity tracking and duplicate detection."""
        hasher = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                hasher.update(chunk)
        return hasher.hexdigest()

    @classmethod
    def extract_text(cls, file_path: Path) -> str:
        """Extract clean text content from PDF or DOCX file."""
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        suffix = file_path.suffix.lower()
        if suffix == ".pdf":
            return cls._extract_from_pdf(file_path)
        elif suffix in [".docx", ".doc"]:
            return cls._extract_from_docx(file_path)
        else:
            raise ValueError(f"Unsupported document format: {suffix}. Supported: .pdf, .docx")

    @staticmethod
    def _extract_from_pdf(file_path: Path) -> str:
        text_parts = []
        doc = fitz.open(str(file_path))
        try:
            for page in doc:
                text_parts.append(page.get_text())
        finally:
            doc.close()
        return "\n".join(text_parts).strip()

    @staticmethod
    def _extract_from_docx(file_path: Path) -> str:
        doc = Document(str(file_path))
        text_parts = []
        for paragraph in doc.paragraphs:
            if paragraph.text.strip():
                text_parts.append(paragraph.text.strip())
        for table in doc.tables:
            for row in table.rows:
                row_text = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if row_text:
                    text_parts.append(" | ".join(row_text))
        return "\n".join(text_parts).strip()

    @classmethod
    def parse_cv_sections(cls, raw_text: str) -> Dict[str, Any]:
        """
        Extract structured candidate profile sections using deterministic regex and heuristic parsing.
        Does not fabricate or hallucinate any fields.
        """
        sections: Dict[str, Any] = {
            "name": "",
            "email": "",
            "phone": "",
            "skills": [],
            "experience": [],
            "education": [],
            "certifications": [],
            "languages": [],
            "raw_text_length": len(raw_text),
            "missing_critical_fields": []
        }

        # 1. Email extraction
        email_match = re.search(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", raw_text)
        if email_match:
            sections["email"] = email_match.group(0).lower()
        else:
            sections["missing_critical_fields"].append("email")

        # 2. Phone extraction (international and standard formats)
        phone_match = re.search(r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{2,4}\)?[-.\s]?\d{3,4}[-.\s]?\d{3,4}", raw_text)
        if phone_match:
            sections["phone"] = phone_match.group(0).strip()
        else:
            sections["missing_critical_fields"].append("phone")

        # 3. Candidate name heuristic: First line or prominent non-email title
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        if lines:
            # Often first line is candidate name
            first_line = lines[0]
            if len(first_line) < 60 and not "@" in first_line and not any(c in first_line for c in ["http", "www", "resume", "cv", "curriculum"]):
                sections["name"] = first_line

        # 4. Extract common technical and business skills
        known_skills = [
            "Python", "JavaScript", "TypeScript", "SQL", "PostgreSQL", "SQLite", "MongoDB",
            "FastAPI", "Flask", "Django", "React", "Vue", "Node.js", "Docker", "Kubernetes",
            "AWS", "Azure", "GCP", "Linux", "Git", "CI/CD", "REST API", "GraphQL",
            "Machine Learning", "Deep Learning", "NLP", "Pandas", "NumPy", "Scikit-Learn",
            "PyTorch", "TensorFlow", "HTML", "CSS", "Tailwind", "Playwright", "Selenium",
            "Project Management", "Agile", "Scrum", "Data Analysis", "System Architecture"
        ]
        found_skills = set()
        for skill in known_skills:
            if re.search(r"\b" + re.escape(skill) + r"\b", raw_text, re.IGNORECASE):
                found_skills.add(skill)
        sections["skills"] = sorted(list(found_skills))

        # 5. Extract Education items
        edu_keywords = ["Bachelor", "Master", "B.Sc", "M.Sc", "B.Tech", "M.Tech", "PhD", "University", "College", "Degree"]
        edu_entries = []
        for line in lines:
            if any(k.lower() in line.lower() for k in edu_keywords):
                if len(line) < 150:
                    edu_entries.append(line)
        sections["education"] = edu_entries[:5]

        # 6. Extract Certification items
        cert_keywords = ["Certified", "Certification", "AWS Certified", "Cisco", "PMP", "Scrum Master", "Certificate"]
        cert_entries = []
        for line in lines:
            if any(k.lower() in line.lower() for k in cert_keywords):
                if len(line) < 150:
                    cert_entries.append(line)
        sections["certifications"] = cert_entries[:5]

        return sections
