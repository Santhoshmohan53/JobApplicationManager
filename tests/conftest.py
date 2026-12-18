"""
Global pytest fixtures guaranteeing complete database isolation.
Redirects DATABASE_URL and browser profile test runs away from production
data/database/job_manager.db before any app module initializes SQLAlchemy.
"""
import os
import shutil
import tempfile
from pathlib import Path
import pytest

_TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="jam_pytest_"))
_TEST_DB_PATH = _TEST_TMP_DIR / "test_job_manager.db"

# Must be set before importing app.config / app.database.database
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH.as_posix()}"
os.environ["LOG_DIR"] = str(_TEST_TMP_DIR / "logs")
os.environ["GENERATED_DOCS_DIR"] = str(_TEST_TMP_DIR / "generated")
os.environ["SUBMISSION_PROOF_DIR"] = str(_TEST_TMP_DIR / "submissions")
os.environ["BROWSER_PROFILES_DIR"] = str(_TEST_TMP_DIR / "browser_profiles")
os.environ["SUBMISSION_STOP_BEFORE_SUBMIT"] = "true"


@pytest.fixture(scope="session", autouse=True)
def _isolated_test_database():
    """Initialize schema & default sources on the isolated temp SQLite database."""
    from app.config import settings
    from app.database.migrations import run_migrations

    assert "job_manager.db" not in str(settings.DATABASE_URL) or "jam_pytest_" in str(settings.DATABASE_URL), (
        f"Refusing to run pytest against non-isolated database URL: {settings.DATABASE_URL}"
    )
    settings.ensure_directories()
    run_migrations()
    yield
    from app.database.database import engine
    engine.dispose()
    shutil.rmtree(_TEST_TMP_DIR, ignore_errors=True)
