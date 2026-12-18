"""
Naukri Gulf Job Source Connector.
Supports discovery, extraction, session verification, and assisted application workflow.
"""
import urllib.parse
from typing import Dict, Any, List, Optional
from app.browser.connectors.base import JobSourceConnector
from app.core.logging_config import logger

class NaukriGulfConnector(JobSourceConnector):
    def __init__(self):
        super().__init__(source_code="naukri_gulf", base_url="https://www.naukrigulf.com")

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
            return resp is not None and resp.status < 400
        except Exception as e:
            logger.error("Failed to connect to Naukri Gulf: %s", e)
            await self.browser_manager.capture_diagnostic("naukri_connect_fail")
            return False

    async def authenticate(self, credentials: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        await page.goto(self.base_url, wait_until="domcontentloaded", timeout=30000)
        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "reason": "Bot challenge"}

        current_url = page.url or ""
        path = (urllib.parse.urlparse(current_url).path or "").lower()
        if any(m in path for m in ("/jobseeker/login", "/login")):
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Redirected to login"}

        logged_in_cookie = None
        try:
            if self.browser_manager.context:
                cookies = await self.browser_manager.context.cookies([self.base_url])
                logged_in_cookie = next((c for c in cookies if c.get("name") == "isJsLoggedIn" and c.get("value") in ("1", "true", "True")), None)
        except Exception:
            pass

        content = (await page.content() or "").lower()
        if logged_in_cookie or "logout" in content or "sign out" in content or "/mnjuser/" in path:
            self.is_authenticated = True
            return {"authenticated": True, "user": "Session active"}
        self.is_authenticated = False
        return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Missing logged-in cookie or logout marker"}

    async def search_jobs(self, criteria: Dict[str, Any]) -> List[Dict[str, Any]]:
        page = await self.browser_manager.initialize()
        keywords = criteria.get("keywords") or criteria.get("title", "")
        location = criteria.get("location", "")

        query = urllib.parse.urlencode({"keyword": keywords, "location": location})
        search_url = f"{self.base_url}/jobs-in-gulf?{query}"
        logger.info("Executing Naukri Gulf job search: %s", search_url)

        await page.goto(search_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            logger.warning("Naukri Gulf search blocked by challenge.")
            return []

        jobs = []
        cards = await page.query_selector_all("div.srp-tuple, div.job-tuple")
        for card in cards[:25]:
            try:
                title_elem = await card.query_selector("a.title, h2.title")
                comp_elem = await card.query_selector("a.company-name, span.company-name")
                loc_elem = await card.query_selector("span.location, li.location")

                title = (await title_elem.inner_text()).strip() if title_elem else ""
                comp = (await comp_elem.inner_text()).strip() if comp_elem else ""
                loc = (await loc_elem.inner_text()).strip() if loc_elem else ""
                url = await title_elem.get_attribute("href") if title_elem else ""

                if title and comp:
                    jobs.append({
                        "source": "naukri_gulf",
                        "title": title,
                        "company": comp,
                        "location": loc,
                        "job_url": url,
                        "description_raw": f"Title: {title} at {comp}. Location: {loc}."
                    })
            except Exception as e:
                logger.debug("Failed parsing Naukri Gulf card: %s", e)

        logger.info("Discovered %d jobs on Naukri Gulf for criteria: %s", len(jobs), criteria)
        return jobs

    async def extract_job_details(self, job_url: str) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        await page.goto(job_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(1500)

        title_elem = await page.query_selector("h1.job-title")
        comp_elem = await page.query_selector("a.company-name")
        desc_elem = await page.query_selector("section.job-desc, div.jd-container")

        return {
            "source": "naukri_gulf",
            "job_url": job_url,
            "title": (await title_elem.inner_text()).strip() if title_elem else "",
            "company": (await comp_elem.inner_text()).strip() if comp_elem else "",
            "description_raw": (await desc_elem.inner_text()).strip() if desc_elem else ""
        }

    async def check_session(self) -> Dict[str, Any]:
        return await self.authenticate()
