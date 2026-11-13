"""
Database backup and restore service utilizing SQLite online backup API.
"""
import sqlite3
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional
from app.config import settings
from app.core.logging_config import logger

class BackupService:
    @staticmethod
    def get_backup_dir() -> Path:
        backup_dir = settings.BACKUP_DIR
        backup_dir.mkdir(parents=True, exist_ok=True)
        return backup_dir

    @classmethod
    def create_backup(cls, note: str = "scheduled") -> Path:
        """
        Creates a consistent, point-in-time SQLite backup using sqlite3.Connection.backup()
        which handles active WAL journals and write transactions safely.
        """
        db_file = Path(settings.DATABASE_URL.replace("sqlite:///", ""))
        if not db_file.exists():
            raise FileNotFoundError(f"Database file {db_file} does not exist.")

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_filename = f"job_manager_backup_{timestamp}_{note}.db"
        backup_path = cls.get_backup_dir() / backup_filename

        logger.info("Starting safe database backup to %s...", backup_path)
        
        # Connect to source and target using sqlite3 backup API
        src_conn = sqlite3.connect(str(db_file))
        dst_conn = sqlite3.connect(str(backup_path))
        try:
            with dst_conn:
                src_conn.backup(dst_conn, pages=100)
            logger.info("Database backup created successfully: %s (%d bytes)", backup_path, backup_path.stat().st_size)
        finally:
            dst_conn.close()
            src_conn.close()

        cls.prune_old_backups(max_backups=10)
        return backup_path

    @classmethod
    def restore_backup(cls, backup_path: Path) -> bool:
        """
        Restores database from a verified backup file.
        Verifies backup integrity before replacing active database.
        """
        if not backup_path.exists():
            raise FileNotFoundError(f"Backup file {backup_path} does not exist.")

        # Verify integrity of backup file first
        test_conn = sqlite3.connect(str(backup_path))
        try:
            cursor = test_conn.cursor()
            cursor.execute("PRAGMA integrity_check;")
            res = cursor.fetchone()
            if not res or res[0] != "ok":
                raise ValueError(f"Backup file corrupted: {res}")
        finally:
            test_conn.close()

        db_file = Path(settings.DATABASE_URL.replace("sqlite:///", ""))
        
        # Create a pre-restore safety copy of current db if it exists
        if db_file.exists():
            safety_copy = db_file.with_suffix(".pre_restore.bak")
            shutil.copy2(db_file, safety_copy)

        logger.warning("Restoring database from %s to %s...", backup_path, db_file)
        # Restore using backup API to ensure proper page copy
        dst_conn = sqlite3.connect(str(db_file))
        src_conn = sqlite3.connect(str(backup_path))
        try:
            with dst_conn:
                src_conn.backup(dst_conn, pages=100)
            logger.info("Database successfully restored from %s", backup_path)
            return True
        finally:
            src_conn.close()
            dst_conn.close()

    @classmethod
    def list_backups(cls) -> List[Path]:
        backup_dir = cls.get_backup_dir()
        return sorted(backup_dir.glob("job_manager_backup_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)

    @classmethod
    def prune_old_backups(cls, max_backups: int = 10) -> int:
        backups = cls.list_backups()
        pruned = 0
        if len(backups) > max_backups:
            for b in backups[max_backups:]:
                try:
                    b.unlink()
                    pruned += 1
                except Exception as e:
                    logger.warning("Could not prune backup %s: %s", b, e)
        return pruned
