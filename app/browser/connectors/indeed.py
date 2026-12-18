"""
Indeed Job Source Connector.
Supports discovery, extraction, session verification, and assisted application workflow.
"""
import urllib.parse
from typing import Dict, Any, List, Optional
from app.browser.connectors.base import JobSourceConnector
from app.core.logging_config import logger

class IndeedConnector(JobSourceConnector):
    def __init__(self):
        super().__init__(source_code="indeed", base_url="https://www.indeed.com")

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
            if (resp and resp.status >= 400) or "blocked" in title.lower() or "access denied" in title.lower():
                self.last_access_error = f"HTTP {resp.status if resp else 'unknown'} ({title or 'Blocked'})"
                logger.warning("Indeed connection blocked: %s", self.last_access_error)
                return False
            return resp is not None and resp.status < 400
        except Exception as e:
            self.last_access_error = f"{type(e).__name__}: {e}"
            logger.error("Failed to connect to Indeed: %s", e)
            await self.browser_manager.capture_diagnostic("indeed_connect_fail")
            return False

    async def authenticate(self, credentials: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        resp = await page.goto("https://myjobs.indeed.com", wait_until="domcontentloaded")
        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "reason": "Cloudflare / Bot Challenge"}

        current_url = page.url or ""
        parsed = urllib.parse.urlparse(current_url)
        host = (parsed.netloc or "").lower()
        path = (parsed.path or "").lower()
        title = (await page.title() or "").lower()
        content = (await page.content() or "").lower()

        if (resp and resp.status >= 400) or "blocked" in title or "access denied" in title:
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "reason": f"HTTP {resp.status if resp else 'unknown'} ({title})"}

        if "secure.indeed.com" in host or any(m in path for m in ("/auth", "/login", "/account/login")):
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Redirected to auth"}

        if any(marker in content for marker in ("sign in", "log in", "create an account")):
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Login prompt visible"}

        positive_markers = ("sign out", "log out", "account settings", "my jobs", "email address")
        if any(marker in content for marker in positive_markers):
            self.is_authenticated = True
            return {"authenticated": True, "user": "Session active"}

        self.is_authenticated = False
        return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "No authenticated account markers"}

    async def search_jobs(self, criteria: Dict[str, Any]) -> List[Dict[str, Any]]:
        self.last_access_error = None
        page = await self.browser_manager.initialize()
        keywords = criteria.get("keywords") or criteria.get("title", "")
        location = criteria.get("location", "")

        query = urllib.parse.urlencode({"q": keywords, "l": location})
        search_url = f"{self.base_url}/jobs?{query}"
        logger.info("Executing Indeed job search: %s", search_url)

        resp = await page.goto(search_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            self.last_access_error = f"Verification challenge: {challenge.get('indicators')}"
            logger.warning("Indeed search blocked by Cloudflare verification.")
            return []

        title = (await page.title() or "").strip()
        if (resp and resp.status >= 400) or "blocked" in title.lower() or "access denied" in title.lower():
            self.last_access_error = f"HTTP {resp.status if resp else 'unknown'} ({title or 'Blocked'})"
            logger.warning("Indeed search blocked: %s", self.last_access_error)
            return []

        jobs = []
        cards = await page.query_selector_all("div.job_seen_beacon, td.resultContent")
        for card in cards[:25]:
            try:
                title_elem = await card.query_selector("h2.jobTitle, a.jcs-JobTitle")
                comp_elem = await card.query_selector("span[data-testid='company-name']")
                loc_elem = await card.query_selector("div[data-testid='text-location']")
                link_elem = await card.query_selector("a.jcs-JobTitle")

                title = (await title_elem.inner_text()).strip() if title_elem else ""
                comp = (await comp_elem.inner_text()).strip() if comp_elem else ""
                loc = (await loc_elem.inner_text()).strip() if loc_elem else ""
                href = await link_elem.get_attribute("href") if link_elem else ""
                full_url = f"{self.base_url}{href}" if href.startswith("/") else href

                if title and comp:
                    jobs.append({
                        "source": "indeed",
                        "title": title,
                        "company": comp,
                        "location": loc,
                        "job_url": full_url,
                        "description_raw": f"Title: {title} at {comp}. Location: {loc}."
                    })
            except Exception as e:
                logger.debug("Failed parsing Indeed job card: %s", e)

        logger.info("Discovered %d jobs on Indeed for criteria: %s", len(jobs), criteria)
        return jobs

    async def extract_job_details(self, job_url: str) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        await page.goto(job_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(1500)

        title_elem = await page.query_selector("h1.jobsearch-JobInfoHeader-title")
        comp_elem = await page.query_selector("div[data-company-name='true']")
        desc_elem = await page.query_selector("div#jobDescriptionText")

        return {
            "source": "indeed",
            "job_url": job_url,
            "title": (await title_elem.inner_text()).strip() if title_elem else "",
            "company": (await comp_elem.inner_text()).strip() if comp_elem else "",
            "description_raw": (await desc_elem.inner_text()).strip() if desc_elem else ""
        }

    async def check_session(self) -> Dict[str, Any]:
        return await self.authenticate()
