"""
Multi-portal job discovery service.
Coordinates discovery across JobSourceConnector implementations, detail extraction,
deduplication, candidate matching/eligibility, and application preparation.
"""
import time
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.agent.graph import CONNECTOR_REGISTRY
from app.browser.browser_manager import is_platform_in_cooldown
from app.core.logging_config import logger
from app.core.workflow import ApplicationWorkflow
from app.database.database import SessionLocal
from app.database.models import Application, Job, JobScore, JobSource


DEFAULT_PORTALS = ["linkedin", "indeed", "naukri_gulf", "foundit"]


def ensure_job_sources(db: Session, portals: List[str]) -> Dict[str, JobSource]:
    """Ensure JobSource rows exist for all configured portals without modifying existing rows."""
    defaults = {
        "linkedin": ("LinkedIn", "https://www.linkedin.com"),
        "indeed": ("Indeed", "https://ae.indeed.com"),
        "foundit": ("Foundit", "https://www.founditgulf.com"),
        "monster": ("Monster Jobs", "https://www.monster.com"),
        "naukri_gulf": ("Naukri Gulf", "https://www.naukrigulf.com"),
    }
    sources: Dict[str, JobSource] = {}
    for code in portals:
        src = db.query(JobSource).filter(JobSource.code == code).first()
        if not src and code in defaults:
            name, base_url = defaults[code]
            src = JobSource(code=code, name=name, base_url=base_url, is_active=True)
            db.add(src)
            db.commit()
            db.refresh(src)
        if src:
            sources[code] = src
    return sources


async def collect_portal_listings(
    portals: Optional[List[str]],
    criteria: Dict[str, Any],
    max_details_per_portal: int = 10,
) -> Dict[str, Any]:
    """Unified portal discovery + detail extraction shared by dashboard API, CLI, and LangGraph."""
    target_portals = portals or list(DEFAULT_PORTALS)
    portal_reports: List[Dict[str, Any]] = []
    discovered_items: List[Dict[str, Any]] = []
    errors: List[str] = []

    for source_code in target_portals:
        connector_cls = CONNECTOR_REGISTRY.get(source_code)
        if not connector_cls:
            err = f"No connector registered for '{source_code}'"
            errors.append(err)
            portal_reports.append({
                "portal": source_code,
                "adapter_implemented": False,
                "status": "access_failed",
                "vacancies_found": 0,
                "descriptions_extracted": 0,
                "error": err,
            })
            continue

        connector = connector_cls()
        try:
            connected = await connector.connect()
            if not connected:
                err = connector.last_access_error or "Connector unreachable or blocked"
                errors.append(f"{source_code}: access_failed - {err}")
                portal_reports.append({
                    "portal": source_code,
                    "adapter_implemented": True,
                    "status": "access_failed",
                    "vacancies_found": 0,
                    "descriptions_extracted": 0,
                    "error": err,
                })
                continue

            listings = await connector.search_jobs(criteria)
            if connector.last_access_error:
                errors.append(f"{source_code}: access_failed - {connector.last_access_error}")
                portal_reports.append({
                    "portal": source_code,
                    "adapter_implemented": True,
                    "status": "access_failed",
                    "vacancies_found": 0,
                    "descriptions_extracted": 0,
                    "error": connector.last_access_error,
                })
                continue

            extracted_count = 0
            for idx, item in enumerate(listings):
                item["source_code"] = source_code
                item["description_extracted"] = False
                item["description_error"] = None

                if idx < max_details_per_portal and item.get("job_url"):
                    cooldown = is_platform_in_cooldown(source_code)
                    if cooldown:
                        item["description_error"] = cooldown["reason"]
                        errors.append(f"{source_code}: platform_refusal - {cooldown['reason']}")
                        break
                    try:
                        details = await connector.extract_job_details(item["job_url"])
                        desc = (details.get("description_raw") or "").strip()
                        if desc and len(desc) >= 80:
                            item["description_raw"] = desc
                            item["description_extracted"] = True
                            extracted_count += 1
                        else:
                            item["description_error"] = "Empty or insufficient description extracted"
                        if details.get("location") and not item.get("location"):
                            item["location"] = details["location"]
                    except Exception as det_exc:
                        item["description_error"] = f"{type(det_exc).__name__}: {det_exc}"
                else:
                    item["description_error"] = "Skipped detail fetch (beyond per-portal cap)"

                discovered_items.append(item)

            portal_reports.append({
                "portal": source_code,
                "adapter_implemented": True,
                "status": "ok" if listings else "zero_results",
                "vacancies_found": len(listings),
                "descriptions_extracted": extracted_count,
                "error": None,
            })
        except Exception as exc:
            logger.warning("Portal discovery error on %s: %s", source_code, exc)
            errors.append(f"{source_code}: {exc}")
            portal_reports.append({
                "portal": source_code,
                "adapter_implemented": True,
                "status": "access_failed",
                "vacancies_found": 0,
                "descriptions_extracted": 0,
                "error": f"{type(exc).__name__}: {exc}",
            })
        finally:
            try:
                await connector.close()
            except Exception:
                pass

    return {
        "discovered_items": discovered_items,
        "portal_reports": portal_reports,
        "errors": errors,
    }


