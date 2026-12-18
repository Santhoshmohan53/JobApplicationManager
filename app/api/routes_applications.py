"""
API endpoints for application queueing, approval workflow, submission handoff, and tracking.
"""
from pathlib import Path
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, Body
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import desc

from app.database.database import get_db
from app.database.models import Application, ApplicationAnswer, ApplicationEvent, FollowUp, Job, JobScore, utcnow
from app.applications.application_manager import ApplicationManager
from app.applications.approval_manager import ApprovalManager
from app.applications.submission_manager import SubmissionManager
from app.applications.status_tracker import StatusTracker
from app.services.export_service import ExportService

router = APIRouter()

@router.get("")
def list_applications(status: Optional[str] = None, limit: int = 50, offset: int = 0, db: Session = Depends(get_db)):
    """List applications with optional status filter."""
    query = db.query(Application)
    if status:
        query = query.filter(Application.status == status)

    apps = query.order_by(desc(Application.updated_at)).offset(offset).limit(limit).all()
    results = []
    for a in apps:
        score_rec = db.query(JobScore).filter(
            JobScore.job_id == a.job_id,
            JobScore.candidate_id == a.candidate_id
        ).first()

        results.append({
            "id": a.id,
            "job_id": a.job_id,
            "job_title": a.job.title if a.job else "Unknown",
            "company": a.job.company if a.job else "Unknown",
            "job_url": a.job.job_url if a.job else None,
            "source": a.job.source.code if (a.job and a.job.source) else None,
            "candidate_name": a.candidate.name if a.candidate else "Unknown",
            "status": a.status,
            "score": score_rec.overall_score if score_rec else None,
            "submission_method": a.submission_method,
            "applied_at": a.applied_at,
            "created_at": a.created_at,
            "updated_at": a.updated_at
        })
    return results

@router.get("/counts")
def get_application_counts(db: Session = Depends(get_db)):
    """Get count metrics by status for the overview dashboard."""
    apps = db.query(Application).all()
    counts = {
        "total": len(apps),
        "QUEUED_FOR_APPROVAL": 0,
        "APPROVED": 0,
        "SUBMITTED": 0,
        "REQUIRES_VERIFICATION": 0,
        "REJECTED": 0,
        "INTERVIEW": 0,
        "OFFER": 0,
        "WITHDRAWN": 0
    }
    for a in apps:
        if a.status in counts:
            counts[a.status] += 1
    return counts

