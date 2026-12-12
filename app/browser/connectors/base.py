"""
Base Job Source Connector interface.
Defines required primitives for platform connection, authentication, job search,
detail extraction, and session status.
"""
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from app.browser.browser_manager import BrowserManager
from app.core.logging_config import logger

class JobSourceConnector(ABC):
    def __init__(self, source_code: str, base_url: str):
        self.source_code = source_code
        self.base_url = base_url
        self.browser_manager = BrowserManager(profile_name=source_code)
        self.is_authenticated = False
        self.last_access_error: Optional[str] = None

    @abstractmethod
    async def connect(self) -> bool:
        """Establish connection to the job board and verify accessibility."""
        pass

    @abstractmethod
    async def authenticate(self, credentials: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """Authenticate user session or detect existing logged-in session."""
        pass

    @abstractmethod
    async def search_jobs(self, criteria: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Search job listings matching specified criteria."""
        pass

    @abstractmethod
    async def extract_job_details(self, job_url: str) -> Dict[str, Any]:
        """Navigate to specific job posting and extract structured fields."""
        pass

    @abstractmethod
    async def check_session(self) -> Dict[str, Any]:
        """Verify if stored session is still valid and active."""
        pass

    async def submit_application(
        self,
        application_id: str,
        job_url: str,
        job_title: str,
        company: str,
        candidate: Dict[str, Any],
        resume_path: Optional[str] = None,
        cover_letter: Optional[str] = None,
        drafted_answers: Optional[List[Dict[str, str]]] = None,
    ):
        """Execute automated browser submission using this connector's persistent profile."""
        from app.browser.applicator import PlatformApplicator

        applicator = PlatformApplicator(source_code=self.source_code)
        return await applicator.submit(
            application_id=application_id,
            job_url=job_url,
            job_title=job_title,
            company=company,
            candidate=candidate,
            resume_path=resume_path,
            cover_letter=cover_letter,
            drafted_answers=drafted_answers,
        )

    async def close(self):
        """Release browser resources."""
        await self.browser_manager.close()
