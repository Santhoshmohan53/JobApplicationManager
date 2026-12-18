"""
Deterministic Fact Verifier & ATS PDF Text-Layer Checker.
Adapted from career-ops/verify-cv-facts.mjs + verify-ats.mjs and ai-job-search/tools/verify_pdf.py.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set
import pymupdf

from app.ai.prompts.templates import ECHO_TRAP_VOICE_WORDS

CURRENCY_WORDS = r"(?:aed|usd|eur|gbp|sar)"
CURRENCY_SYMS = r"[$€£]"

CURRENCY_PREFIX_RE = re.compile(
    rf"(?:{CURRENCY_SYMS}|{CURRENCY_WORDS})\s*\d[\d,.]*\s*[kmb]?",
    re.IGNORECASE,
)
CURRENCY_SUFFIX_RE = re.compile(
    rf"\d[\d,.]*\s*[kmb]?\s*{CURRENCY_WORDS}\b",
    re.IGNORECASE,
)
STANDALONE_METRIC_RE = re.compile(
    r"(?:[$€£]\s*\d[\d,.]*\s*[kmb]?|\b\d[\d,.]*\s*%|\b\d[\d,.]*\s*(?:k|m|b|aed|usd|eur|gbp|sar)\b|\b\d[\d,.]*\+?)",
    re.IGNORECASE,
)

EXCLUDED_PROFILE_KEYS = frozenset({"id", "phone", "created_at", "updated_at", "resumes"})
SYM_TO_CODE = {"$": "usd", "€": "eur", "£": "gbp"}


def _canonicalize_metric(token: str) -> str:
    cleaned = token.strip().rstrip(".,;:)!?").lower()
    if not cleaned:
        return ""

    # Normalize currency prefix/suffix to canonical "<currency>:<number><mult>"
    for sym, code in SYM_TO_CODE.items():
        if cleaned.startswith(sym):
            num_part = re.sub(r"[\s,]", "", cleaned[len(sym):])
            return f"{code}:{num_part}"

    m_pre = re.match(r"^(aed|usd|eur|gbp|sar)\s*([\d,.]+\s*[kmb]?)$", cleaned, re.IGNORECASE)
    if m_pre:
        return f"{m_pre.group(1).lower()}:{re.sub(r'[\s,]', '', m_pre.group(2))}"

    m_suf = re.match(r"^([\d,.]+\s*[kmb]?)\s*(aed|usd|eur|gbp|sar)$", cleaned, re.IGNORECASE)
    if m_suf:
        return f"{m_suf.group(2).lower()}:{re.sub(r'[\s,]', '', m_suf.group(1))}"

    return re.sub(r"[\s,]", "", cleaned)


def _extract_metric_set(text: str) -> List[tuple[str, str]]:
    """Return list of (raw_cleaned_token, canonical_token) avoiding overlapping currency double-hits."""
    spans: List[tuple[int, int, str]] = []
    for pat in (CURRENCY_PREFIX_RE, CURRENCY_SUFFIX_RE, STANDALONE_METRIC_RE):
        for m in pat.finditer(text or ""):
            s, e = m.start(), m.end()
            if any(not (e <= os_ or s >= oe) for os_, oe, _ in spans):
                continue
            raw_tok = m.group(0).strip().rstrip(".,;:)!?")
            if raw_tok:
                spans.append((s, e, raw_tok))
    spans.sort(key=lambda item: item[0])
    return [(raw, _canonicalize_metric(raw)) for _, _, raw in spans]


def _build_source_corpus(candidate_profile: Dict[str, Any], source_cv_text: str) -> str:
    filtered_profile = {
        k: v for k, v in (candidate_profile or {}).items()
        if k not in EXCLUDED_PROFILE_KEYS
    }
    parts = [source_cv_text or "", json.dumps(filtered_profile, default=str)]
    return " ".join(parts)


def verify_generated_claims(
    generated_text: str,
    candidate_profile: Dict[str, Any],
    source_cv_text: str = "",
) -> Dict[str, Any]:
    """
    Verify that quantified metrics in generated text exist as discrete tokens in verified sources,
    and flag echoed recruiter voice buzzwords (echo traps).
    """
    text = generated_text or ""
    source_corpus = _build_source_corpus(candidate_profile, source_cv_text)

    source_canonical: Set[str] = {canon for _, canon in _extract_metric_set(source_corpus) if canon}

    current_year = str(datetime.now(timezone.utc).year)
    allowed_benign = {current_year, "1", "2", "3"}

    unverified_metrics: List[str] = []
    for raw_tok, canon_tok in _extract_metric_set(text):
        if not canon_tok or canon_tok in allowed_benign:
            continue
        if canon_tok not in source_canonical:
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
