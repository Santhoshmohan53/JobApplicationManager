"""
Deterministic Fact Verifier & ATS PDF Text-Layer Checker.
Adapted from career-ops/verify-cv-facts.mjs + verify-ats.mjs and ai-job-search/tools/verify_pdf.py.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
import pymupdf

from app.ai.prompts.templates import ECHO_TRAP_VOICE_WORDS

METRIC_PATTERN = re.compile(
    r"(?:[$€£]\s*\d[\d,.]*\s*[kmbKMB]?|\b\d[\d,.]*\s*%|\b\d[\d,.]*\s*(?:k|m|b|aed|usd|eur)\b|\b\d[\d,.]*\+?)",
    re.IGNORECASE,
)


def _normalize_metric(token: str) -> str:
    return re.sub(r"[\s,]", "", token.strip().lower())


def _build_source_corpus(candidate_profile: Dict[str, Any], source_cv_text: str) -> str:
    parts = [source_cv_text or "", json.dumps(candidate_profile or {}, default=str)]
    return " ".join(parts).lower()


def verify_generated_claims(
    generated_text: str,
    candidate_profile: Dict[str, Any],
    source_cv_text: str = "",
) -> Dict[str, Any]:
    """
    Verify that quantified metrics in generated text exist in the candidate's verified sources,
    and flag echoed recruiter voice buzzwords (echo traps).
    """
    text = generated_text or ""
    source_corpus = _build_source_corpus(candidate_profile, source_cv_text)
    normalized_corpus = _normalize_metric(source_corpus)

    current_year = str(datetime.now(timezone.utc).year)
    allowed_benign = {current_year, str(datetime.now(timezone.utc).day), "1", "2", "3"}

    unverified_metrics: List[str] = []
    for match in METRIC_PATTERN.finditer(text):
        raw_tok = match.group(0).strip()
        norm_tok = _normalize_metric(raw_tok)
        if not norm_tok or norm_tok in allowed_benign:
            continue
        # Check exact normalized metric or numeric digits inside metric (for e.g. 1,150 vs 1150)
        if norm_tok not in normalized_corpus:
            if raw_tok not in unverified_metrics:
                unverified_metrics.append(raw_tok)

    lower_text = text.lower()
    echo_traps_found = sorted(
        trap for trap in ECHO_TRAP_VOICE_WORDS
        if re.search(rf"\b{re.escape(trap)}\b", lower_text)
    )

    passed = len(unverified_metrics) == 0 and len(echo_traps_found) == 0
    return {
        "passed": passed,
        "unverified_metrics": unverified_metrics,
        "echo_traps_found": echo_traps_found,
    }


def verify_pdf_ats(
    pdf_path: Path,
    expected_email: Optional[str] = None,
    target_keywords: Optional[List[str]] = None,
    max_pages: int = 3,
) -> Dict[str, Any]:
    """
    Inspect the PDF's embedded text layer the way an ATS parser reads it.
    Checks page count, extractable text length, replacement glyphs, email presence, and keyword coverage.
    """
    if not pdf_path.exists():
        return {"passed": False, "error": f"PDF not found: {pdf_path}"}

    doc = pymupdf.open(str(pdf_path))
    try:
        page_count = len(doc)
        pages_text = [page.get_text() for page in doc]
    finally:
        doc.close()

    full_text = "\n".join(pages_text).strip()
    lower_text = full_text.lower()

    has_garbled_glyphs = "\ufffd" in full_text
    email_present = True if not expected_email else (expected_email.lower() in lower_text)

    keywords = [kw.strip() for kw in (target_keywords or []) if kw and kw.strip()]
    matched_keywords = [kw for kw in keywords if kw.lower() in lower_text]
    missing_keywords = [kw for kw in keywords if kw.lower() not in lower_text]
    keyword_coverage = (len(matched_keywords) / len(keywords)) if keywords else 1.0

    passed = (
        1 <= page_count <= max_pages
        and len(full_text) > 30
        and not has_garbled_glyphs
        and email_present
    )

    return {
        "passed": passed,
        "page_count": page_count,
        "text_length": len(full_text),
        "has_garbled_glyphs": has_garbled_glyphs,
        "email_present": email_present,
        "matched_keywords": matched_keywords,
        "missing_keywords": missing_keywords,
        "keyword_coverage": round(keyword_coverage, 3),
    }
