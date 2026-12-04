"""Playwright-based portal adapter for Rajya Parivahan Sewa (Demo).

All operations drive the real server-rendered HTML pages in a real Chromium
browser (never touching portal.db directly). Supports:
- Headless or headed demo mode (PLAYWRIGHT_HEADED=true)
- Automatic session re-login on 3-minute inactivity timeout
- Bounded retries on transient portal Gateway Timeout / Server Busy pages
- Failure screenshots saved to artifacts/
- CAPTCHA solver mode (test-harness endpoint) and human CAPTCHA pause mode
- Two-phase payment preparation (dry run) and confirmed execution
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from mcp_server.errors import PortalAdapterError

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass
class PaymentProposal:
    proposal_id: str
    reg_no: str
    kind: str
    item_ids: list[str]
    items: list[dict[str, Any]]
    amount: float
    created_ts: float
    expires_ts: float
    expires_at: str
    executed: bool = False


class InMemoryConfirmationStore:
    """Default single-use confirmation token store (extended by Phase 3 backend)."""

    def __init__(self) -> None:
        self._tokens: dict[str, dict[str, Any]] = {}

    def mint(self, proposal_id: str, ttl_seconds: int = 120) -> str:
        token = f"CONF-{secrets.token_urlsafe(16)}"
        self._tokens[token] = {
            "proposal_id": proposal_id,
            "expires_ts": time.time() + ttl_seconds,
            "used": False,
        }
        return token

    def validate_and_consume(self, proposal_id: str, token: str) -> tuple[bool, str]:
        rec = self._tokens.get(token)
        if not rec:
            return False, "Invalid or unknown confirmation token. Explicit citizen confirmation is required."
        if rec["used"]:
            return False, "Confirmation token has already been used."
        if rec["proposal_id"] != proposal_id:
            return False, "Confirmation token does not match this payment proposal."
        if time.time() > rec["expires_ts"]:
            return False, "Confirmation token expired (2-minute limit). Please prepare and confirm again."
        rec["used"] = True
        return True, ""


class PortalAdapter:
    """Stateful Playwright browser driver for the mock legacy transport portal."""

    def __init__(
        self,
        base_url: str | None = None,
        headed: bool | None = None,
        slow_mo_ms: int | None = None,
        artifacts_dir: Path | None = None,
        confirmation_store: Any | None = None,
        progress_cb: Callable[[str, str | None], Awaitable[None] | None] | None = None,
    ) -> None:
        self.base_url = (base_url or os.getenv("PORTAL_BASE_URL", "http://127.0.0.1:8001")).rstrip("/")
        if headed is None:
            self.headed = os.getenv("PLAYWRIGHT_HEADED", "false").strip().lower() in {"1", "true", "yes"}
        else:
            self.headed = headed
        self.slow_mo_ms = slow_mo_ms if slow_mo_ms is not None else int(os.getenv("PLAYWRIGHT_SLOW_MO_MS", "0"))
        art_raw = artifacts_dir or Path(os.getenv("ARTIFACTS_DIR", "artifacts"))
        self.artifacts_dir = art_raw if art_raw.is_absolute() else (BASE_DIR / art_raw)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        (self.artifacts_dir / "receipts").mkdir(parents=True, exist_ok=True)

        self.confirmation_store = confirmation_store or InMemoryConfirmationStore()
        self.progress_cb = progress_cb

        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._lock = asyncio.Lock()

        # Cached auth state for transparent re-login if portal session expires
        self.cached_reg_no: str | None = None
        self.cached_chassis_last5: str | None = None
        self.logged_in_citizen_name: str | None = None
        self.proposals: dict[str, PaymentProposal] = {}
        self.pending_human_captcha: str | None = None

    async def _emit(self, message: str, capture_screenshot: bool = False) -> None:
        if not self.progress_cb:
            return
        shot = None
        if capture_screenshot and self._page is not None:
            shot_path = self.artifacts_dir / "live_preview.png"
            try:
                await self._page.screenshot(path=str(shot_path))
                shot = str(shot_path)
            except Exception:
                shot = None
        res = self.progress_cb(message, shot)
        if asyncio.iscoroutine(res):
            await res

    async def _ensure_page(self) -> Page:
        if self._pw is None:
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(
                headless=not self.headed,
                slow_mo=self.slow_mo_ms,
            )
            self._context = await self._browser.new_context(accept_downloads=True)
            self._page = await self._context.new_page()
            self._page.set_default_timeout(15000)
        assert self._page is not None
        return self._page

    async def close(self) -> None:
        try:
            if self._context:
                await self._context.close()
            if self._browser:
                await self._browser.close()
            if self._pw:
                await self._pw.stop()
        finally:
            self._pw = None
            self._browser = None
            self._context = None
            self._page = None

    async def _save_failure_screenshot(self, op_name: str) -> str | None:
        if self._page is None:
            return None
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        path = self.artifacts_dir / f"failure_{op_name}_{ts}.png"
        try:
            await self._page.screenshot(path=str(path), full_page=True)
            return str(path)
        except Exception:
            return None

    async def _goto(self, path_or_url: str, op_name: str) -> None:
        page = await self._ensure_page()
        url = path_or_url if path_or_url.startswith("http") else f"{self.base_url}{path_or_url}"
        try:
            await page.goto(url, wait_until="domcontentloaded")
        except Exception as exc:
            shot = await self._save_failure_screenshot(op_name)
            raise PortalAdapterError(
                "PORTAL_UNREACHABLE",
                f"Could not reach legacy portal at {url}: {exc}",
                screenshot_path=shot,
            ) from exc

    async def _check_page_errors(self, op_name: str) -> None:
        page = await self._ensure_page()
        err_loc = page.locator(".alert-error")
        err_msg = (await err_loc.first.inner_text()).strip() if await err_loc.count() > 0 else ""
        heading_loc = page.locator("h2.section-bar")
        heading_text = (await heading_loc.first.inner_text()).strip() if await heading_loc.count() > 0 else ""

        combined = f"{heading_text}\n{err_msg}"
        if "SESSION_EXPIRED" in combined or "Session Expired. Please login again." in combined:
            shot = await self._save_failure_screenshot(op_name)
            raise PortalAdapterError(
                "SESSION_EXPIRED",
                "Portal session expired after inactivity.",
                screenshot_path=shot,
            )
        if "DUPLICATE_TXN" in combined or "Duplicate transaction detected" in combined:
            shot = await self._save_failure_screenshot(op_name)
            raise PortalAdapterError(
                "DUPLICATE_TXN",
                "Duplicate transaction detected by portal.",
                screenshot_path=shot,
            )
        if (
            "TRANSIENT_FAILURE" in combined
            or "Gateway timeout" in combined
            or "Server busy, try after some time" in combined
        ):
            shot = await self._save_failure_screenshot(op_name)
            raise PortalAdapterError(
                "GATEWAY_TIMEOUT",
                "Portal gateway timeout or server busy.",
                screenshot_path=shot,
            )
        if "CSRF_ERROR" in combined or "Invalid or expired form token" in combined:
            shot = await self._save_failure_screenshot(op_name)
            raise PortalAdapterError(
                "INVALID_INPUT",
                "Portal form token expired or invalid.",
                screenshot_path=shot,
            )

        if err_msg:
            shot = await self._save_failure_screenshot(op_name)
            code = "NOT_FOUND" if "No matching application" in err_msg else "INVALID_INPUT"
            raise PortalAdapterError(code, err_msg, screenshot_path=shot)

    async def _solve_captcha(self, op_name: str) -> None:
        page = await self._ensure_page()
        captcha_id = await page.locator('input[name="captcha_id"]').input_value()
        mode = os.getenv("DEMO_CAPTCHA_MODE", "solver").strip().lower()

        if mode == "human":
            if self.pending_human_captcha:
                answer = self.pending_human_captcha
                self.pending_human_captcha = None
            else:
                cap_path = self.artifacts_dir / f"captcha_{captcha_id}.png"
                cap_el = page.locator("img.captcha-img")
                if await cap_el.count() > 0:
                    await cap_el.first.screenshot(path=str(cap_path))
                raise PortalAdapterError(
                    "CAPTCHA_HUMAN_REQUIRED",
                    "Please read and enter the CAPTCHA image to continue.",
                    screenshot_path=str(cap_path),
                    details={
                        "captcha_id": captcha_id,
                        "captcha_image_url": f"{self.base_url}/captcha/{captcha_id}.png",
                    },
                )
        else:
            resp = await page.request.get(f"{self.base_url}/_demo/captcha_answer?captcha_id={captcha_id}")
            if resp.status != 200:
                shot = await self._save_failure_screenshot(op_name)
                raise PortalAdapterError(
                    "INTERNAL_ERROR",
                    f"CAPTCHA solver helper returned HTTP {resp.status}.",
                    screenshot_path=shot,
                )
            answer = (await resp.text()).strip()

        await page.fill('input[name="captcha_text"]', answer)

    async def _perform_login(self, reg_no: str, chassis_last5: str, steps: list[str]) -> dict[str, Any]:
        page = await self._ensure_page()
        await self._emit(f"Opening legacy portal login for {reg_no}...", capture_screenshot=True)

        # If already logged in as a different user/vehicle not owned, log out first
        await self._goto("/logout", "logout")
        await self._goto("/login", "login")
        steps.append("opened_login_page")

        await page.fill('input[name="regn_no"]', reg_no.strip().upper())
        await page.fill('input[name="chassis_last5"]', chassis_last5.strip().upper())
        await self._solve_captcha("login")
        steps.append("filled_credentials_and_captcha")

        await page.click('button[type="submit"]')
        await page.wait_for_load_state("domcontentloaded")
        await self._check_page_errors("login_submit")

        if "/otp" not in page.url:
            shot = await self._save_failure_screenshot("login_expected_otp")
            raise PortalAdapterError("INVALID_INPUT", "Did not reach OTP verification page.", screenshot_path=shot)

        await self._emit("Entering simulated SMS OTP (123456)...", capture_screenshot=True)
        await page.fill('input[name="otp_code"]', "123456")
        await page.click('button[type="submit"]')
        await page.wait_for_load_state("domcontentloaded")
        await self._check_page_errors("otp_submit")
        steps.append("verified_otp")

        if "/dashboard" not in page.url:
            shot = await self._save_failure_screenshot("otp_expected_dashboard")
            raise PortalAdapterError("AUTH_REQUIRED", "Login failed to reach Citizen Dashboard.", screenshot_path=shot)

        self.cached_reg_no = reg_no.strip().upper()
        self.cached_chassis_last5 = chassis_last5.strip().upper()

        # Scrape dashboard owner name and vehicles table
        heading = await page.locator("h2.section-bar").first.inner_text()
        m_name = re.search(r"Welcome,\s*(.+?)\s*[—-]", heading)
        owner_name = m_name.group(1).strip() if m_name else "Citizen"
        self.logged_in_citizen_name = owner_name

        vehicles: list[dict[str, str]] = []
        rows = page.locator("table.legacy-table").first.locator("tbody tr")
        for i in range(await rows.count()):
            cells = rows.nth(i).locator("td")
            if await cells.count() >= 4:
                vehicles.append(
                    {
                        "reg_no": (await cells.nth(0).inner_text()).strip(),
                        "class": (await cells.nth(1).inner_text()).strip(),
                        "fuel": (await cells.nth(2).inner_text()).strip(),
                        "reg_date": (await cells.nth(3).inner_text()).strip(),
                    }
                )

        steps.append("scraped_dashboard")
        return {
            "owner_name": owner_name,
            "primary_reg_no": self.cached_reg_no,
            "vehicles": vehicles,
        }

    async def _run_with_recovery(
        self,
        op_name: str,
        fn: Callable[[list[str]], Awaitable[dict[str, Any]]],
        allow_relogin: bool = True,
        max_gateway_retries: int = 2,
    ) -> tuple[dict[str, Any], list[str]]:
        steps: list[str] = []
        relogged = False
        gateway_attempts = 0

        while True:
            try:
                data = await fn(steps)
                return data, steps
            except PortalAdapterError as exc:
                if exc.error_code == "SESSION_EXPIRED" and allow_relogin and not relogged:
                    if self.cached_reg_no and self.cached_chassis_last5:
                        relogged = True
                        steps.append("auto_relogin_after_timeout")
                        await self._perform_login(self.cached_reg_no, self.cached_chassis_last5, steps)
                        continue
                if exc.error_code == "GATEWAY_TIMEOUT" and gateway_attempts < max_gateway_retries:
                    gateway_attempts += 1
                    steps.append(f"retry_after_transient_error_{gateway_attempts}")
                    await asyncio.sleep(0.4)
                    continue
                raise

    # ------------------------------------------------------------------
    # Public Tool Implementations
    # ------------------------------------------------------------------

    async def lookup_vehicle(self, reg_no: str, chassis_last5: str) -> tuple[dict[str, Any], list[str]]:
        async with self._lock:
            async def _op(steps: list[str]) -> dict[str, Any]:
                dash = await self._perform_login(reg_no, chassis_last5, steps)
                target = reg_no.strip().upper()
                matched = next((v for v in dash["vehicles"] if v["reg_no"] == target), None)
                return {
                    "reg_no": target,
                    "owner_name": dash["owner_name"],
                    "vehicle": matched,
                    "owned_vehicles": dash["vehicles"],
                }

            return await self._run_with_recovery("lookup_vehicle", _op, allow_relogin=False)

    async def _ensure_logged_in(self, steps: list[str]) -> None:
        page = await self._ensure_page()
        await self._goto("/dashboard", "ensure_login")
        if "/login" in page.url:
            if self.cached_reg_no and self.cached_chassis_last5:
                await self._perform_login(self.cached_reg_no, self.cached_chassis_last5, steps)
            else:
                shot = await self._save_failure_screenshot("auth_required")
                raise PortalAdapterError(
                    "AUTH_REQUIRED",
                    "Not logged in to the portal. Call lookup_vehicle(reg_no, chassis_last5) first.",
                    screenshot_path=shot,
                )
        await self._check_page_errors("ensure_login")

    async def get_tax_dues(self, reg_no: str) -> tuple[dict[str, Any], list[str]]:
        target_reg = reg_no.strip().upper()
        async with self._lock:
            async def _op(steps: list[str]) -> dict[str, Any]:
                page = await self._ensure_page()
                await self._ensure_logged_in(steps)
                await self._emit(f"Checking road tax dues for {target_reg}...", capture_screenshot=True)

                await self._goto("/tax/select-vehicle", "tax_select_vehicle")
                await self._check_page_errors("tax_select_vehicle")
                if "/login" in page.url:
                    raise PortalAdapterError("SESSION_EXPIRED", "Redirected to login.")

                opt_count = await page.locator(f'select[name="registration_number"] option[value="{target_reg}"]').count()
                if opt_count == 0:
                    shot = await self._save_failure_screenshot("tax_vehicle_not_owned")
                    raise PortalAdapterError(
                        "INVALID_INPUT",
                        f"Vehicle {target_reg} is not registered under the signed-in citizen.",
                        screenshot_path=shot,
                    )
                await page.select_option('select[name="registration_number"]', target_reg)
                await page.click('button[type="submit"]')
                await page.wait_for_load_state("domcontentloaded")
                await self._check_page_errors("tax_select_vehicle_submit")
                steps.append("selected_vehicle_for_tax")

                await page.select_option('select[name="tax_mode"]', "ALL_UNPAID")
                await page.click('button[type="submit"]')
                await page.wait_for_load_state("domcontentloaded")
                await self._check_page_errors("tax_select_type_submit")
                steps.append("selected_tax_type")

                # Scrape Full Tax Ledger table (always present at bottom) and unpaid checkboxes
                tables = page.locator("table.legacy-table")
                ledger_table = tables.last
                rows = ledger_table.locator("tbody tr")
                dues: list[dict[str, Any]] = []
                for i in range(await rows.count()):
                    cells = rows.nth(i).locator("td")
                    if await cells.count() >= 6:
                        amt_text = (await cells.nth(4).inner_text()).replace("Rs.", "").replace(",", "").strip()
                        dues.append(
                            {
                                "id": (await cells.nth(0).inner_text()).strip(),
                                "tax_type": (await cells.nth(1).inner_text()).strip(),
                                "period": (await cells.nth(2).inner_text()).strip(),
                                "due_date": (await cells.nth(3).inner_text()).strip(),
                                "amount": float(amt_text),
                                "status": (await cells.nth(5).inner_text()).strip(),
                            }
                        )

                unpaid = [d for d in dues if d["status"] == "UNPAID"]
                steps.append("scraped_tax_dues")
                return {
                    "reg_no": target_reg,
                    "unpaid_dues": unpaid,
                    "all_dues": dues,
                    "total_unpaid_amount": sum(d["amount"] for d in unpaid),
                }

            return await self._run_with_recovery("get_tax_dues", _op)

    async def get_pending_challans(self, reg_no: str) -> tuple[dict[str, Any], list[str]]:
        target_reg = reg_no.strip().upper()
        async with self._lock:
            async def _op(steps: list[str]) -> dict[str, Any]:
                page = await self._ensure_page()
                await self._ensure_logged_in(steps)
                await self._emit(f"Checking traffic challans for {target_reg}...", capture_screenshot=True)

                await self._goto(f"/challan/list?veh_reg_no={target_reg}", "challan_list")
                await self._check_page_errors("challan_list")

                # Verify portal didn't silently fall back to another vehicle
                selected_val = await page.locator('select[name="veh_reg_no"]').input_value()
                if selected_val.strip().upper() != target_reg:
                    shot = await self._save_failure_screenshot("challan_vehicle_not_owned")
                    raise PortalAdapterError(
                        "INVALID_INPUT",
                        f"Vehicle {target_reg} is not registered under the signed-in citizen.",
                        screenshot_path=shot,
                    )

                rows = page.locator("table.legacy-table tbody tr")
                challans: list[dict[str, Any]] = []
                for i in range(await rows.count()):
                    cells = rows.nth(i).locator("td")
                    if await cells.count() >= 7:
                        amt_text = (await cells.nth(5).inner_text()).replace("Rs.", "").replace(",", "").strip()
                        challans.append(
                            {
                                "id": (await cells.nth(1).inner_text()).strip(),
                                "reg_no": (await cells.nth(2).inner_text()).strip(),
                                "offence": (await cells.nth(3).inner_text()).strip(),
                                "date": (await cells.nth(4).inner_text()).strip(),
                                "amount": float(amt_text),
                                "status": (await cells.nth(6).inner_text()).strip(),
                            }
                        )

                pending = [c for c in challans if c["status"] == "PENDING"]
                steps.append("scraped_challans")
                return {
                    "reg_no": target_reg,
                    "pending_challans": pending,
                    "all_challans": challans,
                    "total_pending_amount": sum(c["amount"] for c in pending),
                }

            return await self._run_with_recovery("get_pending_challans", _op)

    async def get_application_status(self, app_no: str, dob: str) -> tuple[dict[str, Any], list[str]]:
        async with self._lock:
            async def _op(steps: list[str]) -> dict[str, Any]:
                page = await self._ensure_page()
                await self._emit(f"Looking up application {app_no}...", capture_screenshot=True)

                await self._goto("/application-status", "app_status")
                await self._check_page_errors("app_status_get")
                await page.fill('input[name="app_no"]', app_no.strip().upper())
                await page.fill('input[name="dob"]', dob.strip())
                await page.click('button[type="submit"]')
                await page.wait_for_load_state("domcontentloaded")
                await self._check_page_errors("app_status_submit")
                steps.append("submitted_app_status_form")

                tables = page.locator("table.legacy-table")
                if await tables.count() == 0:
                    shot = await self._save_failure_screenshot("app_status_missing_table")
                    raise PortalAdapterError("NOT_FOUND", "Application status table not found.", screenshot_path=shot)

                res_table = tables.last
                tds = res_table.locator("td")
                if await tds.count() < 7:
                    shot = await self._save_failure_screenshot("app_status_parse")
                    raise PortalAdapterError("INTERNAL_ERROR", "Unexpected application status layout.", screenshot_path=shot)

                data = {
                    "app_no": (await tds.nth(0).inner_text()).strip(),
                    "applicant_name": (await tds.nth(1).inner_text()).strip(),
                    "type": (await tds.nth(2).inner_text()).strip(),
                    "phone_masked": (await tds.nth(3).inner_text()).strip(),
                    "dob": (await tds.nth(4).inner_text()).strip(),
                    "last_updated": (await tds.nth(5).inner_text()).strip(),
                    "status": (await tds.nth(6).inner_text()).strip(),
                }
                steps.append("scraped_application_status")
                return data

            return await self._run_with_recovery("get_application_status", _op, allow_relogin=True)

    async def download_receipt(self, txn_id: str) -> tuple[dict[str, Any], list[str]]:
        clean_txn = txn_id.strip()
        async with self._lock:
            async def _op(steps: list[str]) -> dict[str, Any]:
                page = await self._ensure_page()
                await self._ensure_logged_in(steps)
                await self._emit(f"Downloading receipt PDF for {clean_txn}...", capture_screenshot=True)

                resp = await page.goto(f"{self.base_url}/payment/success/{clean_txn}", wait_until="domcontentloaded")
                if resp is not None and resp.status == 404:
                    shot = await self._save_failure_screenshot("receipt_404")
                    raise PortalAdapterError(
                        "NOT_FOUND",
                        f"Receipt for transaction {clean_txn} not found for this citizen.",
                        screenshot_path=shot,
                    )
                await self._check_page_errors("receipt_page")

                pdf_link = page.locator('a:has-text("Download receipt (PDF)")')
                if await pdf_link.count() == 0:
                    shot = await self._save_failure_screenshot("receipt_no_link")
                    raise PortalAdapterError("NOT_FOUND", "Download PDF link missing on receipt page.", screenshot_path=shot)

                out_path = self.artifacts_dir / "receipts" / f"{clean_txn}.pdf"
                async with page.expect_download() as dl_info:
                    await pdf_link.first.click()
                download = await dl_info.value
                await download.save_as(str(out_path))
                steps.append("downloaded_receipt_pdf")

                return {
                    "txn_id": clean_txn,
                    "pdf_path": str(out_path),
                    "size_bytes": out_path.stat().st_size if out_path.exists() else 0,
                }

            return await self._run_with_recovery("download_receipt", _op)

    async def _navigate_to_declaration(
        self, reg_no: str, kind: str, item_ids: list[str], steps: list[str]
    ) -> tuple[list[dict[str, Any]], float]:
        page = await self._ensure_page()
        target_reg = reg_no.strip().upper()
        wanted = {i.strip() for i in item_ids}

        if kind == "ROAD_TAX":
            await self._goto("/tax/select-vehicle", "prepare_tax_vehicle")
            await self._check_page_errors("prepare_tax_vehicle")
            if await page.locator(f'select[name="registration_number"] option[value="{target_reg}"]').count() == 0:
                shot = await self._save_failure_screenshot("prepare_tax_not_owned")
                raise PortalAdapterError("INVALID_INPUT", f"Vehicle {target_reg} is not accessible.", screenshot_path=shot)
            await page.select_option('select[name="registration_number"]', target_reg)
            await page.click('button[type="submit"]')
            await page.wait_for_load_state("domcontentloaded")
            await self._check_page_errors("prepare_tax_vehicle_sub")

            await page.select_option('select[name="tax_mode"]', "ALL_UNPAID")
            await page.click('button[type="submit"]')
            await page.wait_for_load_state("domcontentloaded")
            await self._check_page_errors("prepare_tax_type_sub")
            steps.append("reached_tax_review")

            checkboxes = page.locator('input[name="tax_due_ids"]')
            available_ids: set[str] = set()
            for i in range(await checkboxes.count()):
                cb = checkboxes.nth(i)
                val = (await cb.get_attribute("value") or "").strip()
                available_ids.add(val)
                if val in wanted:
                    await cb.check()
                else:
                    await cb.uncheck()

            missing = wanted - available_ids
            if missing:
                shot = await self._save_failure_screenshot("prepare_tax_missing_items")
                raise PortalAdapterError(
                    "INVALID_INPUT",
                    f"Tax due ID(s) not unpaid or not found: {', '.join(sorted(missing))}",
                    screenshot_path=shot,
                )

            await page.click('button[type="submit"]')
            await page.wait_for_load_state("domcontentloaded")
            await self._check_page_errors("prepare_tax_review_sub")
        elif kind == "CHALLAN":
            await self._goto(f"/challan/list?veh_reg_no={target_reg}", "prepare_challan_list")
            await self._check_page_errors("prepare_challan_list")
            selected_val = await page.locator('select[name="veh_reg_no"]').input_value()
            if selected_val.strip().upper() != target_reg:
                shot = await self._save_failure_screenshot("prepare_challan_not_owned")
                raise PortalAdapterError("INVALID_INPUT", f"Vehicle {target_reg} is not accessible.", screenshot_path=shot)

            checkboxes = page.locator('input[name="challan_ids"]')
            available_ids = set()
            for i in range(await checkboxes.count()):
                cb = checkboxes.nth(i)
                val = (await cb.get_attribute("value") or "").strip()
                available_ids.add(val)
                if val in wanted:
                    await cb.check()
                else:
                    await cb.uncheck()

            missing = wanted - available_ids
            if missing:
                shot = await self._save_failure_screenshot("prepare_challan_missing_items")
                raise PortalAdapterError(
                    "INVALID_INPUT",
                    f"Challan ID(s) not pending or not found: {', '.join(sorted(missing))}",
                    screenshot_path=shot,
                )

            await page.click('form[method="post"] button[type="submit"]')
            await page.wait_for_load_state("domcontentloaded")
            await self._check_page_errors("prepare_challan_submit")
        else:
            raise PortalAdapterError("INVALID_INPUT", f"Unsupported payment kind: {kind}")

        if "/payment/declaration" not in page.url:
            shot = await self._save_failure_screenshot("expected_declaration")
            raise PortalAdapterError("INTERNAL_ERROR", "Failed to reach payment declaration review page.", screenshot_path=shot)

        # Scrape exact item breakdown from the portal's declaration page
        items: list[dict[str, Any]] = []
        rows = page.locator("table.legacy-table tbody tr")
        row_count = await rows.count()
        for i in range(row_count):
            cells = rows.nth(i).locator("td")
            if await cells.count() == 3:
                amt_str = (await cells.nth(2).inner_text()).replace("Rs.", "").replace(",", "").strip()
                items.append(
                    {
                        "id": (await cells.nth(0).inner_text()).strip(),
                        "description": (await cells.nth(1).inner_text()).strip(),
                        "amount": float(amt_str),
                    }
                )
        total_amount = round(sum(it["amount"] for it in items), 2)
        steps.append("reached_declaration_page_dry_run")
        return items, total_amount

    async def prepare_payment(
        self, reg_no: str, kind: str, item_ids: list[str]
    ) -> tuple[dict[str, Any], list[str]]:
        if not item_ids:
            raise PortalAdapterError("INVALID_INPUT", "At least one item ID must be specified.")
        target_reg = reg_no.strip().upper()
        async with self._lock:
            async def _op(steps: list[str]) -> dict[str, Any]:
                await self._ensure_logged_in(steps)
                await self._emit(f"Preparing {kind} payment review for {target_reg}...", capture_screenshot=True)
                items, total_amount = await self._navigate_to_declaration(target_reg, kind, item_ids, steps)

                now = time.time()
                ttl = 300
                expires_dt = datetime.now(timezone.utc) + timedelta(seconds=ttl)
                proposal_id = f"PROP-{secrets.token_hex(6).upper()}"
                prop = PaymentProposal(
                    proposal_id=proposal_id,
                    reg_no=target_reg,
                    kind=kind,
                    item_ids=list(item_ids),
                    items=items,
                    amount=total_amount,
                    created_ts=now,
                    expires_ts=now + ttl,
                    expires_at=expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
                self.proposals[proposal_id] = prop
                return {
                    "proposal_id": proposal_id,
                    "reg_no": target_reg,
                    "kind": kind,
                    "amount": total_amount,
                    "items": items,
                    "expires_at": prop.expires_at,
                }

            return await self._run_with_recovery("prepare_payment", _op)

    async def execute_payment(
        self, proposal_id: str, confirmation_token: str
    ) -> tuple[dict[str, Any], list[str]]:
        prop = self.proposals.get(proposal_id)
        if not prop:
            raise PortalAdapterError("PROPOSAL_EXPIRED", f"Unknown or expired proposal_id: {proposal_id}")
        if prop.executed:
            raise PortalAdapterError("DUPLICATE_TXN", f"Proposal {proposal_id} has already been executed.")
        if time.time() > prop.expires_ts:
            raise PortalAdapterError("PROPOSAL_EXPIRED", f"Proposal {proposal_id} has expired. Please prepare payment again.")

        ok_tok, tok_err = self.confirmation_store.validate_and_consume(proposal_id, confirmation_token)
        if not ok_tok:
            raise PortalAdapterError("CONFIRMATION_REQUIRED", tok_err)

        async with self._lock:
            async def _op(steps: list[str]) -> dict[str, Any]:
                page = await self._ensure_page()
                await self._ensure_logged_in(steps)

                # Ensure browser is positioned cleanly on /payment/declaration for this proposal
                if "/payment/declaration" not in page.url:
                    await self._navigate_to_declaration(prop.reg_no, prop.kind, prop.item_ids, steps)

                await self._emit("Accepting mandatory declaration...", capture_screenshot=True)
                await page.check('input[name="declaration_agree"]')
                await page.click('button[type="submit"]')
                await page.wait_for_load_state("domcontentloaded")
                await self._check_page_errors("declaration_submit")
                steps.append("submitted_declaration")

                if "/payment/captcha" not in page.url:
                    shot = await self._save_failure_screenshot("expected_payment_captcha")
                    raise PortalAdapterError("INTERNAL_ERROR", "Did not reach payment CAPTCHA page.", screenshot_path=shot)

                await self._emit("Solving payment security CAPTCHA...", capture_screenshot=True)
                await self._solve_captcha("payment_captcha")
                await page.click('button[type="submit"]')
                await page.wait_for_load_state("domcontentloaded")
                await self._check_page_errors("payment_captcha_submit")
                steps.append("verified_payment_captcha")

                if "/payment/gateway" not in page.url:
                    shot = await self._save_failure_screenshot("expected_bank_gateway")
                    raise PortalAdapterError("INTERNAL_ERROR", "Did not reach Rashtriya e-Pay Bank Gateway.", screenshot_path=shot)

                await self._emit("Confirming payment on Bank Gateway...", capture_screenshot=True)
                await page.click('button[type="submit"]')
                await page.wait_for_load_state("domcontentloaded")
                await self._check_page_errors("bank_gateway_submit")

                m_txn = re.search(r"/payment/success/(TXN-[A-Za-z0-9-]+)", page.url)
                if not m_txn:
                    shot = await self._save_failure_screenshot("expected_payment_success")
                    raise PortalAdapterError(
                        "INTERNAL_ERROR",
                        f"Payment gateway did not redirect to success receipt page (url={page.url}).",
                        screenshot_path=shot,
                    )

                txn_id = m_txn.group(1)
                steps.append("payment_succeeded")

                out_path = self.artifacts_dir / "receipts" / f"{txn_id}.pdf"
                pdf_link = page.locator('a:has-text("Download receipt (PDF)")')
                async with page.expect_download() as dl_info:
                    await pdf_link.first.click()
                download = await dl_info.value
                await download.save_as(str(out_path))
                steps.append("downloaded_receipt_pdf")

                prop.executed = True
                return {
                    "txn_id": txn_id,
                    "status": "SUCCESS",
                    "reg_no": prop.reg_no,
                    "kind": prop.kind,
                    "amount": prop.amount,
                    "items": prop.items,
                    "receipt_url": f"{self.base_url}/payment/success/{txn_id}",
                    "pdf_path": str(out_path),
                }

            # Allow recovery ONLY before gateway submission; max_gateway_retries=0 prevents blind double-debit
            return await self._run_with_recovery("execute_payment", _op, allow_relogin=True, max_gateway_retries=0)
