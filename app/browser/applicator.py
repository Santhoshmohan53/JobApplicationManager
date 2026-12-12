"""
Multi-platform automated browser job application submitter.
Combines deterministic Playwright workflows (LinkedIn Easy Apply) with
browser-use + local llama.cpp (:8089) for Indeed, Naukri Gulf, Foundit,
and complex screening modals.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
import asyncio
import json

from app.browser.browser_manager import BrowserManager
from app.browser.qa_engine import ScreeningQAEngine, human_pause
from app.config import settings
from app.core.logging_config import logger


@dataclass
class SubmissionOutcome:
    """Structured result of an automated browser submission attempt."""
    status: str  # SUBMITTED, REQUIRES_MANUAL_APPLY, REQUIRES_LOGIN, REQUIRES_VERIFICATION, EXPIRED
    method: str  # AUTOMATED_EASY_APPLY, AUTOMATED_BROWSER_USE, MANUAL_HANDOFF
    message: str
    proof_screenshot: Optional[str] = None
    external_url: Optional[str] = None


class PlatformApplicator:
    """Executes real browser job submissions across LinkedIn, Indeed, Naukri Gulf, and Foundit."""

    CONFIRMATION_PHRASES = (
        "your application was sent",
        "application sent",
        "application submitted",
        "successfully applied",
        "you have applied",
        "thank you for applying",
    )

    LOGIN_URL_MARKERS = (
        "/login",
        "/uas/login",
        "/auth",
        "accounts.google.com",
        "/jobseeker/login",
        "/rio/login",
    )

    def __init__(self, source_code: str):
        self.source_code = source_code
        self.proof_dir = settings.SUBMISSION_PROOF_DIR
        self.proof_dir.mkdir(parents=True, exist_ok=True)

    async def submit(
        self,
        application_id: str,
        job_url: str,
        job_title: str,
        company: str,
        candidate: Dict[str, Any],
        resume_path: Optional[str] = None,
        cover_letter: Optional[str] = None,
        drafted_answers: Optional[List[Dict[str, str]]] = None,
    ) -> SubmissionOutcome:
        """Submit an approved job application on the target platform."""
        if not job_url or "example.com" in job_url.lower():
            return SubmissionOutcome(
                status="REQUIRES_MANUAL_APPLY",
                method="MANUAL_HANDOFF",
                message="Placeholder/test job URL cannot be submitted to a live platform.",
                external_url=job_url,
            )

        bm = BrowserManager(profile_name=self.source_code)
        use_browser_use_fallback = False
        try:
            page = await bm.initialize()
            await page.goto(job_url, wait_until="domcontentloaded", timeout=settings.BROWSER_TIMEOUT_MS)
            try:
                await page.locator("body").wait_for(state="visible", timeout=5000)
            except Exception:
                pass

            challenge = await bm.check_for_captcha_or_challenge()
            if challenge.get("challenge_detected"):
                shot = await bm.capture_diagnostic("submit_challenge")
                return SubmissionOutcome(
                    status="REQUIRES_VERIFICATION",
                    method="AUTOMATED",
                    message=f"Platform presented verification challenge ({challenge.get('indicators')}). Complete login/verification once via Login helper.",
                    proof_screenshot=str(shot) if shot else None,
                )

            if self._looks_like_login_page(page.url):
                return SubmissionOutcome(
                    status="REQUIRES_LOGIN",
                    method="AUTOMATED",
                    message=f"Session for '{self.source_code}' is not logged in. Run interactive login for {self.source_code}.",
                )

            qa = ScreeningQAEngine(
                candidate=candidate,
                drafted_answers=drafted_answers,
                cover_letter=cover_letter,
            )

            if self.source_code == "linkedin":
                outcome = await self._submit_linkedin_easy_apply(
                    page=page,
                    bm=bm,
                    application_id=application_id,
                    qa=qa,
                    resume_path=resume_path,
                )
                if outcome is not None:
                    return outcome
                use_browser_use_fallback = True
            elif self.source_code == "naukri_gulf":
                outcome = await self._submit_naukri_gulf(
                    page=page,
                    bm=bm,
                    application_id=application_id,
                    qa=qa,
                    resume_path=resume_path,
                )
                return outcome
            else:
                outcome = await self._submit_generic_platform(
                    page=page,
                    bm=bm,
                    application_id=application_id,
                    qa=qa,
                    resume_path=resume_path,
                )
                if outcome is not None:
                    return outcome
                use_browser_use_fallback = True
        except Exception as exc:
            logger.warning("Playwright pre-check failed for %s (%s): %s", self.source_code, application_id, exc)
            shot = await bm.capture_diagnostic("submit_error")
            return SubmissionOutcome(
                status="REQUIRES_VERIFICATION",
                method="AUTOMATED",
                message=f"Browser error during submission attempt: {exc}",
                proof_screenshot=str(shot) if shot else None,
            )
        finally:
            # Close Playwright context before launching browser-use so user_data_dir is unlocked
            await bm.close()

        if use_browser_use_fallback:
            return await self._run_browser_use_apply(
                application_id=application_id,
                job_url=job_url,
                job_title=job_title,
                company=company,
                candidate=candidate,
                resume_path=resume_path,
                cover_letter=cover_letter,
                drafted_answers=drafted_answers,
            )

        return SubmissionOutcome(
            status="REQUIRES_VERIFICATION",
            method="AUTOMATED",
            message="Submission outcome could not be confirmed.",
        )

    def _looks_like_login_page(self, url: str) -> bool:
        low = (url or "").lower()
        return any(marker in low for marker in self.LOGIN_URL_MARKERS)

    async def _save_proof(self, page: Any, application_id: str) -> str:
        proof_path = self.proof_dir / f"{application_id}.png"
        await page.screenshot(path=str(proof_path), full_page=False)
        return str(proof_path)

    async def _submit_linkedin_easy_apply(
        self,
        page: Any,
        bm: BrowserManager,
        application_id: str,
        qa: ScreeningQAEngine,
        resume_path: Optional[str],
    ) -> Optional[SubmissionOutcome]:
        """Deterministic Playwright stepper for LinkedIn Easy Apply; returns None to trigger browser-use fallback."""
        body_text = (await page.inner_text("body")).lower()
        if "no longer accepting applications" in body_text:
            return SubmissionOutcome(
                status="EXPIRED",
                method="AUTOMATED_EASY_APPLY",
                message="LinkedIn posting is no longer accepting applications.",
            )

        if "your application was sent" in body_text or "applied" in await self._get_apply_badge_text(page):
            proof = await self._save_proof(page, application_id)
            return SubmissionOutcome(
                status="SUBMITTED",
                method="AUTOMATED_EASY_APPLY",
                message="LinkedIn shows application already sent.",
                proof_screenshot=proof,
            )

        easy_btn = page.locator(
            "button[aria-label*='Easy Apply'], button.jobs-apply-button:has-text('Easy Apply'), button:has-text('Easy Apply')"
        ).first
        if await easy_btn.count() == 0:
            # External company ATS Apply button (non-Easy Apply) -> follow & automate
            ext_btn = page.locator("button.jobs-apply-button, a.jobs-apply-button, a[aria-label*='Apply']").first
            if await ext_btn.count() > 0:
                target_page = await self._click_and_follow_popup(page, ext_btn)
                return await self._submit_external_ats(
                    page=target_page,
                    bm=bm,
                    application_id=application_id,
                    qa=qa,
                    resume_path=resume_path,
                )
            if "sign in" in body_text and "join now" in body_text:
                return SubmissionOutcome(
                    status="REQUIRES_LOGIN",
                    method="AUTOMATED_EASY_APPLY",
                    message="LinkedIn session is logged out; sign in via interactive login.",
                )
            return None

        await human_pause(0.15, 0.35)
        await easy_btn.click()
        try:
            await page.locator("div.jobs-easy-apply-modal, div[role='dialog'], div.authwall-sign-in-form").first.wait_for(state="visible", timeout=5000)
        except Exception:
            await human_pause(0.3, 0.6)

        if self._looks_like_login_page(page.url) or await page.locator("div.authwall-sign-in-form").count() > 0:
            return SubmissionOutcome(
                status="REQUIRES_LOGIN",
                method="AUTOMATED_EASY_APPLY",
                message="LinkedIn prompted for sign-in when clicking Easy Apply.",
            )

        # Step through Easy Apply modal (up to 8 steps)
        for _ in range(8):
            modal = page.locator("div.jobs-easy-apply-modal, div[role='dialog']").first
            container = modal if await modal.count() > 0 else page
            await qa.fill_container_fields(container, resume_path=resume_path)
            await human_pause(0.15, 0.3)

            submit_btn = page.locator("button[aria-label='Submit application'], button:has-text('Submit application')").first
            if await submit_btn.count() > 0 and await submit_btn.is_visible():
                if settings.SUBMISSION_STOP_BEFORE_SUBMIT:
                    preview = await self._save_proof(page, f"{application_id}_preview")
                    return SubmissionOutcome(
                        status="REQUIRES_VERIFICATION",
                        method="DRY_RUN_STOP_BEFORE_SUBMIT",
                        message="Dry-run (SUBMISSION_STOP_BEFORE_SUBMIT=True) filled LinkedIn Easy Apply and paused before final Submit.",
                        proof_screenshot=preview,
                    )
                await submit_btn.click()
                await human_pause(2.2, 3.5)
                confirm_text = (await page.inner_text("body")).lower()
                if any(p in confirm_text for p in self.CONFIRMATION_PHRASES):
                    proof = await self._save_proof(page, application_id)
                    return SubmissionOutcome(
                        status="SUBMITTED",
                        method="AUTOMATED_EASY_APPLY",
                        message="LinkedIn Easy Apply submitted and confirmation verified.",
                        proof_screenshot=proof,
                    )
                shot = await bm.capture_diagnostic("linkedin_submit_unconfirmed")
                return SubmissionOutcome(
                    status="REQUIRES_VERIFICATION",
                    method="AUTOMATED_EASY_APPLY",
                    message="Clicked Submit application on LinkedIn, but confirmation banner was not detected.",
                    proof_screenshot=str(shot) if shot else None,
                )

            review_btn = page.locator("button[aria-label='Review your application'], button:has-text('Review')").first
            if await review_btn.count() > 0 and await review_btn.is_visible():
                await review_btn.click()
                await human_pause(0.9, 1.8)
                continue

            next_btn = page.locator("button[aria-label='Continue to next step'], button:has-text('Next')").first
            if await next_btn.count() > 0 and await next_btn.is_visible():
                await next_btn.click()
                await human_pause(0.9, 1.8)
                # Check for validation errors that require LLM / custom handling
                if await page.locator("div.artdeco-inline-feedback--error").count() > 0:
                    logger.info("LinkedIn Easy Apply hit validation error; falling back to browser-use.")
                    return None
                continue

            # Modal structure unexpected — delegate to browser-use
            return None

        return None

    async def _submit_naukri_gulf(
        self,
        page: Any,
        bm: BrowserManager,
        application_id: str,
        qa: ScreeningQAEngine,
        resume_path: Optional[str],
    ) -> SubmissionOutcome:
        """Deterministic Playwright Firefox apply flow for Naukri Gulf (avoids Chrome HTTP/2 blocks)."""
        body_text = (await page.inner_text("body")).lower()
        if any(p in body_text for p in ("already applied", "you have applied", "application sent")):
            proof = await self._save_proof(page, application_id)
            return SubmissionOutcome(
                status="SUBMITTED",
                method="AUTOMATED_FIREFOX",
                message="Naukri Gulf shows application already submitted.",
                proof_screenshot=proof,
            )

        if "job expired" in body_text or "no longer accepting" in body_text:
            return SubmissionOutcome(
                status="EXPIRED",
                method="AUTOMATED_FIREFOX",
                message="Naukri Gulf job posting is expired.",
            )

        apply_btn = page.locator(
            "button:has-text('Apply'), a:has-text('Apply'), #apply-btn, button.apply-button"
        ).first
        if await apply_btn.count() == 0:
            shot = await bm.capture_diagnostic("naukrigulf_no_apply_btn")
            return SubmissionOutcome(
                status="REQUIRES_VERIFICATION",
                method="AUTOMATED_FIREFOX",
                message="Could not locate Apply button on Naukri Gulf page.",
                proof_screenshot=str(shot) if shot else None,
            )

        await human_pause(1.0, 2.0)
        await apply_btn.click()
        await human_pause(1.8, 3.0)

        if self._looks_like_login_page(page.url):
            return SubmissionOutcome(
                status="REQUIRES_LOGIN",
                method="AUTOMATED_FIREFOX",
                message="Naukri Gulf prompted for login when clicking Apply.",
            )

        if "naukrigulf.com" not in page.url.lower():
            return await self._submit_external_ats(
                page=page,
                bm=bm,
                application_id=application_id,
                qa=qa,
                resume_path=resume_path,
            )

        # Fill any screening questionnaire / modal if opened
        for _ in range(5):
            await qa.fill_container_fields(page, resume_path=resume_path)
            await human_pause(0.6, 1.2)
            body_after = (await page.inner_text("body")).lower()
            if any(p in body_after for p in self.CONFIRMATION_PHRASES) or "already applied" in body_after:
                proof = await self._save_proof(page, application_id)
                return SubmissionOutcome(
                    status="SUBMITTED",
                    method="AUTOMATED_FIREFOX",
                    message="Naukri Gulf application submitted and confirmed.",
                    proof_screenshot=proof,
                )
            submit_btn = page.locator("button:has-text('Submit'), button:has-text('Confirm'), button[type='submit']").first
            if await submit_btn.count() > 0 and await submit_btn.is_visible():
                if settings.SUBMISSION_STOP_BEFORE_SUBMIT:
                    preview = await self._save_proof(page, f"{application_id}_preview")
                    return SubmissionOutcome(
                        status="REQUIRES_VERIFICATION",
                        method="DRY_RUN_STOP_BEFORE_SUBMIT",
                        message="Dry-run (SUBMISSION_STOP_BEFORE_SUBMIT=True) paused before Naukri Gulf Submit.",
                        proof_screenshot=preview,
                    )
                await submit_btn.click()
                await human_pause(2.0, 3.2)
                continue
            break

        shot = await bm.capture_diagnostic("naukrigulf_unconfirmed")
        return SubmissionOutcome(
            status="REQUIRES_VERIFICATION",
            method="AUTOMATED_FIREFOX",
            message="Naukri Gulf apply clicked, but confirmation text was not detected.",
            proof_screenshot=str(shot) if shot else None,
        )

    async def _submit_generic_platform(
        self,
        page: Any,
        bm: BrowserManager,
        application_id: str,
        qa: ScreeningQAEngine,
        resume_path: Optional[str],
    ) -> Optional[SubmissionOutcome]:
        """Deterministic pre-apply for Indeed and Foundit; returns None to trigger browser-use fallback."""
        body_text = (await page.inner_text("body")).lower()
        if any(p in body_text for p in ("already applied", "you have applied", "application submitted")):
            proof = await self._save_proof(page, application_id)
            return SubmissionOutcome(
                status="SUBMITTED",
                method="AUTOMATED_PLAYWRIGHT",
                message=f"{self.source_code} shows application already submitted.",
                proof_screenshot=proof,
            )

        apply_btn = page.locator(
            "button:has-text('Apply now'), button:has-text('Indeed Apply'), "
            "button:has-text('Apply'), a:has-text('Apply now')"
        ).first
        if await apply_btn.count() == 0:
            return None

        await human_pause(1.0, 2.0)
        await apply_btn.click()
        await human_pause(1.8, 3.0)

        if self._looks_like_login_page(page.url):
            return SubmissionOutcome(
                status="REQUIRES_LOGIN",
                method="AUTOMATED_PLAYWRIGHT",
                message=f"{self.source_code} prompted for login when clicking Apply.",
            )

        domain_map = {"indeed": "indeed.", "foundit": "foundit"}
        expected = domain_map.get(self.source_code, "")
        if expected and expected not in page.url.lower():
            return await self._submit_external_ats(
                page=page,
                bm=bm,
                application_id=application_id,
                qa=qa,
                resume_path=resume_path,
            )

        for _ in range(6):
            await qa.fill_container_fields(page, resume_path=resume_path)
            await human_pause(0.6, 1.3)
            confirm = (await page.inner_text("body")).lower()
            if any(p in confirm for p in self.CONFIRMATION_PHRASES):
                proof = await self._save_proof(page, application_id)
                return SubmissionOutcome(
                    status="SUBMITTED",
                    method="AUTOMATED_PLAYWRIGHT",
                    message=f"{self.source_code} application submitted and confirmed.",
                    proof_screenshot=proof,
                )

            submit_btn = page.locator(
                "button:has-text('Submit your application'), button:has-text('Submit application'), "
                "button:has-text('Submit')"
            ).first
            if await submit_btn.count() > 0 and await submit_btn.is_visible():
                if settings.SUBMISSION_STOP_BEFORE_SUBMIT:
                    preview = await self._save_proof(page, f"{application_id}_preview")
                    return SubmissionOutcome(
                        status="REQUIRES_VERIFICATION",
                        method="DRY_RUN_STOP_BEFORE_SUBMIT",
                        message=f"Dry-run (SUBMISSION_STOP_BEFORE_SUBMIT=True) paused before {self.source_code} Submit.",
                        proof_screenshot=preview,
                    )
                await submit_btn.click()
                await human_pause(2.0, 3.2)
                continue

            next_btn = page.locator("button:has-text('Continue'), button:has-text('Next'), button:has-text('Review')").first
            if await next_btn.count() > 0 and await next_btn.is_visible():
                await next_btn.click()
                await human_pause(1.0, 2.0)
                continue

            return None

    async def _click_and_follow_popup(self, page: Any, locator: Any) -> Any:
        """Click an external apply button and return the new tab if one opens, else the same page."""
        existing_count = len(page.context.pages)
        await human_pause(0.8, 1.6)
        await locator.click()
        await human_pause(2.0, 3.2)
        if len(page.context.pages) > existing_count:
            new_page = page.context.pages[-1]
            try:
                await new_page.wait_for_load_state("domcontentloaded", timeout=15000)
            except Exception:
                pass
            return new_page
        return page

    async def _submit_external_ats(
        self,
        page: Any,
        bm: BrowserManager,
        application_id: str,
        qa: ScreeningQAEngine,
        resume_path: Optional[str],
    ) -> Optional[SubmissionOutcome]:
        """Attempt automated form-fill & submit on external ATS (Greenhouse, Lever, Workday, Taleo, etc.)."""
        current_url = getattr(page, "url", "") or ""
        body_text = (await page.inner_text("body")).lower()

        # If external ATS strictly demands account creation / password sign-up, flag for manual/browser-use
        if await page.locator("input[type='password']").count() > 0 and (
            "create account" in body_text or "sign in" in body_text or "register" in body_text
        ):
            return SubmissionOutcome(
                status="REQUIRES_MANUAL_APPLY",
                method="MANUAL_HANDOFF",
                message="External ATS requires account registration/sign-in.",
                external_url=current_url,
            )

        for _ in range(6):
            await qa.fill_container_fields(page, resume_path=resume_path)
            await human_pause(0.6, 1.4)

            confirm = (await page.inner_text("body")).lower()
            if any(p in confirm for p in self.CONFIRMATION_PHRASES):
                proof = await self._save_proof(page, application_id)
                return SubmissionOutcome(
                    status="SUBMITTED",
                    method="AUTOMATED_EXTERNAL_ATS",
                    message=f"External ATS application submitted and confirmed ({current_url}).",
                    proof_screenshot=proof,
                    external_url=current_url,
                )

            submit_btn = page.locator(
                "button:has-text('Submit Application'), button:has-text('Submit application'), "
                "button:has-text('Submit'), input[type='submit'][value*='Submit' i]"
            ).first
            if await submit_btn.count() > 0 and await submit_btn.is_visible():
                if settings.SUBMISSION_STOP_BEFORE_SUBMIT:
                    preview = await self._save_proof(page, f"{application_id}_preview")
                    return SubmissionOutcome(
                        status="REQUIRES_VERIFICATION",
                        method="DRY_RUN_STOP_BEFORE_SUBMIT",
                        message=f"Dry-run (SUBMISSION_STOP_BEFORE_SUBMIT=True) filled external ATS and paused before Submit ({current_url}).",
                        proof_screenshot=preview,
                        external_url=current_url,
                    )
                await submit_btn.click()
                await human_pause(2.2, 3.5)
                continue

            next_btn = page.locator(
                "button:has-text('Next'), button:has-text('Continue'), button:has-text('Save and Continue'), button:has-text('Review')"
            ).first
            if await next_btn.count() > 0 and await next_btn.is_visible():
                await next_btn.click()
                await human_pause(1.2, 2.2)
                continue

            break

        # Return None on Chrome platforms so browser-use (:8089) can attempt complex ATS forms
        if self.source_code != "naukri_gulf":
            return None

        shot = await bm.capture_diagnostic("external_ats_unconfirmed")
        return SubmissionOutcome(
            status="REQUIRES_MANUAL_APPLY",
            method="MANUAL_HANDOFF",
            message=f"External ATS form could not be auto-confirmed ({current_url}).",
            proof_screenshot=str(shot) if shot else None,
            external_url=current_url,
        )

        return None

    async def _get_apply_badge_text(self, page: Any) -> str:
        badge = page.locator(".artdeco-inline-feedback__message").first
        if await badge.count() > 0:
            return (await badge.inner_text()).lower()
        return ""

    async def _fill_linkedin_modal_inputs(self, page: Any, candidate: Dict[str, Any], resume_path: Optional[str]) -> None:
        if resume_path and Path(resume_path).exists():
            file_input = page.locator("input[type='file']").first
            if await file_input.count() > 0:
                try:
                    await file_input.set_input_files(str(Path(resume_path).resolve()))
                except Exception as exc:
                    logger.debug("Resume upload skipped or already attached: %s", exc)

        phone = candidate.get("phone") or ""
        if phone:
            phone_input = page.locator("input[id*='phoneNumber'], input[name*='phone']").first
            if await phone_input.count() > 0 and not (await phone_input.input_value()).strip():
                await phone_input.fill(phone)

    async def _run_browser_use_apply(
        self,
        application_id: str,
        job_url: str,
        job_title: str,
        company: str,
        candidate: Dict[str, Any],
        resume_path: Optional[str],
        cover_letter: Optional[str],
        drafted_answers: Optional[List[Dict[str, str]]],
    ) -> SubmissionOutcome:
        """Run browser-use Agent with local llama.cpp (:8089) for Indeed, Naukri Gulf, Foundit, and complex modals."""
        try:
            from browser_use import Agent, Browser, ChatOpenAI
        except Exception as exc:
            return SubmissionOutcome(
                status="REQUIRES_VERIFICATION",
                method="AUTOMATED_BROWSER_USE",
                message=f"browser-use import failed: {exc}",
            )

        profile_dir = settings.BROWSER_PROFILES_DIR / self.source_code
        profile_dir.mkdir(parents=True, exist_ok=True)
        resolved_cv = str(Path(resume_path).resolve()) if resume_path and Path(resume_path).exists() else ""

        llm = ChatOpenAI(
            model=settings.LLAMACPP_MODEL,
            api_key="local",
            base_url=settings.LLAMACPP_BASE_URL,
            temperature=0.1,
        )
        chrome_exe = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        browser = Browser(
            kind="chromium",
            executable_path=str(chrome_exe) if chrome_exe.exists() else None,
            headless=settings.BROWSER_HEADLESS,
            user_data_dir=str(profile_dir),
        )

        profile_json = json.dumps({
            "name": candidate.get("name"),
            "email": candidate.get("email"),
            "phone": candidate.get("phone"),
            "location": candidate.get("location"),
            "notice_period": candidate.get("notice_period") or "Available / Per UAE standard",
            "salary_expectations": candidate.get("salary_expectations") or "Negotiable",
            "work_authorization": candidate.get("work_authorization") or "Authorized to work in UAE",
            "cv_file_path": resolved_cv,
            "drafted_answers": drafted_answers or [],
        }, ensure_ascii=False)

        stop_note = (
            "IMPORTANT DRY-RUN RULE: Fill out the form and stop BEFORE clicking the final Submit button. "
            "Report status as REQUIRES_VERIFICATION.\n"
            if settings.SUBMISSION_STOP_BEFORE_SUBMIT
            else ""
        )
        task = (
            f"Navigate to {job_url} and submit the job application for '{job_title}' at '{company}' on {self.source_code}.\n"
            f"Candidate profile (USE ONLY THESE FACTS, NEVER INVENT DATA): {profile_json}\n"
            f"Cover letter excerpt: {(cover_letter or '')[:600]}\n"
            f"{stop_note}"
            "Rules:\n"
            "1. If the page asks you to log in or shows a CAPTCHA/anti-bot check, STOP immediately and report REQUIRES_LOGIN or REQUIRES_VERIFICATION.\n"
            "2. If clicking Apply opens an external company ATS (Workday, Greenhouse, Lever, SmartRecruiters, Taleo, company career page): fill out the application form using the candidate profile, upload the CV, and submit it; ONLY report REQUIRES_MANUAL_APPLY if it strictly forces creating a brand-new account/password or hits an unsolvable blocker.\n"
            "3. For on-platform apply (LinkedIn Easy Apply, Indeed Apply, NaukriGulf Apply, Foundit Apply): fill required fields, upload the CV file if prompted, submit the form, and verify a confirmation message.\n"
            "4. Respond with a single JSON line at the end: "
            '{"status": "SUBMITTED|REQUIRES_MANUAL_APPLY|REQUIRES_LOGIN|REQUIRES_VERIFICATION", "reason": "..."}'
        )

        try:
            agent = Agent(
                task=task,
                llm=llm,
                browser=browser,
                available_file_paths=[resolved_cv] if resolved_cv else None,
            )
            history = await asyncio.wait_for(agent.run(max_steps=12), timeout=180.0)
            final_text = str(history.final_result() if hasattr(history, "final_result") else history)
            low = final_text.lower()

            if "requires_login" in low:
                return SubmissionOutcome(
                    status="REQUIRES_LOGIN",
                    method="AUTOMATED_BROWSER_USE",
                    message=f"Platform '{self.source_code}' requires login: {final_text[:300]}",
                )
            if "requires_manual_apply" in low:
                return SubmissionOutcome(
                    status="REQUIRES_MANUAL_APPLY",
                    method="MANUAL_HANDOFF",
                    message=f"External company ATS detected: {final_text[:300]}",
                    external_url=job_url,
                )
            if '"status": "submitted"' in low or any(p in low for p in self.CONFIRMATION_PHRASES):
                if settings.SUBMISSION_STOP_BEFORE_SUBMIT:
                    return SubmissionOutcome(
                        status="REQUIRES_VERIFICATION",
                        method="DRY_RUN_STOP_BEFORE_SUBMIT",
                        message=f"Dry-run (SUBMISSION_STOP_BEFORE_SUBMIT=True) blocked SUBMITTED state: {final_text[:300]}",
                    )
                return SubmissionOutcome(
                    status="SUBMITTED",
                    method="AUTOMATED_BROWSER_USE",
                    message=f"Automated submission confirmed on {self.source_code}: {final_text[:300]}",
                )
            return SubmissionOutcome(
                status="REQUIRES_VERIFICATION",
                method="AUTOMATED_BROWSER_USE",
                message=f"Browser agent finished without confirmed submission: {final_text[:300]}",
            )
        except Exception as exc:
            logger.warning("browser-use submission failed for %s (%s): %s", self.source_code, application_id, exc)
            return SubmissionOutcome(
                status="REQUIRES_VERIFICATION",
                method="AUTOMATED_BROWSER_USE",
                message=f"Automated browser agent error: {exc}",
            )
        finally:
            try:
                await browser.stop()
            except Exception:
                pass
