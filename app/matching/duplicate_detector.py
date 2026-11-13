"""
Multi-signal duplicate detection engine.
Uses deterministic matching (canonical URLs, platform IDs, company/title/location, text similarity)
before resorting to AI for ambiguous cases.
"""
import re
from typing import Tuple, Optional, List
from urllib.parse import urlparse, parse_qs, urlunparse
from sqlalchemy.orm import Session
from app.database.models import Job
from app.core.logging_config import logger

class DuplicateDetector:
    @staticmethod
    def canonicalize_url(url: str) -> str:
        """Strip tracking parameters, fragments, and normalize job URL."""
        if not url:
            return ""
        parsed = urlparse(url.strip())
        # Strip common tracking query params
        tracking_params = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "refId", "trackingId", "trk"}
        query_dict = parse_qs(parsed.query)
        filtered_query = {k: v for k, v in query_dict.items() if k not in tracking_params}
        
        # Sort query params for deterministic string
        new_query = "&".join(f"{k}={v[0]}" for k, v in sorted(filtered_query.items()))
        canonical = urlunparse((
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/"),
            "",
            new_query,
            ""
        ))
        return canonical

    @staticmethod
    def normalize_text(text: str) -> str:
        """Lowercase, remove punctuation, and compress whitespace."""
        if not text:
            return ""
        text = text.lower()
        text = re.sub(r"[^\w\s]", " ", text)
        return " ".join(text.split())

    @classmethod
    def calculate_text_similarity(cls, text_a: str, text_b: str) -> float:
        """Calculate Jaccard token overlap between two normalized descriptions."""
        tokens_a = set(cls.normalize_text(text_a).split())
        tokens_b = set(cls.normalize_text(text_b).split())
        if not tokens_a or not tokens_b:
            return 0.0
        intersection = len(tokens_a & tokens_b)
        union = len(tokens_a | tokens_b)
        return intersection / union if union > 0 else 0.0

    @classmethod
    def check_duplicate(cls, db: Session, job_data: dict) -> Tuple[bool, Optional[int], float, str]:
        """
        Check if a candidate job is a duplicate of an existing job in the database.
        Returns (is_duplicate: bool, master_job_id: Optional[int], confidence: float, reason: str)
        """
        raw_url = job_data.get("job_url", "")
        canonical_url = cls.canonicalize_url(raw_url)
        company = (job_data.get("company") or "").strip()
        title = (job_data.get("title") or "").strip()
        location = (job_data.get("location") or "").strip()
        description = job_data.get("description_raw") or ""

        # Signal 1: Canonical URL exact match
        if canonical_url:
            existing = db.query(Job).filter(Job.canonical_url == canonical_url).first()
            if existing:
                return True, existing.id, 1.0, f"Exact canonical URL match with Job #{existing.id}"

        # Signal 2: External Job ID + Source match
        source_id = job_data.get("source_id")
        external_id = job_data.get("external_job_id")
        if source_id and external_id:
            existing = db.query(Job).filter(
                Job.source_id == source_id,
                Job.external_job_id == external_id
            ).first()
            if existing:
                return True, existing.id, 1.0, f"Platform Job ID match with Job #{existing.id}"

        # Signal 3: Normalized Company + Title match with high description similarity or same location
        norm_company = cls.normalize_text(company)
        norm_title = cls.normalize_text(title)
        
        candidates = db.query(Job).all()
        for cand in candidates:
            cand_company = cls.normalize_text(cand.company)
            cand_title = cls.normalize_text(cand.title)

            if cand_company == norm_company and cand_title == norm_title:
                # Same company and title across any source
                sim = cls.calculate_text_similarity(description, cand.description_raw)
                norm_cand_loc = cls.normalize_text(cand.location or "")
                norm_job_loc = cls.normalize_text(location)

                if sim >= 0.75:
                    return True, cand.id, round(sim, 2), f"Matching company, title, and {int(sim*100)}% description overlap with Job #{cand.id}"
                if norm_cand_loc and norm_job_loc and norm_cand_loc == norm_job_loc and sim >= 0.5:
                    return True, cand.id, round(sim, 2), f"Matching company, title, location, and description overlap with Job #{cand.id}"

        return False, None, 0.0, "No duplicate detected"
