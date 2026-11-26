"""
APScheduler configuration and Day 3 / 7 / 14 Follow-Up Cadence Engine.
Adapted from job_hunt_system/followup_scheduler.py and career-ops/followup-cadence.mjs.
"""
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.orm import Session

from app.config import settings
from app.core.logging_config import logger
from app.database.database import SessionLocal
from app.database.models import Application, FollowUp, SystemEvent

scheduler = AsyncIOScheduler()

PRE_SUBMISSION_STATUSES = frozenset({"DRAFT", "QUEUED_FOR_APPROVAL"})
TERMINAL_APPLICATION_STATUSES = frozenset({"OFFER", "REJECTED", "WITHDRAWN"})
FOLLOWUP_CADENCE_DAYS = (
    (3, "Day-3 initial follow-up check-in"),
    (7, "Day-7 direct recruiter/hiring-manager outreach"),
    (14, "Day-14 final status inquiry / closeout"),
)


def schedule_followup_cadence(
    db: Session,
    application_id: str,
    base_date: Optional[datetime] = None,
) -> List[FollowUp]:
    """
    Create Day-3 / Day-7 / Day-14 follow-up tasks for a submitted/approved application.
    Rejects pre-submission applications and suppresses terminal statuses (OFFER, REJECTED, WITHDRAWN).
    """
    app = db.query(Application).filter(Application.id == application_id).first()
    if not app:
        raise ValueError(f"Application '{application_id}' not found")

    if app.status in PRE_SUBMISSION_STATUSES:
        raise ValueError(f"Cannot schedule follow-ups while application is in '{app.status}' state")

    if app.status in TERMINAL_APPLICATION_STATUSES:
        return []

    if app.followups:
        return list(app.followups)

    anchor = base_date or app.applied_at or app.created_at or datetime.now(timezone.utc)
    if anchor.tzinfo is None:
        anchor = anchor.replace(tzinfo=timezone.utc)

    created: List[FollowUp] = []
    for days, action in FOLLOWUP_CADENCE_DAYS:
        fu = FollowUp(
            application_id=app.id,
            due_date=anchor + timedelta(days=days),
            action_required=action,
            completed=False,
        )
        db.add(fu)
        created.append(fu)

    db.commit()
    for fu in created:
        db.refresh(fu)
    return created


def get_due_followups(db: Session, as_of: Optional[datetime] = None) -> List[FollowUp]:
    """Return incomplete follow-ups due on or before as_of for non-terminal applications."""
    now = as_of or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    pending = db.query(FollowUp).filter(FollowUp.completed == False).order_by(FollowUp.due_date.asc()).all()
    due: List[FollowUp] = []
    for fu in pending:
        if fu.application and fu.application.status in TERMINAL_APPLICATION_STATUSES:
            continue
        due_dt = fu.due_date
        if due_dt.tzinfo is None:
            due_dt = due_dt.replace(tzinfo=timezone.utc)
        if due_dt <= now:
            due.append(fu)
    return due


async def scheduled_search_job():
    """Periodic job search task."""
    logger.info("Executing periodic scheduled job search across active sources...")


async def scheduled_followup_check():
    """Periodic follow-up reminder check surfacing due follow-ups as SystemEvents."""
    logger.info("Checking upcoming application follow-ups...")
    with SessionLocal() as db:
        due = get_due_followups(db)
        if due:
            db.add(SystemEvent(
                event_type="FOLLOWUP_DUE",
                severity="INFO",
                message=f"{len(due)} application follow-up(s) due.",
            ))
            db.commit()


def start_scheduler():
    """Initialize and start scheduler if enabled in settings."""
    if not settings.SCHEDULER_ENABLED:
        logger.info("Scheduler is disabled in configuration. Skipping background scheduler startup.")
        return

    logger.info("Starting background scheduler...")
    scheduler.add_job(scheduled_search_job, CronTrigger.from_crontab(settings.SEARCH_SCHEDULE_CRON), id="periodic_search")
    scheduler.add_job(scheduled_followup_check, CronTrigger.from_crontab("0 9 * * *"), id="daily_followup")
    scheduler.start()


def stop_scheduler():
    """Stop scheduler gracefully."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Background scheduler stopped.")
