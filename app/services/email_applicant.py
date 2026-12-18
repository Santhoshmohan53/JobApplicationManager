"""
Automated recruiter/HR email extraction and SMTP application sender.
Reads SMTP secrets exclusively from Windows Credential Manager (keyring).
Honors EMAIL_DAILY_LIMIT (0 = unlimited in app config; external SMTP provider limits still apply).
"""
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
import mimetypes
import re
import smtplib
from typing import Any, Dict, List, Optional, Tuple

import keyring
from sqlalchemy.orm import Session

from app.config import settings
from app.core.logging_config import logger
from app.database.models import Application, ApplicationEvent, utcnow

_EMAIL_RE = re.compile(r"(?:mailto:)?([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", re.IGNORECASE)

_BLOCKED_LOCAL_PARTS = (
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "bounce",
    "mailer-daemon",
    "privacy",
    "legal",
    "abuse",
    "postmaster",
    "webmaster",
    "security",
    "support",
    "info-bot",
)

_BLOCKED_DOMAINS = (
    "example.com",
    "example.org",
    "test.com",
    "linkedin.com",
    "indeed.com",
    "ae.indeed.com",
    "naukrigulf.com",
    "naukri.com",
    "founditgulf.com",
    "foundit.in",
    "monster.com",
    "sentry.io",
)

_PRIORITY_KEYWORDS = ("career", "hr", "recruit", "talent", "hiring", "jobs", "resume", "cv", "people")


def extract_application_emails(text: str) -> List[str]:
    """Extract, filter, deduplicate, and prioritize valid recruiter/HR email addresses."""
    if not text:
        return []
    seen = set()
    candidates: List[Tuple[int, str]] = []
    for match in _EMAIL_RE.finditer(text):
        email = match.group(1).strip(".,;:)>]\"'").lower()
        if email in seen or "@" not in email:
            continue
        local, domain = email.split("@", 1)
        if any(local == b or local.startswith(b + "+") or local.startswith(b + "-") for b in _BLOCKED_LOCAL_PARTS):
            continue
        if any(domain == d or domain.endswith("." + d) for d in _BLOCKED_DOMAINS):
            continue
        seen.add(email)
        priority = 0 if any(k in local for k in _PRIORITY_KEYWORDS) else 1
        candidates.append((priority, email))
    candidates.sort(key=lambda item: (item[0], item[1]))
    return [email for _, email in candidates]


def count_sent_today(db: Session) -> int:
    """Count AUTOMATED_EMAIL submissions recorded since UTC midnight."""
    start_of_day = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).replace(tzinfo=None)
    return (
        db.query(ApplicationEvent)
        .filter(
            ApplicationEvent.event_type == "SUBMISSION_SUBMITTED",
            ApplicationEvent.created_at >= start_of_day,
            ApplicationEvent.details.like("%AUTOMATED_EMAIL%"),
        )
        .count()
    )


def check_daily_email_quota(db: Session) -> Tuple[bool, str]:
    """Return (allowed, reason). EMAIL_DAILY_LIMIT <= 0 means unlimited in app config."""
    limit = int(getattr(settings, "EMAIL_DAILY_LIMIT", 0) or 0)
    if limit <= 0:
        return True, "unlimited"
    sent = count_sent_today(db)
    if sent >= limit:
        return False, f"App daily email limit reached ({sent}/{limit})."
    return True, f"{sent}/{limit}"


def send_application_email(
    recipient: str,
    subject: str,
    body_text: str,
    attachment_path: Optional[Path] = None,
    sender: Optional[str] = None,
) -> Dict[str, Any]:
    """Send a real job application email with optional CV attachment via STARTTLS SMTP."""
    if not getattr(settings, "EMAIL_ENABLED", False):
        return {
            "status": "FAILED",
            "error": "EMAIL_ENABLED is false; configure sender and Windows Credential Manager secret first.",
            "recipient": recipient,
        }

    from_addr = (sender or settings.EMAIL_SENDER or "").strip()
    if not from_addr:
        return {"status": "FAILED", "error": "EMAIL_SENDER is not configured.", "recipient": recipient}

    password = keyring.get_password(settings.CREDENTIAL_SERVICE_NAME, "smtp_password")
    if not password:
        return {
            "status": "FAILED",
            "error": (
                f"Missing SMTP password in Windows Credential Manager "
                f"(service='{settings.CREDENTIAL_SERVICE_NAME}', username='smtp_password')."
            ),
            "recipient": recipient,
        }

    msg = EmailMessage()
    message_id = make_msgid(domain=from_addr.split("@", 1)[-1] if "@" in from_addr else None)
    msg["Message-ID"] = message_id
    msg["From"] = from_addr
    msg["To"] = recipient
    msg["Subject"] = subject
    msg.set_content(body_text)

    if attachment_path:
        ap = Path(attachment_path)
        if not ap.is_file():
            return {"status": "FAILED", "error": f"Attachment not found: {ap}", "recipient": recipient}
        ctype, _ = mimetypes.guess_type(str(ap))
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(ap.read_bytes(), maintype=maintype, subtype=subtype, filename=ap.name)

    try:
        with smtplib.SMTP(settings.EMAIL_SMTP_HOST, int(settings.EMAIL_SMTP_PORT), timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(from_addr, password)
            smtp.send_message(msg)
        logger.info("Sent job application email to %s (Message-ID: %s)", recipient, message_id)
        return {
            "status": "SUBMITTED",
            "method": "AUTOMATED_EMAIL",
            "recipient": recipient,
            "message_id": message_id,
        }
    except Exception as exc:
        logger.error("Failed sending application email to %s: %s", recipient, exc)
        return {"status": "FAILED", "error": str(exc), "recipient": recipient}


def record_email_submission(db: Session, app: Application, result: Dict[str, Any]) -> Application:
    """Persist verified SMTP submission result (never marks SUBMITTED without Message-ID)."""
    old_status = app.status
    if result.get("status") == "SUBMITTED" and result.get("message_id"):
        app.status = "SUBMITTED"
        app.submission_method = "AUTOMATED_EMAIL"
        app.applied_at = utcnow()
        app.submission_result = (
            f"AUTOMATED_EMAIL sent to {result['recipient']} [Message-ID: {result['message_id']}]"
        )
        event_type = "SUBMISSION_SUBMITTED"
    else:
        app.status = "REQUIRES_VERIFICATION"
        app.submission_method = "AUTOMATED_EMAIL"
        app.submission_result = f"Email send failed: {result.get('error', 'unknown error')}"
        event_type = "SUBMISSION_ERROR"

    db.add(ApplicationEvent(
        application_id=app.id,
        event_type=event_type,
        old_status=old_status,
        new_status=app.status,
        details=app.submission_result,
    ))
    db.commit()
    db.refresh(app)
    return app
