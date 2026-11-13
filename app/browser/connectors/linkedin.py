"""
LinkedIn Job Source Connector.
Supports discovery, extraction, session verification, and assisted application preparation.
"""
import urllib.parse
from typing import Dict, Any, List, Optional
from app.browser.connectors.base import JobSourceConnector
from app.core.logging_config import logger

class LinkedInConnector(JobSourceConnector):
    def __init__(self):
        super().__init__(source_code="linkedin", base_url="https://www.linkedin.com")

    async def connect(self) -> bool:
        """Navigate to LinkedIn jobs portal and verify page load."""
        try:
            page = await self.browser_manager.initialize()
            resp = await page.goto(f"{self.base_url}/jobs", wait_until="domcontentloaded")
            challenge = await self.browser_manager.check_for_captcha_or_challenge()
            if challenge["challenge_detected"]:
                logger.warning("LinkedIn presented verification checkpoint: %s", challenge)
                return False
            return resp is not None and resp.status < 400
        except Exception as e:
            logger.error("Failed to connect to LinkedIn: %s", e)
            await self.browser_manager.capture_diagnostic("linkedin_connect_fail")
            return False

    async def authenticate(self, credentials: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """Verify if current browser profile is authenticated on LinkedIn."""
        page = await self.browser_manager.initialize()
        await page.goto(f"{self.base_url}/feed", wait_until="domcontentloaded")
        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            return {"authenticated": False, "requires_manual_login": True, "reason": "Security Checkpoint"}

        current_url = page.url
        if "/feed" in current_url:
            self.is_authenticated = True
            return {"authenticated": True, "user": "Session active"}
        return {"authenticated": False, "requires_manual_login": True, "current_url": current_url}

    async def search_jobs(self, criteria: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Search job postings matching criteria via LinkedIn public/logged-in search."""
        page = await self.browser_manager.initialize()
        keywords = criteria.get("keywords") or criteria.get("title", "")
        location = criteria.get("location", "")

        query = urllib.parse.urlencode({"keywords": keywords, "location": location})
        search_url = f"{self.base_url}/jobs/search?{query}"
        logger.info("Executing LinkedIn job search: %s", search_url)

        await page.goto(search_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)

        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            logger.warning("LinkedIn search blocked by verification challenge.")
            return []

        # Extract listings from DOM
        jobs = []
        cards = await page.query_selector_all("div.base-card, li.jobs-search-results__list-item")
        for card in cards[:25]:
            try:
                title_elem = await card.query_selector(".base-search-card__title, .job-card-list__title")
                company_elem = await card.query_selector(".base-search-card__subtitle, .job-card-container__company-name")
                loc_elem = await card.query_selector(".job-search-card__location, .job-card-container__metadata-item")
                link_elem = await card.query_selector("a.base-card__full-link, a.job-card-list__title")

                title = (await title_elem.inner_text()).strip() if title_elem else ""
                company = (await company_elem.inner_text()).strip() if company_elem else ""
                loc = (await loc_elem.inner_text()).strip() if loc_elem else ""
                url = await link_elem.get_attribute("href") if link_elem else ""

                if title and company:
                    jobs.append({
                        "source": "linkedin",
                        "title": title,
                        "company": company,
                        "location": loc,
                        "job_url": url,
                        "description_raw": f"Job Title: {title} at {company}. Location: {loc}."
                    })
            except Exception as e:
                logger.debug("Failed parsing individual LinkedIn card: %s", e)

        logger.info("Discovered %d jobs on LinkedIn for criteria: %s", len(jobs), criteria)
        return jobs

    async def extract_job_details(self, job_url: str) -> Dict[str, Any]:
        """Navigate to job URL and extract full description and metadata."""
        page = await self.browser_manager.initialize()
        await page.goto(job_url, wait_until="domcontentloaded")
        await page.wait_for_timeout(1500)

        title_elem = await page.query_selector("h1.top-card-layout__title, h2.jobs-details-top-card__job-title")
        comp_elem = await page.query_selector("a.topcard__org-name-link, span.jobs-details-top-card__company-url")
        desc_elem = await page.query_selector("div.show-more-less-html__markup, div.jobs-description__content")

        return {
            "source": "linkedin",
            "job_url": job_url,
            "title": (await title_elem.inner_text()).strip() if title_elem else "",
            "company": (await comp_elem.inner_text()).strip() if comp_elem else "",
            "description_raw": (await desc_elem.inner_text()).strip() if desc_elem else ""
        }

    async def check_session(self) -> Dict[str, Any]:
        return await self.authenticate()