@router.get("/{application_id}")
def get_application_details(application_id: str, db: Session = Depends(get_db)):
    """Retrieve full application review package including drafted answers and event history."""
    app = db.query(Application).filter(Application.id == application_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    answers = [
        {"id": ans.id, "question": ans.question_text, "drafted": ans.drafted_answer, "final": ans.final_answer}
        for ans in app.answers
    ]
    events = [
        {"id": e.id, "event_type": e.event_type, "old_status": e.old_status, "new_status": e.new_status, "details": e.details, "time": e.created_at}
        for e in app.events
    ]
    approvals = [
        {"decision": ap.decision, "by": ap.approved_by, "comments": ap.comments, "time": ap.decided_at}
        for ap in app.approvals
    ]

    return {
        "id": app.id,
        "job": {
            "id": app.job.id,
            "title": app.job.title,
            "company": app.job.company,
            "location": app.job.location,
            "url": app.job.job_url,
            "description": app.job.description_raw
        } if app.job else None,
        "candidate": {
            "id": app.candidate.id,
            "name": app.candidate.name,
            "email": app.candidate.email
        } if app.candidate else None,
        "status": app.status,
        "submission_method": app.submission_method,
        "submission_result": app.submission_result,
        "applied_at": app.applied_at,
        "notes": app.notes,
        "answers": answers,
        "approvals": approvals,
        "events": events
    }

@router.post("/prepare")
async def prepare_application(job_id: int, candidate_id: int, db: Session = Depends(get_db)):
    """Prepare application package and place in QUEUED_FOR_APPROVAL queue."""
    try:
        app = await ApplicationManager.prepare_application(db, job_id, candidate_id)
        return {"status": "success", "application_id": app.id, "state": app.status}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/batch-approve")
def batch_approve_applications(
    payload: Dict[str, Any] = Body(...),
    db: Session = Depends(get_db),
):
    """
    One-click batch approval for QUEUED_FOR_APPROVAL applications.
    Binds each approved item to its own exact SHA-256 form_hash via ApprovalManager.
    """
    app_ids: List[str] = list(payload.get("application_ids") or [])
    approve_all_queued: bool = bool(payload.get("approve_all_queued", False))
    comments: str = str(payload.get("comments") or "Batch approved by user")
    min_score = payload.get("min_score")

    if not app_ids and approve_all_queued:
        q = db.query(Application).filter(Application.status == "QUEUED_FOR_APPROVAL")
        for a in q.all():
            if min_score is not None:
                sc = db.query(JobScore).filter(
                    JobScore.job_id == a.job_id,
                    JobScore.candidate_id == a.candidate_id,
                ).first()
                if not sc or float(sc.overall_score) < float(min_score):
                    continue
            app_ids.append(a.id)

    approved: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    for aid in app_ids:
        try:
            app = ApprovalManager.approve_application(db, aid, approved_by="user", comments=comments)
            approved.append({"application_id": app.id, "new_status": app.status})
        except Exception as exc:
            skipped.append({"application_id": aid, "reason": str(exc)})

    return {
        "status": "success",
        "approved_count": len(approved),
        "skipped_count": len(skipped),
        "approved": approved,
        "skipped": skipped,
    }


@router.post("/{application_id}/approve")
def approve_application(application_id: str, comments: str = "", db: Session = Depends(get_db)):
    """Explicit human approval transition."""
    try:
        app = ApprovalManager.approve_application(db, application_id, approved_by="user", comments=comments)
        return {"status": "success", "application_id": app.id, "new_status": app.status}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/{application_id}/reject")
def reject_application(application_id: str, comments: str = "", db: Session = Depends(get_db)):
    """Explicit human rejection."""
    try:
        app = ApprovalManager.reject_application(db, application_id, rejected_by="user", comments=comments)
        return {"status": "success", "application_id": app.id, "new_status": app.status}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/{application_id}/submit")
async def submit_application(application_id: str, method: str = "AUTOMATED", db: Session = Depends(get_db)):
    """Submit application (guardrail checks approval before executing)."""
    try:
        app = await SubmissionManager.submit_application(db, application_id, submission_method=method)
        return {"status": "success", "application_id": app.id, "new_status": app.status, "result": app.submission_result}
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{application_id}/resume")
async def resume_application(application_id: str, db: Session = Depends(get_db)):
    """Resume a CAPTCHA-paused application using its preserved browser session."""
    try:
        app = await SubmissionManager.resume_application(db, application_id)
        return {"status": "success", "application_id": app.id, "new_status": app.status, "result": app.submission_result}
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/{application_id}/status")
def transition_status(application_id: str, new_status: str, details: str = "", db: Session = Depends(get_db)):
    """Manual status change (e.g. INTERVIEW, OFFER, REJECTED)."""
    try:
        app = StatusTracker.transition_status(db, application_id, new_status, details)
        return {"status": "success", "application_id": app.id, "status": app.status}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/{application_id}/mark-applied")
def mark_applied_copilot(
    application_id: str,
    method: str = "COPILOT_EXTENSION",
    confirmation_text: Optional[str] = None,
    proof_screenshot: Optional[str] = None,
    evidence_url: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = Body(default=None),
    db: Session = Depends(get_db),
):
    """Record a verified external/Co-pilot submission in the tracker (requires approval + evidence)."""
    app = db.query(Application).filter(Application.id == application_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")

    if app.status == "SUBMITTED" or app.applied_at is not None:
        raise HTTPException(status_code=400, detail=f"Application {application_id} was already submitted at {app.applied_at}.")

    has_approval = app.status in ("APPROVED", "REQUIRES_MANUAL_APPLY", "REQUIRES_VERIFICATION") or any(
        ap.decision == "APPROVED" for ap in app.approvals
    )
    if not has_approval:
        raise HTTPException(
            status_code=403,
            detail=f"Application {application_id} has not been explicitly approved (current status: {app.status}).",
        )

    if app.status == "APPROVED":
        is_exact_approved, approval_reason = ApprovalManager.verify_exact_form_approval(db, app)
        if not is_exact_approved:
            raise HTTPException(status_code=403, detail=approval_reason)

    body = payload if isinstance(payload, dict) else {}
    conf_text = (confirmation_text or body.get("confirmation_text") or "").strip()
    shot_path = (proof_screenshot or body.get("proof_screenshot") or "").strip()
    ev_url = (evidence_url or body.get("evidence_url") or "").strip()
    method_val = (body.get("method") or method or "COPILOT_EXTENSION").strip()

    has_valid_shot = bool(shot_path and Path(shot_path).is_file() and Path(shot_path).stat().st_size > 0)
    conf_low = conf_text.lower()
    has_employer_confirmation = len(conf_text) >= 8 and any(
        m in conf_low for m in ("submitted", "sent", "applied", "confirmed", "thank you", "received", "reference")
    )
    if not (has_employer_confirmation or (has_valid_shot and (len(conf_text) >= 5 or ev_url.startswith("http")))):
        raise HTTPException(
            status_code=400,
            detail=(
                "Verified submission evidence is required: provide employer confirmation_text "
                "or an existing non-empty proof_screenshot with confirmation details."
            ),
        )

    old_status = app.status
    app.status = "SUBMITTED"
    app.submission_method = method_val
    app.applied_at = utcnow()
    evidence_parts = [p for p in [conf_text, f"url={ev_url}" if ev_url else "", f"proof={shot_path}" if has_valid_shot else ""] if p]
    app.submission_result = f"Submitted via {method_val} [Evidence: {'; '.join(evidence_parts)}]"
    db.add(ApplicationEvent(
        application_id=app.id,
        event_type="SUBMITTED",
        old_status=old_status,
        new_status="SUBMITTED",
        details=app.submission_result,
    ))
    db.commit()
    return {
        "status": "success",
        "application_id": app.id,
        "new_status": app.status,
        "submission_method": app.submission_method,
        "evidence": evidence_parts,
    }

@router.get("/export/excel")
def export_excel(db: Session = Depends(get_db)):
    """Download Excel report of applications."""
    try:
        file_path = ExportService.export_applications_to_excel(db)
        return FileResponse(path=str(file_path), filename=file_path.name, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
