"""
APScheduler configuration for automated periodic job searches and follow-up checks.
Disabled by default for safety and predictable local resource usage.
"""
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from app.config import settings
from app.core.logging_config import logger

scheduler = AsyncIOScheduler()

async def scheduled_search_job():
    """Periodic job search task."""
    logger.info("Executing periodic scheduled job search across active sources...")
    # Trigger orchestrator search if configured

async def scheduled_followup_check():
    """Periodic follow-up reminder check."""
    logger.info("Checking upcoming application follow-ups...")

def start_scheduler():
    """Initialize and start scheduler if enabled in settings."""
    if not settings.SCHEDULER_ENABLED:
        logger.info("Scheduler is disabled in configuration. Skipping background scheduler startup.")
        return

    logger.info("Starting background scheduler...")
    # Add cron jobs
    scheduler.add_job(scheduled_search_job, CronTrigger.from_crontab(settings.SEARCH_SCHEDULE_CRON), id="periodic_search")
    scheduler.add_job(scheduled_followup_check, CronTrigger.from_crontab("0 9 * * *"), id="daily_followup")
    scheduler.start()

def stop_scheduler():
    """Stop scheduler gracefully."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Background scheduler stopped.")
