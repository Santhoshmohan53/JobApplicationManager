"""
ATS-Friendly Single-Column HTML CV Builder & Playwright HTML-to-PDF Renderer.
Adapted from career-ops/templates/cv-template.html + generate-pdf.mjs (zero LaTeX dependency).
"""
import html as html_lib
from pathlib import Path
import re
from typing import Any, Dict, List
import pymupdf

from app.core.logging_config import logger


def _prioritize_skills(cand_skills: List[str], job_description: str) -> List[str]:
    jd_lower = (job_description or "").lower()
    matched = [s for s in cand_skills if s.lower() in jd_lower]
    remaining = [s for s in cand_skills if s.lower() not in jd_lower]
    return matched + remaining


def render_ats_cv_html(
    candidate_profile: Dict[str, Any],
    job_details: Dict[str, Any],
    source_cv_text: str = "",
) -> str:
    """
    Build a clean, single-column, ATS-parseable HTML CV grounded strictly in candidate profile and source CV text.
    """
    name = html_lib.escape(candidate_profile.get("name") or "Candidate")
    email = html_lib.escape(candidate_profile.get("email") or "")
    phone = html_lib.escape(candidate_profile.get("phone") or "")
    location = html_lib.escape(candidate_profile.get("location") or "")
    contact_line = " | ".join([p for p in (email, phone, location) if p])

    target_title = html_lib.escape(job_details.get("title") or "Target Role")
    target_company = html_lib.escape(job_details.get("company") or "")

    skills = _prioritize_skills(
        list(candidate_profile.get("skills") or []),
        job_details.get("description", ""),
    )
    skills_html = ", ".join(html_lib.escape(s) for s in skills[:20]) if skills else "Not specified"

    raw_lines = [
        re.sub(r"\s+", " ", ln).strip()
        for ln in (source_cv_text or candidate_profile.get("raw_text") or "").splitlines()
        if ln.strip()
    ]
    # Keep concise grounded lines for single/two-page ATS layout
    highlights_html = "".join(f"<li>{html_lib.escape(ln)}</li>" for ln in raw_lines[:24])

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{name} - CV</title>
<style>
  @page {{ size: A4; margin: 16mm 16mm; }}
  body {{ font-family: Arial, Helvetica, sans-serif; color: #111827; font-size: 10.5pt; line-height: 1.4; margin: 0; }}
  h1 {{ font-size: 18pt; margin: 0 0 4px 0; color: #0f172a; }}
  .contact {{ font-size: 9.5pt; color: #334155; margin-bottom: 12px; }}
  h2 {{ font-size: 11.5pt; text-transform: uppercase; letter-spacing: 0.04em; border-bottom: 1px solid #cbd5e1; padding-bottom: 2px; margin: 12px 0 6px 0; color: #0f172a; }}
  p, li {{ margin: 0 0 4px 0; }}
  ul {{ padding-left: 18px; margin: 4px 0; }}
</style>
</head>
<body>
  <header>
    <h1>{name}</h1>
    <div class="contact">{contact_line}</div>
  </header>
  <section>
    <h2>Target Alignment</h2>
    <p>Prepared for: <strong>{target_title}</strong>{f" at {target_company}" if target_company else ""}</p>
  </section>
  <section>
    <h2>Core Competencies</h2>
    <p>{skills_html}</p>
  </section>
  <section>
    <h2>Verified Experience &amp; Qualifications</h2>
    <ul>{highlights_html or "<li>Verified candidate profile on file.</li>"}</ul>
  </section>
</body>
</html>"""


def _fallback_story_pdf(html_content: str, output_path: Path) -> Path:
    """Pure-PyMuPDF HTML-to-PDF fallback when Playwright Chromium cannot launch."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    story = pymupdf.Story(html=html_content)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (36, 36, -36, -36)
    writer = pymupdf.DocumentWriter(str(output_path))
    more = True
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(device, None)
        writer.end_page()
    writer.close()
    return output_path


async def render_html_to_pdf(html_content: str, output_path: Path) -> Path:
    """
    Render ATS HTML to A4 PDF using Playwright Chromium, falling back to PyMuPDF Story if unavailable.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(html_content, wait_until="load")
                await page.pdf(path=str(output_path), format="A4", print_background=True)
            finally:
                await browser.close()
        return output_path
    except Exception as exc:
        logger.warning("Playwright PDF render fallback to PyMuPDF Story: %s", exc)
        return _fallback_story_pdf(html_content, output_path)
