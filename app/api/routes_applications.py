"""
API endpoints for application queueing, approval workflow, submission handoff, and tracking.
"""
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import desc

from app.database.database import get_db
from app.database.models import Application, ApplicationAnswer, ApplicationEvent, FollowUp, Job, JobScore
from app.applications.application_manager import ApplicationManager
from app.applications.approval_manager import ApprovalManager
from app.applications.submission_manager import SubmissionManager
from app.applications.status_tracker import StatusTracker
from app.applications.interview_prep import generate_interview_prep
from app.ai.model_router import model_router
from app.core.scheduler import schedule_followup_cadence, get_due_followups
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

@router.get("/followups/due")
def list_due_followups(db: Session = Depends(get_db)):
    """List incomplete follow-ups currently due across active applications."""
    due = get_due_followups(db)
    return [
        {
            "id": fu.id,
            "application_id": fu.application_id,
            "job_title": fu.application.job.title if (fu.application and fu.application.job) else "Unknown",
            "company": fu.application.job.company if (fu.application and fu.application.job) else "Unknown",
            "due_date": fu.due_date,
            "action_required": fu.action_required,
        }
        for fu in due
    ]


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
def submit_application(application_id: str, method: str = "MANUAL_ASSISTED", db: Session = Depends(get_db)):
    """Submit application (guardrail checks approval before executing)."""
    try:
        app = SubmissionManager.submit_application(db, application_id, submission_method=method)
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

@router.get("/export/excel")
def export_excel(db: Session = Depends(get_db)):
    """Download Excel report of applications."""
    try:
        file_path = ExportService.export_applications_to_excel(db)
        return FileResponse(path=str(file_path), filename=file_path.name, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{application_id}/interview-prep")
async def create_interview_prep(application_id: str, db: Session = Depends(get_db)):
    """Generate a grounded interview preparation pack for an application."""
    try:
        ai_provider = await model_router.resolve_active_provider("reasoning")
        return await generate_interview_prep(db, application_id, ai_provider=ai_provider)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{application_id}/followups/cadence")
def create_followup_cadence(application_id: str, db: Session = Depends(get_db)):
    """Schedule Day 3 / Day 7 / Day 14 follow-up tasks for an active application."""
    try:
        items = schedule_followup_cadence(db, application_id)
        return {
            "application_id": application_id,
            "scheduled_count": len(items),
            "followups": [
                {"id": fu.id, "due_date": fu.due_date, "action_required": fu.action_required}
                for fu in items
            ],
        }
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
