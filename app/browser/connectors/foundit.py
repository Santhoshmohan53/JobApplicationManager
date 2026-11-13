"""
Foundit (formerly Monster Gulf) Job Source Connector.
Supports discovery, extraction, session verification, and assisted application workflow.
"""
import urllib.parse
from typing import Dict, Any, List, Optional
from app.browser.connectors.base import JobSourceConnector
from app.core.logging_config import logger

class FounditConnector(JobSourceConnector):
    def __init__(self):
        super().__init__(source_code="foundit", base_url="https://www.founditgulf.com")

    async def connect(self) -> bool:
        try:
            page = await self.browser_manager.initialize()
            resp = await page.goto(self.base_url, wait_until="domcontentloaded")
            challenge = await self.browser_manager.check_for_captcha_or_challenge()
            if challenge["challenge_detected"]:
                logger.warning("Foundit presented verification challenge: %s", challenge)
                return False
            return resp is not None and resp.status < 400
        except Exception as e:
            logger.error("Failed to connect to Foundit: %s", e)
            await self.browser_manager.capture_diagnostic("foundit_connect_fail")
            return False

    async def authenticate(self, credentials: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        await page.goto(f"{self.base_url}/seeker/profile", wait_until="domcontentloaded")
        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            return {"authenticated": False, "requires_manual_login": True, "reason": "Bot challenge"}

        content = await page.content()
        if "login" not in content.lower() and "sign in" not in content.lower():
            self.is_authenticated = True
            return {"authenticated": True, "user": "Session active"}
        return {"authenticated": False, "requires_manual_login": True}

    async def search_jobs(self, criteria: Dict[str, Any]) -> List[Dict[str, Any]]:
        page = await self.browser_manager.initialize()
        keywords = criteria.get("keywords") or criteria.get("title", "")
        location = criteria.get("location", "")

        query = urllib.parse.urlencode({"query": keywords, "locations": location})
        search_url = f"{self.base_url}/srp/results?{query}"
        logger.info("Executing Foundit job search: %s", search_url)

        await page.goto(search_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            logger.warning("Foundit search blocked by challenge.")
            return []

        jobs = []
        cards = await page.query_selector_all("div.srpResultCard")
        for card in cards[:25]:
            try:
                title_elem = await card.query_selector("div.jobTitle")
                comp_elem = await card.query_selector("div.companyName")
                loc_elem = await card.query_selector("div.location")
                link_elem = await card.query_selector("a")

                title = (await title_elem.inner_text()).strip() if title_elem else ""
                comp = (await comp_elem.inner_text()).strip() if comp_elem else ""
                loc = (await loc_elem.inner_text()).strip() if loc_elem else ""
                url = await link_elem.get_attribute("href") if link_elem else ""

                if title and comp:
                    jobs.append({
                        "source": "foundit",
                        "title": title,
                        "company": comp,
                        "location": loc,
                        "job_url": url,
                        "description_raw": f"Title: {title} at {comp}. Location: {loc}."
                    })
            except Exception as e:
                logger.debug("Failed parsing Foundit job card: %s", e)

        logger.info("Discovered %d jobs on Foundit for criteria: %s", len(jobs), criteria)
        return jobs

    async def extract_job_details(self, job_url: str) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        await page.goto(job_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(1500)

        title_elem = await page.query_selector("h1.jobTitle")
        comp_elem = await page.query_selector("div.companyName")
        desc_elem = await page.query_selector("div.jobDescription")

        return {
            "source": "foundit",
            "job_url": job_url,
            "title": (await title_elem.inner_text()).strip() if title_elem else "",
            "company": (await comp_elem.inner_text()).strip() if comp_elem else "",
            "description_raw": (await desc_elem.inner_text()).strip() if desc_elem else ""
        }

    async def check_session(self) -> Dict[str, Any]:
        return await self.authenticate()
