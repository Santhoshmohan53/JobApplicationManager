"""
Session and Credential Manager using Windows Credential Manager (keyring)
and SQLite non-secret session state tracking.
"""
from datetime import datetime, timezone
from typing import Optional, Dict, Any
import keyring
from sqlalchemy.orm import Session

from app.config import settings
from app.database.models import BrowserSession, JobSource, utcnow
from app.core.logging_config import logger

class SessionManager:
    @staticmethod
    def store_credential(service: str, username: str, secret: str) -> bool:
        """Store user credential securely into Windows Credential Manager."""
        try:
            target_service = f"{settings.CREDENTIAL_SERVICE_NAME}:{service}"
            keyring.set_password(target_service, username, secret)
            logger.info("Credentials securely updated in Windows Credential Manager for service '%s', user '%s'", service, username)
            return True
        except Exception as e:
            logger.error("Failed to store credential in Windows Credential Manager: %s", e)
            return False

    @staticmethod
    def get_credential(service: str, username: str) -> Optional[str]:
        """Retrieve user secret securely from Windows Credential Manager."""
        try:
            target_service = f"{settings.CREDENTIAL_SERVICE_NAME}:{service}"
            return keyring.get_password(target_service, username)
        except Exception as e:
            logger.error("Failed to retrieve credential from Windows Credential Manager: %s", e)
            return None

    @staticmethod
    def delete_credential(service: str, username: str) -> bool:
        """Remove credential from Windows Credential Manager."""
        try:
            target_service = f"{settings.CREDENTIAL_SERVICE_NAME}:{service}"
            keyring.delete_password(target_service, username)
            return True
        except Exception as e:
            logger.warning("Failed to delete credential from Windows Credential Manager: %s", e)
            return False

    @staticmethod
    def record_session_activity(db: Session, source_code: str, status: str = "ACTIVE", is_logged_in: bool = False, increment_failure: bool = False) -> BrowserSession:
        """Update non-secret session state and health metadata in database."""
        source = db.query(JobSource).filter(JobSource.code == source_code).first()
        if not source:
            raise ValueError(f"JobSource '{source_code}' not found")

        session_rec = db.query(BrowserSession).filter(BrowserSession.source_id == source.id).first()
        profile_path = str(settings.BROWSER_PROFILES_DIR / source_code)

        if not session_rec:
            session_rec = BrowserSession(
                source_id=source.id,
                session_name=f"{source_code}_profile",
                profile_dir=profile_path,
                status=status,
                is_logged_in=is_logged_in,
                last_active_at=utcnow(),
                failure_count=1 if increment_failure else 0
            )
            db.add(session_rec)
        else:
            session_rec.status = status
            session_rec.is_logged_in = is_logged_in
            session_rec.last_active_at = utcnow()
            if increment_failure:
                session_rec.failure_count += 1
            elif status == "ACTIVE":
                session_rec.failure_count = 0

        db.commit()
        db.refresh(session_rec)
        return session_rec
