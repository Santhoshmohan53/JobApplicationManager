"""
Session and Credential Manager using Windows Credential Manager (keyring)
and SQLite non-secret session state tracking.
"""
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, Any
import keyring
from sqlalchemy.orm import Session

from app.browser.browser_manager import ProfileOwnershipError, resolve_profile_dir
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
    def verify_session_ownership(db: Session, source_code: str, profile_dir: Optional[Path] = None) -> Path:
        """Verify canonical profile directory and ensure no other JobSource owns it."""
        canonical_dir = (profile_dir or resolve_profile_dir(source_code)).resolve()
        source = db.query(JobSource).filter(JobSource.code == source_code).first()
        if not source:
            raise ValueError(f"JobSource '{source_code}' not found")

        conflict = (
            db.query(BrowserSession)
            .filter(
                BrowserSession.profile_dir == str(canonical_dir),
                BrowserSession.source_id != source.id,
            )
            .first()
        )
        if conflict:
            raise ProfileOwnershipError(
                f"Profile directory {canonical_dir} is already owned by source_id={conflict.source_id}."
            )
        return canonical_dir

    @staticmethod
    def record_session_activity(
        db: Session,
        source_code: str,
        status: str = "ACTIVE",
        is_logged_in: bool = False,
        increment_failure: bool = False,
    ) -> BrowserSession:
        """Update non-secret session state and health metadata in database."""
        source = db.query(JobSource).filter(JobSource.code == source_code).first()
        if not source:
            raise ValueError(f"JobSource '{source_code}' not found")

        profile_path = str(SessionManager.verify_session_ownership(db, source_code))
        session_rec = db.query(BrowserSession).filter(BrowserSession.source_id == source.id).first()

        if not session_rec:
            session_rec = BrowserSession(
                source_id=source.id,
                session_name=f"{source_code}_profile",
                profile_dir=profile_path,
                status=status,
                is_logged_in=is_logged_in,
                last_active_at=utcnow(),
                failure_count=1 if increment_failure else 0,
            )
            db.add(session_rec)
        else:
            session_rec.profile_dir = profile_path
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

    @staticmethod
    def record_verified_session(
        db: Session,
        source_code: str,
        auth_result: Dict[str, Any],
    ) -> BrowserSession:
        """Persist session login state strictly from an actual authentication verification result."""
        authenticated = bool(auth_result.get("authenticated") is True)
        if authenticated:
            return SessionManager.record_session_activity(
                db,
                source_code=source_code,
                status="ACTIVE",
                is_logged_in=True,
                increment_failure=False,
            )

        reason = str(auth_result.get("reason") or "").lower()
        status = "ERROR" if any(k in reason for k in ("challenge", "checkpoint", "blocked", "access denied")) else "EXPIRED"
        return SessionManager.record_session_activity(
            db,
            source_code=source_code,
            status=status,
            is_logged_in=False,
            increment_failure=True,
        )

    @staticmethod
    async def verify_and_record_live_session(
        db: Optional[Session],
        source_code: str,
        connector: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Run connector.check_session() and record verified login state in DB if provided."""
        owns_connector = connector is None
        if owns_connector:
            from app.applications.submission_manager import CONNECTOR_REGISTRY
            from app.browser.connectors.monster import MonsterConnector

            registry = {**CONNECTOR_REGISTRY, "monster": MonsterConnector}
            connector_cls = registry.get(source_code)
            if not connector_cls:
                raise ValueError(f"Unsupported source '{source_code}'")
            connector = connector_cls()

        try:
            auth_result = await connector.check_session()
        finally:
            if owns_connector:
                await connector.close()

        if db is not None:
            SessionManager.record_verified_session(db, source_code, auth_result)
        return auth_result
