"""
API endpoints for system settings, status, backups, and operational monitoring.
"""
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.orm import Session
from sqlalchemy import desc

from app.config import settings
from app.database.database import get_db, check_database_integrity
from app.database.models import SystemEvent, BrowserSession, JobSource
from app.ai.model_router import model_router
from app.services.backup_service import BackupService

router = APIRouter()

@router.get("/status")
async def get_system_status(db: Session = Depends(get_db)):
    """Comprehensive system status report for dashboard and monitoring."""
    integrity = check_database_integrity()
    routing_status = await model_router.get_routing_status()
    mode = routing_status.get("provider_mode", settings.AI_PROVIDER)
    active_health = (
        routing_status["llamacpp_provider"]["health"]
        if mode == "llamacpp"
        else routing_status["tier1_primary_reasoner"]["health"]
    )
    configured_model = settings.LLAMACPP_MODEL if mode == "llamacpp" else settings.OLLAMA_MODEL
    if mode == "auto" and active_health.get("status") != "online":
        if routing_status["llamacpp_provider"]["health"].get("status") == "online":
            active_health = routing_status["llamacpp_provider"]["health"]
            configured_model = settings.LLAMACPP_MODEL

    recent_errors = db.query(SystemEvent).filter(
        SystemEvent.severity.in_(["ERROR", "CRITICAL"])
    ).order_by(desc(SystemEvent.created_at)).limit(10).all()

    sources = db.query(JobSource).all()
    sessions = db.query(BrowserSession).all()
    backups = BackupService.list_backups()

    return {
        "app_name": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "database": {
            "status": "online",
            "url": settings.DATABASE_URL,
            "integrity": integrity
        },
        "ai_provider": {
            "provider": routing_status.get("provider_mode", settings.AI_PROVIDER),
            "mode": routing_status.get("provider_mode", settings.AI_PROVIDER),
            "health": active_health,
            "architecture": "Bare-Metal llama.cpp (:8089)" if mode == "llamacpp" else "Dynamic Multi-Provider Router (Ollama + llama.cpp)",
            "tier1_primary_reasoner": routing_status["tier1_primary_reasoner"],
            "tier2_fast_extractor": routing_status["tier2_fast_extractor"],
            "llamacpp_provider": routing_status["llamacpp_provider"],
            "configured_model": configured_model,
            "fast_model": routing_status["tier2_fast_extractor"]["model"],
        },
        "browser_automation": {
            "headless": settings.BROWSER_HEADLESS,
            "timeout_ms": settings.BROWSER_TIMEOUT_MS,
            "active_sessions_count": len(sessions)
        },
        "sources": [
            {"code": s.code, "name": s.name, "is_active": s.is_active, "last_search": s.last_search_at}
            for s in sources
        ],
        "backups": {
            "count": len(backups),
            "latest": str(backups[0].name) if backups else None
        },
        "recent_errors": [
            {"time": e.created_at, "severity": e.severity, "type": e.event_type, "message": e.message}
            for e in recent_errors
        ]
    }

@router.post("/backup")
def trigger_backup():
    """Trigger manual database point-in-time backup."""
    try:
        backup_path = BackupService.create_backup(note="manual_api")
        return {"status": "success", "backup_file": str(backup_path.name), "path": str(backup_path)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Backup failed: {str(e)}")

@router.get("/backups")
def list_backups():
    """List all available database backups."""
    backups = BackupService.list_backups()
    return {
        "backups": [
            {
                "filename": b.name,
                "size_bytes": b.stat().st_size,
                "created_at": b.stat().st_mtime
            }
            for b in backups
        ]
    }

@router.post("/restore")
def restore_backup(filename: str):
    """Restore database from a specific backup file."""
    target = settings.BACKUP_DIR / filename
    if not target.exists():
        raise HTTPException(status_code=404, detail="Backup file not found")
    try:
        BackupService.restore_backup(target)
        return {"status": "success", "restored_file": filename}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Restore failed: {str(e)}")

@router.get("/events")
def get_system_events(limit: int = 50, db: Session = Depends(get_db)):
    """Retrieve system audit and operational events."""
    events = db.query(SystemEvent).order_by(desc(SystemEvent.created_at)).limit(limit).all()
    return [
        {
            "id": e.id,
            "event_type": e.event_type,
            "severity": e.severity,
            "message": e.message,
            "created_at": e.created_at
        }
        for e in events
    ]


@router.get("/sessions")
def list_platform_sessions(db: Session = Depends(get_db)):
    """List persistent browser session status for all configured job platforms."""
    sources = db.query(JobSource).all()
    sessions_by_source = {
        s.source_id: s
        for s in db.query(BrowserSession)
        .order_by(BrowserSession.is_logged_in.asc(), BrowserSession.last_active_at.asc())
        .all()
    }
    result = []
    for src in sources:
        sess = sessions_by_source.get(src.id)
        result.append({
            "source_code": src.code,
            "source_name": src.name,
            "is_active": src.is_active,
            "is_logged_in": bool(sess.is_logged_in) if sess else False,
            "status": sess.status if sess else "NOT_INITIALIZED",
            "last_active_at": sess.last_active_at if sess else None,
        })
    return result


@router.post("/sessions/{source_code}/login")
def launch_platform_login(source_code: str):
    """Launch an interactive Chromium login window for one-time platform sign-in."""
    import subprocess
    import sys

    supported = {"linkedin", "indeed", "naukri_gulf", "foundit"}
    if source_code not in supported:
        raise HTTPException(status_code=400, detail=f"Unsupported source '{source_code}'")

    script_path = Path(__file__).resolve().parent.parent.parent / "scripts" / "login_platform.py"
    subprocess.Popen(
        [sys.executable, str(script_path), "--source", source_code],
        cwd=str(script_path.parent.parent),
    )
    return {
        "status": "launched",
        "source_code": source_code,
        "message": f"Opened visible login window for {source_code}. Sign in and press Enter in the helper prompt to save cookies.",
    }


@router.post("/sessions/{source_code}/verify")
async def verify_platform_session(source_code: str, db: Session = Depends(get_db)):
    """Verify live authentication state for a platform's persistent browser profile."""
    from app.browser.session_manager import SessionManager

    supported = {"linkedin", "indeed", "naukri_gulf", "foundit", "monster"}
    if source_code not in supported:
        raise HTTPException(status_code=400, detail=f"Unsupported source '{source_code}'")

    try:
        auth_result = await SessionManager.verify_and_record_live_session(db, source_code=source_code)
    except Exception as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"source_code": source_code, **auth_result}
