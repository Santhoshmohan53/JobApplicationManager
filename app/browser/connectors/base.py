"""
Base Job Source Connector interface.
Defines required primitives for platform connection, authentication, job search,
detail extraction, and session status.
"""
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from app.browser.browser_manager import BrowserManager, is_platform_in_cooldown
from app.core.logging_config import logger

class JobSourceConnector(ABC):
    def __init__(self, source_code: str, base_url: str):
        self.source_code = source_code
        self.base_url = base_url
        self.browser_manager = BrowserManager(profile_name=source_code)
        self.is_authenticated = False
        self.last_access_error: Optional[str] = None
        self.last_refusal: Optional[Dict[str, Any]] = None

    def _check_cooldown_before_connect(self) -> bool:
        """Return False and set last_access_error if platform is in refusal cooldown."""
        cooldown = is_platform_in_cooldown(self.source_code)
        if cooldown:
            self.last_refusal = {"refused": True, **cooldown}
            self.last_access_error = f"Platform refusal cooldown ({cooldown['remaining_seconds']}s left): {cooldown['reason']}"
            logger.warning("Skipping '%s' during refusal cooldown: %s", self.source_code, self.last_access_error)
            return False
        return True

    async def _guard_page_access(self, response_status: Optional[int] = None) -> bool:
        """Check for platform refusal and verification challenges; return True if clear."""
        refusal = await self.browser_manager.check_for_platform_refusal(response_status=response_status)
        if refusal.get("refused"):
            self.last_refusal = refusal
            self.last_access_error = refusal["reason"]
            return False
        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge.get("challenge_detected"):
            self.last_access_error = f"Verification challenge: {challenge.get('indicators')}"
            return False
        return True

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
