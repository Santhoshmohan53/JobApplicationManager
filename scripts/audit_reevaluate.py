"""Re-evaluate the 22 unique discovered vacancies (#759-#798) and print audit summary."""
import json
from app.database.database import SessionLocal
from app.database.models import Application, Job, JobRequirement
from app.matching.job_matcher import JobMatcher


def main() -> None:
    matcher = JobMatcher()
    with SessionLocal() as db:
        jobs = (
            db.query(Job)
            .filter(Job.id >= 759, Job.id <= 798, Job.duplicate_of_id.is_(None))
            .order_by(Job.id)
            .all()
        )
        print(f"Unique jobs: {len(jobs)}")
        for j in jobs:
            sc = matcher.evaluate_and_record_score(db, j.id, 4, force_recalculate=True)
            req = db.query(JobRequirement).filter(JobRequirement.job_id == j.id).first()
            app = (
                db.query(Application)
                .filter(Application.job_id == j.id, Application.candidate_id == 4)
                .first()
            )
            mm = json.loads(sc.mismatches or "{}")
            eval_status = mm.get("evaluation_status", "EVALUATED")
            elig_state = mm.get(
                "eligibility_state",
                "ELIGIBLE" if sc.is_eligible else "NEEDS_CONFIRMATION",
            )
            desc_len = len((j.description_raw or "").strip())
            desc_status = "Extracted" if desc_len >= 160 else "Failed"
            req_exp = req.required_experience_years if req else None
            req_skills = len(json.loads(req.extracted_skills)) if req and req.extracted_skills else 0
            elig_flags = json.loads(req.eligibility_flags or "{}") if req else {}
            certs = elig_flags.get("mandatory_certifications")
            spec_dom = elig_flags.get("specialized_experience_domain")
            spec_yrs = elig_flags.get("specialized_experience_years")
            app_st = app.status if app else "Not prepared"
            print(
                f"#{j.id} | {j.source.code} | desc={desc_status}({desc_len}) | "
                f"eval={eval_status} | score={sc.overall_score} | elig={elig_state} | "
                f"exp={req_exp} | spec={spec_yrs}y {spec_dom} | skills={req_skills} | "
                f"certs={certs} | edu={req.required_education if req else None} | "
                f"app={app_st} | {j.company} — {j.title}"
            )
            if not sc.is_eligible:
                print(f"   REASON: {sc.score_explanation.split(' | ')[0]}")


if __name__ == "__main__":
    main()
