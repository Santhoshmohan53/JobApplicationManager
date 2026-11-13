"""
Database engine, session management, and SQLite safety configuration.
"""
import sqlite3
from contextlib import contextmanager
from typing import Generator
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from app.config import settings

Base = declarative_base()

def _enable_sqlite_pragmas(dbapi_connection, connection_record):
    """Enforce foreign keys, WAL mode, synchronous=NORMAL, and busy_timeout on SQLite connections."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.close()

# Ensure target directory exists before engine creates DB
settings.ensure_directories()

engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False},
    echo=False
)

event.listen(engine, "connect", _enable_sqlite_pragmas)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency for obtaining a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

@contextmanager
def get_db_context() -> Generator[Session, None, None]:
    """Context manager for obtaining a database session with automatic commit/rollback."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

def check_database_integrity() -> dict:
    """Run SQLite integrity check and foreign key check."""
    results = {"integrity_check": "FAILED", "foreign_key_violations": []}
    with engine.connect() as conn:
        raw_conn = conn.connection.dbapi_connection
        cursor = raw_conn.cursor()
        try:
            cursor.execute("PRAGMA integrity_check;")
            integrity_rows = cursor.fetchall()
            if integrity_rows and integrity_rows[0][0] == "ok":
                results["integrity_check"] = "OK"
            else:
                results["integrity_check"] = [row[0] for row in integrity_rows]

            cursor.execute("PRAGMA foreign_key_check;")
            fk_violations = cursor.fetchall()
            results["foreign_key_violations"] = fk_violations
        finally:
            cursor.close()
    return results

def init_db():
    """Create all tables."""
    from app.database import models  # Ensure all models are registered
    Base.metadata.create_all(bind=engine)
