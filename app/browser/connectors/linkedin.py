"""
LinkedIn Job Source Connector.
Supports discovery, extraction, session verification, and assisted application preparation.
"""
import re
import urllib.parse
from typing import Dict, Any, List, Optional
from app.browser.connectors.base import JobSourceConnector
from app.core.logging_config import logger

class LinkedInConnector(JobSourceConnector):
    def __init__(self):
        super().__init__(source_code="linkedin", base_url="https://www.linkedin.com")

    async def connect(self) -> bool:
        """Navigate to LinkedIn jobs portal and verify page load."""
        self.last_access_error = None
        self.last_refusal = None
        if not self._check_cooldown_before_connect():
            return False
        try:
            page = await self.browser_manager.initialize()
            resp = await page.goto(f"{self.base_url}/jobs", wait_until="domcontentloaded")
            if not await self._guard_page_access(resp.status if resp else None):
                return False
            if resp is not None and resp.status >= 400:
                self.last_access_error = f"HTTP {resp.status}"
                return False
            return resp is not None and resp.status < 400
        except Exception as e:
            self.last_access_error = f"{type(e).__name__}: {e}"
            logger.error("Failed to connect to LinkedIn: %s", e)
            await self.browser_manager.capture_diagnostic("linkedin_connect_fail")
            return False

    async def authenticate(self, credentials: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """Verify if current browser profile is authenticated on LinkedIn."""
        page = await self.browser_manager.initialize()
        await page.goto(f"{self.base_url}/feed", wait_until="domcontentloaded")
        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "reason": "Security Checkpoint"}

        current_url = page.url or ""
        parsed = urllib.parse.urlparse(current_url)
        path = (parsed.path or "").lower()
        login_paths = ("/login", "/uas/login", "/authwall", "/checkpoint", "/signup")
        if any(path.startswith(lp) for lp in login_paths):
            self.is_authenticated = False
            return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Redirected to login"}

        # Check for authwall / login form in DOM
        try:
            if await page.locator("form.login__form, div.authwall-sign-in-form, input[name='session_key']").count() > 0:
                self.is_authenticated = False
                return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Login form visible"}
        except Exception:
            pass

        # Verify positive authenticated signal (li_at cookie or global nav / me menu)
        has_cookie = False
        try:
            if self.browser_manager.context:
                cookies = await self.browser_manager.context.cookies([self.base_url])
                has_cookie = any(c.get("name") == "li_at" and bool(c.get("value")) for c in cookies)
        except Exception:
            pass

        has_nav = False
        try:
            has_nav = await page.locator("nav.global-nav, button.global-nav__primary-link-me-menu-trigger, img.global-nav__me-photo").count() > 0
        except Exception:
            pass

        if path.startswith("/feed") and (has_cookie or has_nav):
            self.is_authenticated = True
            return {"authenticated": True, "user": "Session active", "verified_by": "cookie" if has_cookie else "dom_nav"}

        self.is_authenticated = False
        return {"authenticated": False, "requires_manual_login": True, "current_url": current_url, "reason": "Missing authenticated session signal"}

    async def search_jobs(self, criteria: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Search job postings matching criteria via LinkedIn public/logged-in search."""
        page = await self.browser_manager.initialize()
        keywords = criteria.get("keywords") or criteria.get("title", "")
        location = criteria.get("location", "")

        query = urllib.parse.urlencode({"keywords": keywords, "location": location})
        search_url = f"{self.base_url}/jobs/search?{query}"
        logger.info("Executing LinkedIn job search: %s", search_url)

        await page.goto(search_url, wait_until="domcontentloaded")
        try:
            await page.locator(
                "div[role='button'][componentkey^='job-card-component-ref-'], div.base-card, li.jobs-search-results__list-item"
            ).first.wait_for(state="visible", timeout=10000)
        except Exception:
            await page.wait_for_timeout(1500)

        challenge = await self.browser_manager.check_for_captcha_or_challenge()
        if challenge["challenge_detected"]:
            self.last_access_error = f"Verification challenge: {challenge.get('indicators')}"
            logger.warning("LinkedIn search blocked by verification challenge.")
            return []

        # Extract listings from DOM (supports both 2026 logged-in componentkey cards and legacy/public base-card)
        jobs = []
        new_cards = page.locator("div[role='button'][componentkey^='job-card-component-ref-']")
        new_count = await new_cards.count()
        if new_count > 0:
            for idx in range(min(25, new_count)):
                try:
                    card = new_cards.nth(idx)
                    comp_key = await card.get_attribute("componentkey") or ""
                    job_id = comp_key.replace("job-card-component-ref-", "").strip()
                    raw_lines = [ln.strip() for ln in (await card.inner_text()).splitlines() if ln.strip()]
                    if not raw_lines or not job_id:
                        continue
                    # Strip leading "Selected, ..." or "(Verified job)" duplicate title line
                    cleaned = []
                    for ln in raw_lines:
                        if ln.startswith("Selected, ") or ln.endswith("(Verified job)"):
                            continue
                        cleaned.append(ln)
                    if not cleaned:
                        cleaned = raw_lines
                    title = cleaned[0]
                    company = cleaned[1] if len(cleaned) > 1 else "Unknown"
                    loc = cleaned[2] if len(cleaned) > 2 else ""
                    url = f"{self.base_url}/jobs/view/{job_id}/"
                    jobs.append({
                        "source": "linkedin",
                        "external_job_id": job_id,
                        "title": title,
                        "company": company,
                        "location": loc,
                        "job_url": url,
                        "description_raw": f"Job Title: {title} at {company}. Location: {loc}."
                    })
                except Exception as e:
                    logger.debug("Failed parsing LinkedIn componentkey card: %s", e)
        else:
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

    @staticmethod
    def canonicalize_job_url(url: str) -> str:
        """Normalize LinkedIn job URL to https://www.linkedin.com/jobs/view/<id>/ when possible."""
        m = re.search(r"/jobs/view/(\d+)", url or "")
        if m:
            return f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
        return (url or "").split("?")[0]

    @staticmethod
    def parse_main_text_details(main_text: str, page_title: str = "") -> Dict[str, str]:
        """Parse title, company, location, and description from LinkedIn's 2026 main text."""
        lines = [ln.strip() for ln in (main_text or "").splitlines() if ln.strip()]
        company = ""
        title = ""
        location = ""
        description = ""

        # Pattern in 2026 LinkedIn job view: [Company, Title, "Location · X ago · ..."]
        for i, ln in enumerate(lines[:10]):
            if " · " in ln and i >= 2:
                location = ln.split(" · ", 1)[0].strip()
                title = lines[i - 1]
                company = lines[i - 2]
                break

        # Fallback to document.title: "<Title> | <Company> | LinkedIn"
        if (not title or not company) and " | " in (page_title or ""):
            parts = [p.strip() for p in page_title.split("|")]
            if len(parts) >= 2:
                title = title or parts[0]
                if len(parts) >= 3 and parts[-1].lower() == "linkedin":
                    company = company or parts[1]

        # Extract "About the job" section
        about_idx = next((i for i, ln in enumerate(lines) if ln.lower() == "about the job"), -1)
        if about_idx != -1:
            stop_markers = {
                "set alert for similar jobs",
                "about the company",
                "see how you compare to other applicants",
                "people you can reach out to",
            }
            desc_lines = []
            for ln in lines[about_idx + 1 :]:
                if ln.lower() in stop_markers:
                    break
                desc_lines.append(ln)
            description = "\n".join(desc_lines).strip()

        return {
            "title": title,
            "company": company,
            "location": location,
            "description_raw": description,
        }

    async def extract_job_details(self, job_url: str) -> Dict[str, Any]:
        """Navigate to job URL and extract full description and metadata."""
        page = await self.browser_manager.initialize()
        canonical_url = self.canonicalize_job_url(job_url)
        await page.goto(canonical_url, wait_until="domcontentloaded")
        try:
            await page.locator(
                "h1.top-card-layout__title, h2.jobs-details-top-card__job-title, main"
            ).first.wait_for(state="visible", timeout=10000)
        except Exception:
            await page.wait_for_timeout(1500)

        # 1. Legacy selectors
        title_elem = await page.query_selector("h1.top-card-layout__title, h2.jobs-details-top-card__job-title")
        comp_elem = await page.query_selector("a.topcard__org-name-link, span.jobs-details-top-card__company-url, a[href*='/company/']")
        desc_elem = await page.query_selector("div.show-more-less-html__markup, div.jobs-description__content")

        title = (await title_elem.inner_text()).strip() if title_elem else ""
        company = (await comp_elem.inner_text()).strip() if comp_elem else ""
        description = (await desc_elem.inner_text()).strip() if desc_elem else ""
        location = ""

        # 2. 2026 LinkedIn main-container fallback
        if not title or not description:
            main_loc = page.locator("main").first
            main_text = (await main_loc.inner_text()) if await main_loc.count() > 0 else (await page.inner_text("body"))
            parsed = self.parse_main_text_details(main_text, page_title=await page.title())
            title = title or parsed["title"]
            company = company or parsed["company"]
            location = parsed["location"]
            description = description or parsed["description_raw"]

        return {
            "source": "linkedin",
            "job_url": canonical_url,
            "canonical_url": canonical_url,
            "title": title,
            "company": company,
            "location": location,
            "description_raw": description,
        }

    async def check_session(self) -> Dict[str, Any]:
        return await self.authenticate()
