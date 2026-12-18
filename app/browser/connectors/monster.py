"""
Monster Jobs Source Connector.
Implements the common JobSourceConnector interface for monster.com.
"""
import urllib.parse
from typing import Dict, Any, List, Optional
from app.browser.connectors.base import JobSourceConnector
from app.core.logging_config import logger


class MonsterConnector(JobSourceConnector):
    def __init__(self):
        super().__init__(source_code="monster", base_url="https://www.monster.com")

    async def connect(self) -> bool:
        self.last_access_error = None
        self.last_refusal = None
        if not self._check_cooldown_before_connect():
            return False
        try:
            page = await self.browser_manager.initialize()
            resp = await page.goto(self.base_url, wait_until="domcontentloaded")
            if not await self._guard_page_access(resp.status if resp else None):
                return False
            title = (await page.title() or "").strip()
            status = resp.status if resp else None
            if status is not None and status >= 400:
                self.last_access_error = f"HTTP {status} ({title or 'Access Blocked'})"
                logger.warning("Monster connection blocked: %s", self.last_access_error)
                return False
            return resp is not None
        except Exception as e:
            self.last_access_error = f"{type(e).__name__}: {e}"
            logger.error("Failed to connect to Monster: %s", e)
            await self.browser_manager.capture_diagnostic("monster_connect_fail")
            return False

    async def authenticate(self, credentials: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        resp = await page.goto(f"{self.base_url}/profile", wait_until="domcontentloaded")
        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            self.is_authenticated = False
            self.last_access_error = f"Verification challenge: {challenge.get('indicators')}"
            return {"authenticated": False, "requires_manual_login": True, "reason": self.last_access_error}

        current_url = page.url or ""
        path = (urllib.parse.urlparse(current_url).path or "").lower()
        title = (await page.title() or "").strip()
        status = resp.status if resp else None
        if (status is not None and status >= 400) or "access denied" in title.lower() or "blocked" in title.lower():
            self.is_authenticated = False
            self.last_access_error = f"HTTP {status or 'unknown'} ({title or 'Blocked'})"
            return {"authenticated": False, "requires_manual_login": True, "reason": self.last_access_error}

        if any(m in path for m in ("/login", "/signin", "/auth")):
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Redirected to login"}

        content = (await page.content() or "").lower()
        if any(m in content for m in ("sign in", "log in")):
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Login prompt visible"}

        positive_markers = ("sign out", "log out", "logout", "my profile", "account settings")
        if any(m in content for m in positive_markers):
            self.is_authenticated = True
            return {"authenticated": True, "user": "Session active"}
        self.is_authenticated = False
        return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "No authenticated account markers"}

    async def search_jobs(self, criteria: Dict[str, Any]) -> List[Dict[str, Any]]:
        self.last_access_error = None
        page = await self.browser_manager.initialize()
        keywords = criteria.get("keywords") or criteria.get("title", "")
        location = criteria.get("location", "")

        query = urllib.parse.urlencode({"q": keywords, "where": location})
        search_url = f"{self.base_url}/jobs/search?{query}"
        logger.info("Executing Monster job search: %s", search_url)

        resp = await page.goto(search_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            self.last_access_error = f"Verification challenge: {challenge.get('indicators')}"
            logger.warning("Monster search blocked by challenge.")
            return []

        title = (await page.title() or "").strip()
        status = resp.status if resp else None
        if (status is not None and status >= 400) or "access denied" in title.lower() or "blocked" in title.lower():
            self.last_access_error = f"HTTP {status or 'unknown'} ({title or 'Blocked'})"
            logger.warning("Monster search blocked: %s", self.last_access_error)
            return []

        jobs = []
        cards = await page.query_selector_all("article[data-testid='svx_jobCard'], div[data-testid='svx_jobCard'], section.card-content")
        for card in cards[:25]:
            try:
                title_elem = await card.query_selector("a[data-testid='jobTitle'], h2.title a, h3 a")
                comp_elem = await card.query_selector("span[data-testid='company'], div.company span")
                loc_elem = await card.query_selector("span[data-testid='jobDetailLocation'], div.location span")

                job_title = (await title_elem.inner_text()).strip() if title_elem else ""
                company = (await comp_elem.inner_text()).strip() if comp_elem else ""
                loc = (await loc_elem.inner_text()).strip() if loc_elem else ""
                href = await title_elem.get_attribute("href") if title_elem else ""
                full_url = f"{self.base_url}{href}" if href and href.startswith("/") else (href or "")

                if job_title and company and full_url:
                    jobs.append({
                        "source": "monster",
                        "title": job_title,
                        "company": company,
                        "location": loc,
                        "job_url": full_url,
                        "description_raw": f"Title: {job_title} at {company}. Location: {loc}."
                    })
            except Exception as e:
                logger.debug("Failed parsing Monster job card: %s", e)

        logger.info("Discovered %d jobs on Monster for criteria: %s", len(jobs), criteria)
        return jobs

    async def extract_job_details(self, job_url: str) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        await page.goto(job_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(1500)

        title_elem = await page.query_selector("h1[data-testid='jobTitle'], h1")
        comp_elem = await page.query_selector("[data-testid='company'], .company")
        desc_elem = await page.query_selector("[data-testid='svx_jobDescription'], #JobDescription, div.job-description")

        return {
            "source": "monster",
            "job_url": job_url,
            "title": (await title_elem.inner_text()).strip() if title_elem else "",
            "company": (await comp_elem.inner_text()).strip() if comp_elem else "",
            "description_raw": (await desc_elem.inner_text()).strip() if desc_elem else ""
        }

    async def check_session(self) -> Dict[str, Any]:
        return await self.authenticate()
