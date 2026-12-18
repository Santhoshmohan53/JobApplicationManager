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
        self.last_access_error = None
        self.last_refusal = None
        if not self._check_cooldown_before_connect():
            return False
        try:
            page = await self.browser_manager.initialize(headless=False)
            resp = await page.goto(self.base_url, wait_until="domcontentloaded")
            if not await self._guard_page_access(resp.status if resp else None):
                return False
            title = (await page.title() or "").strip()
            if (resp and resp.status >= 400) or "access denied" in title.lower():
                self.last_access_error = f"HTTP {resp.status if resp else 'unknown'} ({title or 'Access Denied'})"
                logger.warning("Foundit connection blocked: %s", self.last_access_error)
                return False
            return resp is not None and resp.status < 400
        except Exception as e:
            self.last_access_error = f"{type(e).__name__}: {e}"
            logger.error("Failed to connect to Foundit: %s", e)
            await self.browser_manager.capture_diagnostic("foundit_connect_fail")
            return False

    async def authenticate(self, credentials: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        page = await self.browser_manager.initialize(headless=False)
        resp = await page.goto(f"{self.base_url}/seeker/profile", wait_until="domcontentloaded")
        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "reason": "Bot challenge"}

        current_url = page.url or ""
        path = (urllib.parse.urlparse(current_url).path or "").lower()
        title = (await page.title() or "").lower()
        content = (await page.content() or "").lower()
        if (resp and resp.status >= 400) or "access denied" in title or "access denied" in content:
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "reason": f"HTTP {resp.status if resp else 'unknown'} / Access Denied"}

        if any(m in path for m in ("/rio/login", "/login")):
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Redirected to login"}

        if "login" not in content and "sign in" not in content and (path.startswith("/seeker/profile") or "logout" in content or "sign out" in content):
            self.is_authenticated = True
            return {"authenticated": True, "user": "Session active"}
        self.is_authenticated = False
        return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "No authenticated profile markers"}

    async def search_jobs(self, criteria: Dict[str, Any]) -> List[Dict[str, Any]]:
        self.last_access_error = None
        page = await self.browser_manager.initialize(headless=False)
        keywords = criteria.get("keywords") or criteria.get("title", "")
        location = criteria.get("location", "")

        query = urllib.parse.urlencode({"query": keywords, "locations": location})
        search_url = f"{self.base_url}/srp/results?{query}"
        logger.info("Executing Foundit job search: %s", search_url)

        resp = await page.goto(search_url, wait_until="domcontentloaded")
        try:
            await page.locator("div.cardContainer[id], div.srpResultCardContainer, div.srpResultCard").first.wait_for(state="visible", timeout=8000)
        except Exception:
            await page.wait_for_timeout(2000)

        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            self.last_access_error = f"Verification challenge: {challenge.get('indicators')}"
            logger.warning("Foundit search blocked by challenge.")
            return []

        page_title = (await page.title() or "").strip()
        if (resp and resp.status >= 400) or "access denied" in page_title.lower():
            self.last_access_error = f"HTTP {resp.status if resp else 'unknown'} ({page_title or 'Access Denied'})"
            logger.warning("Foundit search blocked: %s", self.last_access_error)
            return []

        jobs = []
        cards = await page.query_selector_all("div.cardContainer[id]")
        if not cards:
            cards = await page.query_selector_all("div.srpResultCardContainer")
        for card in cards[:25]:
            try:
                raw_lines = [ln.strip() for ln in (await card.inner_text()).splitlines() if ln.strip()]
                card_id = (await card.get_attribute("id") or "").strip()
                if not card_id:
                    inner = await card.query_selector("div.cardContainer[id]")
                    card_id = (await inner.get_attribute("id") or "").strip() if inner else ""

                title_elem = await card.query_selector("div.jobTitle, h2, a[href*='/job/']")
                comp_elem = await card.query_selector("div.companyName, span.companyName")
                loc_elem = await card.query_selector("div.location, span.location")
                link_elem = await card.query_selector("a[href*='/job/']")

                title = (await title_elem.inner_text()).strip() if title_elem else (raw_lines[0] if raw_lines else "")
                comp = (await comp_elem.inner_text()).strip() if comp_elem else (raw_lines[1] if len(raw_lines) > 1 else "")
                loc = (await loc_elem.inner_text()).strip() if loc_elem else (raw_lines[2] if len(raw_lines) > 2 else "")
                href = await link_elem.get_attribute("href") if link_elem else ""
                if href:
                    url = f"{self.base_url}{href}" if href.startswith("/") else href
                elif card_id:
                    url = f"{self.base_url}/job/{card_id}"
                else:
                    url = search_url

                if title and comp:
                    jobs.append({
                        "source": "foundit",
                        "external_job_id": card_id or None,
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
        page = await self.browser_manager.initialize(headless=False)
        await page.goto(job_url, wait_until="domcontentloaded")
        try:
            await page.locator("#jobDescription, div.jobDescription").first.wait_for(state="visible", timeout=8000)
        except Exception:
            await page.wait_for_timeout(1500)

        title_elem = await page.query_selector("h1.jobTitle, h1, div.jobTitle")
        comp_elem = await page.query_selector("div.companyName, a[href*='company']")
        desc_elem = await page.query_selector("#jobDescription, div.jobDescription")

        title = (await title_elem.inner_text()).strip() if title_elem else ""
        if not title:
            page_title = await page.title() or ""
            if " with " in page_title:
                title = page_title.split(" with ", 1)[0].strip()

        return {
            "source": "foundit",
            "job_url": job_url,
            "title": title,
            "company": (await comp_elem.inner_text()).strip() if comp_elem else "",
            "description_raw": (await desc_elem.inner_text()).strip() if desc_elem else ""
        }

    async def check_session(self) -> Dict[str, Any]:
        return await self.authenticate()
