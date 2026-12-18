"""
Bayt.com UAE & MENA Job Source Connector.
Adapted from job_hunt_system/job_scraper.py into JobSourceConnector architecture.
"""
import re
from typing import Any, Dict, List, Optional
import urllib.parse

from app.browser.connectors.base import JobSourceConnector
from app.core.logging_config import logger


class BaytConnector(JobSourceConnector):
    def __init__(self):
        super().__init__(source_code="bayt", base_url="https://www.bayt.com")

    def build_search_url(self, criteria: Dict[str, Any]) -> str:
        keywords = (criteria.get("keywords") or criteria.get("title") or "procurement").strip()
        location = (criteria.get("location") or "uae").strip().lower()
        kw_slug = re.sub(r"[^a-z0-9]+", "-", keywords.lower()).strip("-") or "jobs"
        loc_slug = re.sub(r"[^a-z0-9]+", "-", location).strip("-") or "uae"
        return f"{self.base_url}/en/{loc_slug}/jobs/{kw_slug}-jobs/"

    async def connect(self) -> bool:
        try:
            page = await self.browser_manager.initialize()
            resp = await page.goto(self.base_url, wait_until="domcontentloaded")
            challenge = await self.browser_manager.check_for_captcha_or_challenge()
            if challenge["challenge_detected"]:
                logger.warning("Bayt presented verification challenge: %s", challenge)
                return False
            return resp is not None and resp.status < 400
        except Exception as e:
            logger.error("Failed to connect to Bayt: %s", e)
            await self.browser_manager.capture_diagnostic("bayt_connect_fail")
            return False

    async def authenticate(self, credentials: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        await page.goto(f"{self.base_url}/en/myworkspace/", wait_until="domcontentloaded")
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
        search_url = self.build_search_url(criteria)
        logger.info("Executing Bayt job search: %s", search_url)

        await page.goto(search_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(1500)

        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            logger.warning("Bayt search blocked by challenge.")
            return []

        jobs: List[Dict[str, Any]] = []
        cards = await page.query_selector_all("li.has-pointer-d, div[data-js-job]")
        for card in cards[:25]:
            try:
                title_elem = await card.query_selector("h2 a, a[data-js-aid='jobTitle']")
                comp_elem = await card.query_selector("div.t-nowrap a, b.jb-company")
                loc_elem = await card.query_selector("span.jb-loc, div.t-mute")

                title = (await title_elem.inner_text()).strip() if title_elem else ""
                comp = (await comp_elem.inner_text()).strip() if comp_elem else ""
                loc = (await loc_elem.inner_text()).strip() if loc_elem else "UAE"
                href = await title_elem.get_attribute("href") if title_elem else ""
                url = urllib.parse.urljoin(self.base_url, href) if href else ""

                if title and comp:
                    jobs.append({
                        "source": "bayt",
                        "title": title,
                        "company": comp,
                        "location": loc,
                        "job_url": url,
                        "description_raw": f"Title: {title} at {comp}. Location: {loc}.",
                    })
            except Exception as e:
                logger.debug("Failed parsing Bayt card: %s", e)

        return jobs

    async def extract_job_details(self, job_url: str) -> Dict[str, Any]:
        page = await self.browser_manager.initialize()
        await page.goto(job_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(1200)

        title_elem = await page.query_selector("h1#job_title, h1")
        comp_elem = await page.query_selector("a.t-bold, div.company-name")
        desc_elem = await page.query_selector("div.card-content, div#job_description")
        return {
            "source": "bayt",
            "job_url": job_url,
            "title": (await title_elem.inner_text()).strip() if title_elem else "",
            "company": (await comp_elem.inner_text()).strip() if comp_elem else "",
            "description_raw": (await desc_elem.inner_text()).strip() if desc_elem else "",
        }

    async def check_session(self) -> Dict[str, Any]:
        return await self.authenticate()