async def run_multi_portal_discovery(
    candidate_id: int,
    criteria: Dict[str, Any],
    portals: Optional[List[str]] = None,
    max_details_per_portal: int = 10,
    min_score_for_prepare: float = 70.0,
) -> Dict[str, Any]:
    """
    Execute multi-portal discovery -> extraction -> matching/eligibility -> ranking -> preparation.
    Records access failures separately from zero search results.
    Never prepares applications for ineligible or needs-confirmation vacancies.
    """
    started = time.perf_counter()
    target_portals = portals or list(DEFAULT_PORTALS)
    collected = await collect_portal_listings(
        portals=target_portals,
        criteria=criteria,
        max_details_per_portal=max_details_per_portal,
    )
    portal_reports = collected["portal_reports"]
    discovered_items = collected["discovered_items"]

    # Stage 2: Ingest, deduplicate, match, rank, and prepare applications
    workflow = ApplicationWorkflow()
    consolidated_rows: List[Dict[str, Any]] = []
    unique_count = 0
    duplicate_count = 0
    full_desc_count = 0
    eligible_count = 0
    needs_confirmation_count = 0
    ineligible_count = 0
    prepared_count = 0

    with SessionLocal() as db:
        sources_map = ensure_job_sources(db, target_portals)

        for item in discovered_items:
            source_code = item["source_code"]
            src = sources_map.get(source_code)
            if not src:
                continue

            payload = dict(item)
            payload["source_id"] = src.id
            desc_ok = bool(item.get("description_extracted"))
            if desc_ok:
                full_desc_count += 1

            try:
                ingest_res = await workflow.ingest_job(
                    db,
                    payload,
                    auto_score_candidate_id=candidate_id,
                )
            except Exception as exc:
                consolidated_rows.append({
                    "employer": item.get("company", ""),
                    "title": item.get("title", ""),
                    "source": source_code,
                    "url": item.get("job_url", ""),
                    "description_status": "Extracted" if desc_ok else "Failed",
                    "eligibility": "UNKNOWN",
                    "score": None,
                    "application_status": "Not prepared",
                    "reason": f"Ingest error: {exc}",
                })
                continue

            job_id = ingest_res["job_id"]
            is_dup = bool(ingest_res.get("is_duplicate"))
            if is_dup:
                duplicate_count += 1
                consolidated_rows.append({
                    "employer": item.get("company", ""),
                    "title": item.get("title", ""),
                    "source": source_code,
                    "url": item.get("job_url", ""),
                    "description_status": "Extracted" if desc_ok else "Failed",
                    "eligibility": "DUPLICATE",
                    "score": None,
                    "application_status": "Not prepared",
                    "reason": ingest_res.get("duplicate_reason") or "Duplicate vacancy",
                })
                continue

            unique_count += 1
            score_rec = db.query(JobScore).filter(
                JobScore.job_id == job_id,
                JobScore.candidate_id == candidate_id,
            ).first()

            score_val = float(score_rec.overall_score) if score_rec else 0.0
            explanation = (score_rec.score_explanation or "") if score_rec else ""
            if score_rec and score_rec.is_eligible:
                elig_label = "ELIGIBLE"
                eligible_count += 1
            elif "[NEEDS_CONFIRMATION:" in explanation:
                elig_label = "NEEDS_CONFIRMATION"
                needs_confirmation_count += 1
            else:
                elig_label = "INELIGIBLE"
                ineligible_count += 1

            app_status = "Not prepared"
            reason = item.get("description_error") or ""

            if elig_label == "ELIGIBLE" and score_val >= min_score_for_prepare:
                try:
                    app = await workflow.prepare_application_for_job(db, job_id, candidate_id)
                    prepared_count += 1
                    app_status = f"Prepared ({app.status})"
                except Exception as prep_exc:
                    reason = f"{reason}; {prep_exc}".strip("; ") if reason else str(prep_exc)
            elif elig_label != "ELIGIBLE":
                reason = explanation.split(" | ")[0] if explanation else f"Not eligible ({elig_label})"
            elif score_val < min_score_for_prepare:
                reason = f"Score {score_val:.1f} below preparation threshold {min_score_for_prepare:.1f}"

            consolidated_rows.append({
                "employer": item.get("company", ""),
                "title": item.get("title", ""),
                "source": source_code,
                "url": item.get("job_url", ""),
                "description_status": "Extracted" if desc_ok else "Failed",
                "eligibility": elig_label,
                "score": round(score_val, 1),
                "application_status": app_status,
                "reason": reason,
            })

    # Rank consolidated rows: eligible & highest score first
    consolidated_rows.sort(
        key=lambda r: (
            0 if r["eligibility"] == "ELIGIBLE" else (1 if r["eligibility"] == "NEEDS_CONFIRMATION" else 2),
            -(r["score"] if r["score"] is not None else -1.0),
        )
    )

    elapsed = round(time.perf_counter() - started, 2)
    return {
        "execution_time_seconds": elapsed,
        "portal_reports": portal_reports,
        "total_discovered": len(discovered_items),
        "unique_vacancies": unique_count,
        "duplicates_removed": duplicate_count,
        "descriptions_extracted": full_desc_count,
        "eligible_count": eligible_count,
        "needs_confirmation_count": needs_confirmation_count,
        "ineligible_count": ineligible_count,
        "applications_prepared": prepared_count,
        "consolidated_rows": consolidated_rows,
    }
