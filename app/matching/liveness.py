"""
Posting Liveness Classifier, Repost / Ghost-Job Detector, and JD Change Tracker.
Adapted from career-ops/check-liveness.mjs, detect-reposts.mjs, and role-change-radar.mjs.
"""
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
import httpx
from sqlalchemy.orm import Session

from app.database.models import Job
from app.matching.posting_guard import analyze_posting

CLOSED_PATTERNS = [
    re.compile(r"\bno\s+longer\s+accepting\s+applications\b", re.IGNORECASE),
    re.compile(r"\bthis\s+(?:job|position|role|posting)\s+(?:has\s+)?(?:expired|closed|been\s+filled)\b", re.IGNORECASE),
    re.compile(r"\bjob\s+(?:is\s+)?(?:closed|unavailable|removed)\b", re.IGNORECASE),
    re.compile(r"\bapplications?\s+(?:are\s+)?closed\b", re.IGNORECASE),
    re.compile(r"\bsorry,\s+this\s+job\s+is\s+no\s+longer\s+available\b", re.IGNORECASE),
]

SOFT_404_OR_AUTHWALL_PATTERNS = [
    re.compile(r"\b(?:page|job)\s+not\s+found\b", re.IGNORECASE),
    re.compile(r"\b404\b", re.IGNORECASE),
    re.compile(r"\bsign\s+in\s+to\b", re.IGNORECASE),
    re.compile(r"\blog\s+in\s+to\s+continue\b", re.IGNORECASE),
]

LIVE_CUES = [
    re.compile(r"\bapply\s+now\b", re.IGNORECASE),
    re.compile(r"\bsubmit\s+application\b", re.IGNORECASE),
    re.compile(r"\beasy\s+apply\b", re.IGNORECASE),
    re.compile(r"\bresponsibilities\b", re.IGNORECASE),
    re.compile(r"\brequirements\b", re.IGNORECASE),
    re.compile(r"\bjob\s+description\b", re.IGNORECASE),
]

GENERIC_CAREER_PATHS = frozenset({"", "/", "/careers", "/jobs", "/open-positions", "/search-jobs"})
AUTHWALL_SEGMENTS = ("/authwall", "/login", "/signin", "/checkpoint")
LOCALE_PREFIX_RE = re.compile(r"^/[a-z]{2}(?:-[a-z]{2})?(?=/|$)", re.IGNORECASE)
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#-]{2,}", re.IGNORECASE)
STOP_TOKENS = frozenset({
    "the", "and", "for", "with", "this", "that", "from", "will", "have", "are",
    "you", "our", "your", "role", "work", "team", "manage", "skills", "years",
})


def _normalize_url_path(raw_url: str) -> str:
    path = (urlparse(raw_url).path or "/").lower().rstrip("/") or "/"
    stripped = LOCALE_PREFIX_RE.sub("", path)
    return (stripped.rstrip("/") or "/") if stripped != "" else "/"


