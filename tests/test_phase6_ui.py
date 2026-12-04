"""Playwright E2E browser test for Phase 6: Mobile-first Citizen App UI."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from playwright.async_api import async_playwright

from portal.db import get_connection
from scripts.reset_demo import reset_all


def _wait_for(url: str, timeout: float = 12.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(f"Service did not start at {url}")


class Phase6CitizenAppUITest(unittest.TestCase):
    portal_proc: subprocess.Popen | None = None
    agent_proc: subprocess.Popen | None = None
    portal_url = "http://127.0.0.1:8014"
    agent_url = "http://127.0.0.1:8015"

    @classmethod
    def setUpClass(cls) -> None:
        reset_all()
        env = os.environ.copy()
        env["PORTAL_HOST"] = "127.0.0.1"
        env["PORTAL_PORT"] = "8014"
        env["PORTAL_BASE_URL"] = cls.portal_url
        env["AGENT_PORT"] = "8015"
        env["DEMO_CAPTCHA_MODE"] = "solver"
        env["PORTAL_RANDOM_FAILURE_RATE"] = "0.0"
        env["PLAYWRIGHT_HEADED"] = "false"
        env["LLM_MODE"] = "replay"

        cls.portal_proc = subprocess.Popen(
            [sys.executable, "portal/app.py"],
            cwd=str(BASE_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cls.agent_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "agent.main:app", "--host", "127.0.0.1", "--port", "8015"],
            cwd=str(BASE_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(cls.portal_url)
        _wait_for(f"{cls.agent_url}/health")

    @classmethod
    def tearDownClass(cls) -> None:
        for proc in (cls.agent_proc, cls.portal_proc):
            if proc:
                proc.terminate()
                proc.wait(timeout=5)

    def setUp(self) -> None:
        reset_all()

    def test_citizen_app_mobile_e2e_pay_and_audit_tamper(self) -> None:
        async def _run() -> None:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                context = await browser.new_context(viewport={"width": 390, "height": 844})
                page = await context.new_page()
                page.set_default_timeout(20000)

                try:
                    await page.goto(self.agent_url, wait_until="domcontentloaded")
                    await page.wait_for_selector("#citizenSelect option", state="attached")
                    await page.wait_for_function(
                        "!document.querySelector('#citizenBanner').textContent.includes('Loading')"
                    )

                    # Check PWA manifest link
                    manifest_href = await page.locator('link[rel="manifest"]').get_attribute("href")
                    self.assertTrue(manifest_href and manifest_href.endswith("manifest.json"))

                    # Send road tax payment request
                    await page.fill("#chatInput", "Pay my road tax for OD02AB1234")
                    await page.click("#sendBtn")

                    # Confirmation card must appear with masked reg_no and Rs 1,240
                    await page.wait_for_selector("#confirmationCard:not(.hidden)")
                    conf_text = await page.locator("#confirmHeading").inner_text()
                    self.assertIn("OD02AB****", conf_text)
                    self.assertIn("1,240", conf_text)
                    self.assertNotIn("OD02AB1234", conf_text)

                    # Tap Confirm & Pay
                    await page.click("#confirmBtn")
                    await page.wait_for_selector("#resultCard:not(.hidden)")
                    res_text = await page.locator("#resultHeading").inner_text()
                    self.assertIn("Paid Rs. 1,240", res_text)

                    dl_href = await page.locator("#downloadReceiptLink").get_attribute("href")
                    self.assertTrue(dl_href and dl_href.startswith("/receipts/TXN-"))

                    # Verify portal DB updated
                    conn = get_connection()
                    status = conn.execute("SELECT status FROM tax_dues WHERE id = 'TAX-101'").fetchone()["status"]
                    conn.close()
                    self.assertEqual(status, "PAID")

                    # Switch to "What I did for you" audit tab
                    await page.click("#tabAuditBtn")
                    await page.wait_for_selector("#auditList li")
                    audit_text = await page.locator("#auditList").inner_text()
                    self.assertNotIn("OD02AB1234", audit_text)

                    # Verify integrity -> green quantum-resistant verification
                    await page.click("#verifyBtn")
                    await page.wait_for_selector("#verifyBanner.valid")
                    v_ok = await page.locator("#verifyBanner").inner_text()
                    self.assertIn("Log verified", v_ok)
                    self.assertIn("quantum-resistant", v_ok)

                    # Simulate tamper in SQLite -> Verify again -> red tampered row alert
                    await page.click("details.dev-tamper-box summary")
                    await page.click("#tamperBtn")
                    await page.wait_for_selector("#verifyBanner.invalid")
                    await page.click("#verifyBtn")
                    await page.wait_for_function(
                        "document.querySelector('#verifyBanner').textContent.includes('Tampering detected')"
                    )
                    v_bad = await page.locator("#verifyBanner").inner_text()
                    self.assertIn("Tampering detected at entry #", v_bad)
                finally:
                    await browser.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
