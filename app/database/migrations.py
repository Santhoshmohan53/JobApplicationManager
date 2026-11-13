"""
Database migration and seed management.
"""
from app.database.database import engine, init_db, check_database_integrity, SessionLocal
from app.database.repositories import JobSourceRepository
from app.core.logging_config import logger

def run_migrations():
    """Run database table creation, apply pragmas and seed essential sources."""
    logger.info("Initializing database schema...")
    init_db()

    with SessionLocal() as db:
        logger.info("Seeding default job sources (linkedin, indeed, naukri_gulf, foundit)...")
        JobSourceRepository.ensure_default_sources(db)

    integrity = check_database_integrity()
    logger.info("Database integrity verification: %s", integrity)
    if integrity["integrity_check"] != "OK":
        raise RuntimeError(f"Database integrity check failed: {integrity}")
    logger.info("Database initialized and verified successfully.")
    return integrity

if __name__ == "__main__":
    run_migrations()