def classify_posting_liveness(
    content: str,
    status_code: int = 200,
    requested_url: Optional[str] = None,
    final_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Deterministically classify whether a job posting is live, closed, or uncertain.
    """
    if status_code in (404, 410):
        return {"status": "closed", "reason": f"http_{status_code}"}

    if status_code in (401, 403, 429) or status_code >= 500:
        return {"status": "uncertain", "reason": f"http_{status_code}"}

    if final_url:
        fin_path_raw = (urlparse(final_url).path or "/").lower()
        if any(seg in fin_path_raw for seg in AUTHWALL_SEGMENTS):
            return {"status": "uncertain", "reason": "redirected_to_authwall"}

    if requested_url and final_url:
        req_path = _normalize_url_path(requested_url)
        fin_path = _normalize_url_path(final_url)
        if req_path not in GENERIC_CAREER_PATHS and fin_path in GENERIC_CAREER_PATHS:
            return {"status": "closed", "reason": "redirected_to_generic_careers_page"}

    raw_text = (content or "").strip()
    if not raw_text:
        return {"status": "uncertain", "reason": "empty_response"}

    # Strip HTML tags/scripts before pattern matching so soft-404s or script bundles don't skew checks
    text = analyze_posting(raw_text)["cleaned_text"] or ""
    if not text:
        return {"status": "uncertain", "reason": "no_visible_text"}

    for pat in CLOSED_PATTERNS:
        m = pat.search(text)
        if m:
            return {"status": "closed", "reason": f"matched_closed_phrase:{m.group(0).lower()}"}

    for pat in SOFT_404_OR_AUTHWALL_PATTERNS:
        if pat.search(text):
            return {"status": "uncertain", "reason": "soft_404_or_authwall"}

    if any(pat.search(text) for pat in LIVE_CUES):
        return {"status": "live", "reason": "active_posting_cues"}

    return {"status": "uncertain", "reason": "insufficient_signals"}


async def probe_url_liveness(job_url: str, timeout_seconds: float = 8.0) -> Dict[str, Any]:
    """Perform a lightweight GET probe on job_url and classify liveness."""
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=True) as client:
            resp = await client.get(
                job_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JobApplicationManager/1.0"},
            )
            result = classify_posting_liveness(
                resp.text,
                status_code=resp.status_code,
                requested_url=job_url,
                final_url=str(resp.url),
            )
            result["http_status"] = resp.status_code
            result["final_url"] = str(resp.url)
            return result
    except Exception as exc:
        return {"status": "uncertain", "reason": f"network_error:{exc.__class__.__name__}"}


def _norm_key(value: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def _extract_keywords(text: str) -> set[str]:
    return {
        t.strip(".,-").lower()
        for t in TOKEN_RE.findall(text or "")
        if len(t.strip(".,-")) >= 3 and t.strip(".,-").lower() not in STOP_TOKENS
    }


def detect_repost_and_changes(
    db: Session,
    company: str,
    title: str,
    canonical_url: Optional[str] = None,
    description_text: str = "",
    window_days: int = 30,
    exclude_job_id: Optional[int] = None,
    reference_discovered_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Detect prior non-duplicate postings of the same company + title within window_days
    and identify added/removed keywords compared to the earliest baseline posting.
    """
    norm_company = _norm_key(company)
    norm_title = _norm_key(title)
    ref_dt = reference_discovered_at
    if ref_dt is not None and ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=timezone.utc)
    anchor_now = ref_dt or datetime.now(timezone.utc)
    cutoff = anchor_now - timedelta(days=window_days)

    candidates = (
        db.query(Job)
        .filter(Job.duplicate_of_id.is_(None))
        .order_by(Job.discovered_at.asc())
        .all()
    )
    prior_matches: List[Job] = []
    for job in candidates:
        if exclude_job_id is not None and job.id == exclude_job_id:
            continue
        disc = job.discovered_at
        if disc is not None:
            if disc.tzinfo is None:
                disc = disc.replace(tzinfo=timezone.utc)
            if disc < cutoff:
                continue
            if ref_dt is not None and disc >= ref_dt:
                continue
        if _norm_key(job.company) == norm_company and _norm_key(job.title) == norm_title:
            prior_matches.append(job)

    if not prior_matches:
        return {
            "is_repost": False,
            "repost_count": 0,
            "prior_job_ids": [],
            "jd_changed": False,
            "added_keywords": [],
            "removed_keywords": [],
        }

    baseline = prior_matches[0]
    old_kw = _extract_keywords(baseline.description_raw or "")
    new_kw = _extract_keywords(description_text or "")
    added = sorted(new_kw - old_kw)[:25]
    removed = sorted(old_kw - new_kw)[:25]

    return {
        "is_repost": True,
        "repost_count": len(prior_matches),
        "prior_job_ids": [j.id for j in prior_matches],
        "earliest_discovered_at": baseline.discovered_at.isoformat() if baseline.discovered_at else None,
        "same_url": bool(canonical_url and baseline.canonical_url == canonical_url),
        "jd_changed": bool(added or removed),
        "added_keywords": added,
        "removed_keywords": removed,
    }
