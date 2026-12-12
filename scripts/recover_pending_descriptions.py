"""
Recover full descriptions for the 8 DESCRIPTION_PENDING vacancies using existing
authenticated browser connectors, then re-evaluate only those with full descriptions.
"""
import asyncio
import json
from pathlib import Path
from app.database.database import SessionLocal
from app.database.models import Job, JobSource
from app.browser.connectors.foundit import FounditConnector
from app.browser.connectors.linkedin import LinkedInConnector
from app.matching.job_matcher import JobMatcher

PRIORITY_JOB_IDS = [794, 793, 767, 795, 792, 798, 796, 797]


def _is_full_description(text: str) -> bool:
    t = (text or "").strip()
    if len(t) < 160:
        return False
    low = t.lower()
    if (low.startswith("title:") or low.startswith("job title:")) and len(t) < 200:
        return False
    return True


async def main():
    db = SessionLocal()
    results = []
    foundit = None
    linkedin = None
    try:
        jobs = {
            j.id: j
            for j in db.query(Job).filter(Job.id.in_(PRIORITY_JOB_IDS)).all()
        }
        sources = {s.id: s.name for s in db.query(JobSource).all()}

        # Separate by source
        foundit_ids = [jid for jid in PRIORITY_JOB_IDS if sources.get(jobs[jid].source_id) == "Foundit"]
        linkedin_ids = [jid for jid in PRIORITY_JOB_IDS if sources.get(jobs[jid].source_id) == "LinkedIn"]

        if foundit_ids:
            foundit = FounditConnector()
            try:
                ok = await foundit.connect()
                print(f"Foundit connect: {ok} (err={foundit.last_access_error})")
            except Exception as exc:
                print(f"Foundit connect failed: {exc}")
                foundit = None

            for jid in foundit_ids:
                job = jobs[jid]
                entry = {"job_id": jid, "company": job.company, "title": job.title, "source": "Foundit", "url": job.job_url}
                if not foundit:
                    entry["status"] = "EXTRACTION_FAILED"
                    entry["reason"] = "Foundit browser session unavailable"
                    results.append(entry)
                    continue
                try:
                    details = await foundit.extract_job_details(job.job_url)
                    desc = (details or {}).get("description_raw") or (details or {}).get("description") or ""
                    if _is_full_description(desc):
                        job.description_raw = desc
                        job.description_normalized = desc.lower()
                        db.commit()
                        score = JobMatcher.evaluate_job(db, job.id, candidate_id=4, force_refresh=True)
                        entry["status"] = "EXTRACTED"
                        entry["desc_len"] = len(desc)
                        entry["score"] = score.overall_score
                        entry["is_eligible"] = score.is_eligible
                        entry["reason"] = score.score_explanation
                    else:
                        entry["status"] = "EXTRACTION_FAILED"
                        entry["desc_len"] = len(desc)
                        entry["reason"] = foundit.last_access_error or f"Extracted text too short ({len(desc)} chars)"
                except Exception as exc:
                    entry["status"] = "EXTRACTION_FAILED"
                    entry["reason"] = str(exc)
                results.append(entry)

            if foundit and getattr(foundit, "browser_manager", None):
                await foundit.browser_manager.close()

        if linkedin_ids:
            linkedin = LinkedInConnector()
            try:
                ok = await linkedin.connect()
                print(f"LinkedIn connect: {ok} (err={linkedin.last_access_error})")
            except Exception as exc:
                print(f"LinkedIn connect failed: {exc}")
                linkedin = None

            for jid in linkedin_ids:
                job = jobs[jid]
                entry = {"job_id": jid, "company": job.company, "title": job.title, "source": "LinkedIn", "url": job.job_url}
                if not linkedin:
                    entry["status"] = "EXTRACTION_FAILED"
                    entry["reason"] = "LinkedIn browser session unavailable (profile may be locked by background runner)"
                    results.append(entry)
                    continue
                try:
                    details = await linkedin.extract_job_details(job.job_url)
                    desc = (details or {}).get("description_raw") or (details or {}).get("description") or ""
                    if _is_full_description(desc):
                        job.description_raw = desc
                        job.description_normalized = desc.lower()
                        db.commit()
                        score = JobMatcher.evaluate_job(db, job.id, candidate_id=4, force_refresh=True)
                        entry["status"] = "EXTRACTED"
                        entry["desc_len"] = len(desc)
                        entry["score"] = score.overall_score
                        entry["is_eligible"] = score.is_eligible
                        entry["reason"] = score.score_explanation
                    else:
                        entry["status"] = "EXTRACTION_FAILED"
                        entry["desc_len"] = len(desc)
                        entry["reason"] = linkedin.last_access_error or f"Extracted text too short ({len(desc)} chars)"
                except Exception as exc:
                    entry["status"] = "EXTRACTION_FAILED"
                    entry["reason"] = str(exc)
                results.append(entry)

            if linkedin and getattr(linkedin, "browser_manager", None):
                await linkedin.browser_manager.close()

        out_path = Path("logs/recover_pending_descriptions.json")
        out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(json.dumps(results, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
