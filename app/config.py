"""
Application configuration management using pydantic-settings.
"""
from pathlib import Path
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent

class Settings(BaseSettings):
    # Application Info
    APP_NAME: str = "JobApplicationManager"
    APP_ENV: str = "development"
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = 8088

    # Database
    DATABASE_URL: str = f"sqlite:///{BASE_DIR / 'data' / 'database' / 'job_manager.db'}"

    # Directory Paths
    DATA_DIR: Path = BASE_DIR / "data"
    CV_STORAGE_DIR: Path = BASE_DIR / "data" / "cvs"
    GENERATED_DOCS_DIR: Path = BASE_DIR / "data" / "generated"
    BACKUP_DIR: Path = BASE_DIR / "data" / "backups"
    BROWSER_PROFILES_DIR: Path = BASE_DIR / "data" / "browser_profiles"
    LOG_DIR: Path = BASE_DIR / "logs"

    # Logging
    LOG_LEVEL: str = "INFO"
    LOG_MAX_BYTES: int = 10 * 1024 * 1024  # 10MB
    LOG_BACKUP_COUNT: int = 5

    # AI Provider Settings (Dual-Tier Architecture)
    AI_PROVIDER: str = "llamacpp"
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "qwen3.5:4b"
    OLLAMA_FAST_MODEL: str = "openbmb/minicpm-v4.6:latest"
    LLAMACPP_BASE_URL: str = "http://127.0.0.1:8089/v1"
    LLAMACPP_MODEL: str = "minicpm-v4.6"
    AI_TIMEOUT_SECONDS: float = 60.0
    AI_MAX_RETRIES: int = 3

    # Browser Automation
    BROWSER_HEADLESS: bool = True
    BROWSER_TIMEOUT_MS: int = 30000
    BROWSER_MAX_RETRIES: int = 2
    MAX_SUBMISSIONS_PER_CYCLE: int = 25
    SUBMISSION_DELAY_MIN_SEC: float = 8.0
    SUBMISSION_DELAY_MAX_SEC: float = 15.0
    SUBMISSION_PROOF_DIR: Path = BASE_DIR / "logs" / "submissions"
    SUBMISSION_STOP_BEFORE_SUBMIT: bool = False
    BROWSER_USE_MAX_STEPS: int = 8
    BROWSER_USE_TIMEOUT_SECONDS: float = 90.0

    # Automated Recruiter Email Channel (credentials stored in Windows Credential Manager via keyring)
    EMAIL_ENABLED: bool = False
    EMAIL_SENDER: str = ""
    EMAIL_SMTP_HOST: str = "smtp.gmail.com"
    EMAIL_SMTP_PORT: int = 587
    EMAIL_DAILY_LIMIT: int = 0  # 0 = unlimited in app config (provider limits still apply externally)

    # Windows Credential Manager
    CREDENTIAL_SERVICE_NAME: str = "JobApplicationManager"

    # Scheduler
    SCHEDULER_ENABLED: bool = False
    SEARCH_SCHEDULE_CRON: str = "0 */6 * * *"

    # LangGraph Continuous Agent
    LANGGRAPH_PORT: int = 2025
    AGENT_POLL_INTERVAL_SECONDS: int = 300
    AGENT_MIN_SCORE: float = 70.0
    AGENT_SOURCES: str = "linkedin,indeed,naukri_gulf,foundit"

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )

    def ensure_directories(self) -> None:
        """Ensure all required runtime directories exist."""
        for path in [
            self.DATA_DIR,
            self.CV_STORAGE_DIR,
            self.GENERATED_DOCS_DIR,
            self.BACKUP_DIR,
            self.BROWSER_PROFILES_DIR,
            self.LOG_DIR,
            self.SUBMISSION_PROOF_DIR,
            (BASE_DIR / "data" / "database"),
        ]:
            path.mkdir(parents=True, exist_ok=True)

settings = Settings()
