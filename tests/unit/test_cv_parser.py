"""
Unit tests for CV parsing, PDF/DOCX extraction, and skill detection.
"""
from pathlib import Path
import fitz
from docx import Document
from app.documents.cv_parser import CVParser

def test_docx_generation_and_extraction(tmp_path):
    """Test generating a DOCX and extracting its text."""
    doc_path = tmp_path / "sample_cv.docx"
    doc = Document()
    doc.add_heading("Alex Mercer", 0)
    doc.add_paragraph("alex.mercer@testmail.com | +971-50-1234567 | Dubai, UAE")
    doc.add_paragraph("Experienced Senior Python Developer with expertise in FastAPI, PostgreSQL, and Docker.")
    doc.add_paragraph("Education: Bachelor of Science in Computer Science from University of Technology.")
    doc.save(str(doc_path))

    # Test extraction
    text = CVParser.extract_text(doc_path)
    assert "Alex Mercer" in text
    assert "alex.mercer@testmail.com" in text
    assert "FastAPI" in text

    # Test structured section parsing
    sections = CVParser.parse_cv_sections(text)
    assert sections["email"] == "alex.mercer@testmail.com"
    assert "Python" in sections["skills"]
    assert "FastAPI" in sections["skills"]
    assert "PostgreSQL" in sections["skills"]
    assert "Docker" in sections["skills"]
    assert len(sections["education"]) > 0

def test_pdf_generation_and_extraction(tmp_path):
    """Test generating a PDF via PyMuPDF and extracting its text."""
    pdf_path = tmp_path / "sample_cv.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        fitz.Point(50, 72),
        "Elena Rostova\nelena.rostova@example.com\n+44 20 7946 0991\nLondon, UK\n"
        "Skills: Python, TypeScript, React, SQLite, Kubernetes, AWS.\n"
        "Education: Master of Science in Software Engineering."
    )
    doc.save(str(pdf_path))
    doc.close()

    text = CVParser.extract_text(pdf_path)
    assert "Elena Rostova" in text
    assert "elena.rostova@example.com" in text

    sections = CVParser.parse_cv_sections(text)
    assert sections["email"] == "elena.rostova@example.com"
    assert "Python" in sections["skills"]
    assert "TypeScript" in sections["skills"]
    assert "React" in sections["skills"]
    assert "AWS" in sections["skills"]

def test_file_hash_immutability(tmp_path):
    """Verify SHA-256 computation matches file content."""
    fpath = tmp_path / "test.txt"
    fpath.write_text("Hello Immutable CV", encoding="utf-8")
    hash1 = CVParser.compute_file_hash(fpath)
    assert len(hash1) == 64
    assert hash1 == CVParser.compute_file_hash(fpath)
