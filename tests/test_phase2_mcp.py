"""Integration tests for Phase 2: Playwright Adapters + MCP Server."""

from __future__ import annotations

import asyncio
import json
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

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mcp_server.playwright_adapter import PortalAdapter
from mcp_server.server import run_typed_tool
from portal.db import get_connection
from scripts.reset_demo import reset_all


def _wait_for_portal(url: str, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(f"Portal did not start at {url}")


class Phase2MCPTest(unittest.TestCase):
    portal_proc: subprocess.Popen | None = None
    portal_url = "http://127.0.0.1:8011"

    @classmethod
    def setUpClass(cls) -> None:
        reset_all()
        env = os.environ.copy()
        env["PORTAL_HOST"] = "127.0.0.1"
        env["PORTAL_PORT"] = "8011"
        env["PORTAL_BASE_URL"] = cls.portal_url
        env["DEMO_CAPTCHA_MODE"] = "solver"
        env["PORTAL_RANDOM_FAILURE_RATE"] = "0.0"
        env["PORTAL_SESSION_TIMEOUT_SECONDS"] = "5"
        cls.portal_proc = subprocess.Popen(
            [sys.executable, "portal/app.py"],
            cwd=str(BASE_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for_portal(cls.portal_url)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.portal_proc:
            cls.portal_proc.terminate()
            cls.portal_proc.wait(timeout=5)

    def setUp(self) -> None:
        reset_all()
        os.environ["PORTAL_BASE_URL"] = self.portal_url
        os.environ["DEMO_CAPTCHA_MODE"] = "solver"

    def test_all_playwright_tools_and_session_recovery(self) -> None:
        async def _run() -> None:
            adapter = PortalAdapter(base_url=self.portal_url, headed=False)
            try:
                # 1. Public application status lookup (valid + NOT_FOUND)
                res_app = await run_typed_tool(
                    "get_application_status",
                    {"app_no": "DLAPP20260001", "dob": "1962-05-14"},
                    adapter=adapter,
                )
                self.assertTrue(res_app["ok"], res_app)
                self.assertFalse(res_app["is_write"])
                self.assertIn("APPROVED", res_app["data"]["status"])

                res_missing = await run_typed_tool(
                    "get_application_status",
                    {"app_no": "DLAPP99999999", "dob": "1990-01-01"},
                    adapter=adapter,
                )
                self.assertFalse(res_missing["ok"])
                self.assertEqual(res_missing["error_code"], "NOT_FOUND")
                self.assertTrue(res_missing["screenshot_path"] and Path(res_missing["screenshot_path"]).exists())

                # 2. Vehicle login + lookup
                res_veh = await run_typed_tool(
                    "lookup_vehicle",
                    {"reg_no": "OD02AB1234", "chassis_last5": "54321"},
                    adapter=adapter,
                )
                self.assertTrue(res_veh["ok"], res_veh)
                self.assertEqual(res_veh["data"]["owner_name"], "Ramesh Chandra Das")
                self.assertEqual(len(res_veh["data"]["owned_vehicles"]), 2)

                # 3. Get tax dues
                res_tax = await run_typed_tool(
                    "get_tax_dues",
                    {"reg_no": "OD02AB1234"},
                    adapter=adapter,
                )
                self.assertTrue(res_tax["ok"], res_tax)
                self.assertEqual(res_tax["data"]["total_unpaid_amount"], 1240.0)

                # 4. Download seeded receipt
                res_dl = await run_typed_tool(
                    "download_receipt",
                    {"txn_id": "TXN-SEED-0001"},
                    adapter=adapter,
                )
                self.assertTrue(res_dl["ok"], res_dl)
                self.assertTrue(Path(res_dl["data"]["pdf_path"]).exists())

                # 5. Wait past 5s timeout to prove automatic session re-login recovery!
                await asyncio.sleep(5.5)
                res_ch = await run_typed_tool(
                    "get_pending_challans",
                    {"reg_no": "OD02AB1234"},
                    adapter=adapter,
                )
                self.assertTrue(res_ch["ok"], res_ch)
                self.assertIn("auto_relogin_after_timeout", res_ch["steps_taken"])
                self.assertEqual(res_ch["data"]["total_pending_amount"], 1000.0)

                # 6. Two-phase prepare_payment (dry run) -> must NOT pay yet
                res_prep = await run_typed_tool(
                    "prepare_payment",
                    {"reg_no": "OD02AB1234", "kind": "ROAD_TAX", "item_ids": ["TAX-101"]},
                    adapter=adapter,
                )
                self.assertTrue(res_prep["ok"], res_prep)
                self.assertTrue(res_prep["is_write"])
                proposal_id = res_prep["data"]["proposal_id"]
                self.assertEqual(res_prep["data"]["amount"], 1240.0)

                conn = get_connection()
                status_before = conn.execute("SELECT status FROM tax_dues WHERE id = 'TAX-101'").fetchone()["status"]
                conn.close()
                self.assertEqual(status_before, "UNPAID")

                # 7. Reject execute_payment with invalid confirmation token
                res_bad_exec = await run_typed_tool(
                    "execute_payment",
                    {"proposal_id": proposal_id, "confirmation_token": "INVALID-TOKEN"},
                    adapter=adapter,
                )
                self.assertFalse(res_bad_exec["ok"])
                self.assertEqual(res_bad_exec["error_code"], "CONFIRMATION_REQUIRED")

                # 8. Mint valid token & execute real payment via Playwright
                token = adapter.confirmation_store.mint(proposal_id)
                res_exec = await run_typed_tool(
                    "execute_payment",
                    {"proposal_id": proposal_id, "confirmation_token": token},
                    adapter=adapter,
                )
                self.assertTrue(res_exec["ok"], res_exec)
                self.assertEqual(res_exec["data"]["status"], "SUCCESS")
                self.assertTrue(Path(res_exec["data"]["pdf_path"]).exists())

                conn = get_connection()
                status_after = conn.execute("SELECT status FROM tax_dues WHERE id = 'TAX-101'").fetchone()["status"]
                conn.close()
                self.assertEqual(status_after, "PAID")
            finally:
                await adapter.close()

        asyncio.run(_run())

    def test_mcp_stdio_protocol_roundtrip(self) -> None:
        async def _run_stdio() -> None:
            env = os.environ.copy()
            env["PORTAL_BASE_URL"] = self.portal_url
            env["DEMO_CAPTCHA_MODE"] = "solver"
            server_params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "mcp_server.server", "--transport", "stdio"],
                env=env,
                cwd=str(BASE_DIR),
            )
            async with stdio_client(server_params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools_resp = await session.list_tools()
                    names = [t.name for t in tools_resp.tools]
                    self.assertEqual(
                        set(names),
                        {
                            "lookup_vehicle",
                            "get_tax_dues",
                            "get_pending_challans",
                            "get_application_status",
                            "download_receipt",
                            "prepare_payment",
                            "execute_payment",
                        },
                    )
                    call_res = await session.call_tool(
                        "get_application_status",
                        {"app_no": "DLAPP20260002", "dob": "1978-11-23"},
                    )
                    self.assertFalse(call_res.is_error)
                    text_out = call_res.content[0].text
                    payload = json.loads(text_out)
                    self.assertTrue(payload["ok"])
                    self.assertIn("TEST_SCHEDULED", payload["data"]["status"])

        asyncio.run(_run_stdio())


if __name__ == "__main__":
    unittest.main(verbosity=2)
