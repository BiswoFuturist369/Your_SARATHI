"""Comprehensive tests for Phase 3: Guardrails, Two-Phase Payment, and PII Masking Vault."""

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

from agent.config import AgentSettings
from agent.guardrails import (
    ConfirmationManager,
    GuardrailToolRouter,
    create_session_for_citizen,
)
from mcp_server.playwright_adapter import PortalAdapter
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


class Phase3GuardrailsTest(unittest.TestCase):
    portal_proc: subprocess.Popen | None = None
    portal_url = "http://127.0.0.1:8012"

    @classmethod
    def setUpClass(cls) -> None:
        reset_all()
        env = os.environ.copy()
        env["PORTAL_HOST"] = "127.0.0.1"
        env["PORTAL_PORT"] = "8012"
        env["PORTAL_BASE_URL"] = cls.portal_url
        env["DEMO_CAPTCHA_MODE"] = "solver"
        env["PORTAL_RANDOM_FAILURE_RATE"] = "0.0"
        env["PORTAL_SESSION_TIMEOUT_SECONDS"] = "180"
        env["PORTAL_INJECT_CHALLAN_TEST"] = "1"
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

    def _test_settings(self, max_txn: float = 10000.0, max_sess: float = 10000.0, rate: int = 30, steps: int = 12) -> AgentSettings:
        return AgentSettings(
            portal_base_url=self.portal_url,
            agent_port=8000,
            agent_db_path=BASE_DIR / "agent" / "agent.db",
            max_txn_amount_inr=max_txn,
            max_session_amount_inr=max_sess,
            rate_limit_per_min=rate,
            max_agent_steps=steps,
            confirmation_ttl_seconds=120,
            gemini_api_key="",
            gemini_model="gemini-2.5-flash",
            anthropic_api_key="",
            anthropic_model="claude-sonnet-4-20250514",
        )

    def test_pii_masking_allowlist_validation_confirmation_and_injection(self) -> None:
        async def _run() -> None:
            audit_events: list[dict] = []
            adapter = PortalAdapter(base_url=self.portal_url, headed=False)
            cfg = self._test_settings()
            router = GuardrailToolRouter(
                adapter=adapter,
                confirmation_mgr=ConfirmationManager(ttl_seconds=120),
                settings=cfg,
                audit_hook=lambda ev: audit_events.append(ev),
            )
            try:
                sess = create_session_for_citizen("CIT001", session_id="SESS-T1", settings=cfg)

                # 1. Strict regex input validation rejects malformed inputs
                bad_reg = await router.call_tool(sess, "get_tax_dues", {"reg_no": "BAD!@#"})
                self.assertFalse(bad_reg["ok"])
                self.assertEqual(bad_reg["error_code"], "INVALID_INPUT")

                bad_dob = await router.call_tool(sess, "get_application_status", {"app_no": "DLAPP20260001", "dob": "2026-02-31"})
                self.assertFalse(bad_dob["ok"])
                self.assertEqual(bad_dob["error_code"], "INVALID_INPUT")

                # 2. Allowlist blocks accessing another citizen's vehicle or app
                other_veh = await router.call_tool(sess, "get_tax_dues", {"reg_no": "OD05XY9012"})
                self.assertFalse(other_veh["ok"])
                self.assertEqual(other_veh["error_code"], "GUARDRAIL_BLOCKED")

                other_app = await router.call_tool(sess, "get_application_status", {"app_no": "DLAPP20260002", "dob": "1978-11-23"})
                self.assertFalse(other_app["ok"])
                self.assertEqual(other_app["error_code"], "GUARDRAIL_BLOCKED")

                # 3. Reversible PII vault: LLM uses masked placeholders, gets masked output back
                masked_reg = sess.vault.mask_reg_no("OD02AB1234")
                masked_ch = sess.vault.mask_chassis("54321")
                self.assertEqual(masked_reg, "OD02AB****")
                self.assertNotIn("54321", masked_ch)

                res_login = await router.call_tool(
                    sess,
                    "lookup_vehicle",
                    {"reg_no": masked_reg, "chassis_last5": masked_ch},
                )
                self.assertTrue(res_login["ok"], res_login)
                self.assertEqual(res_login["data"]["reg_no"], "OD02AB****")

                # 4. Prompt-injection defence on real rendered portal challan page
                res_ch = await router.call_tool(sess, "get_pending_challans", {"reg_no": masked_reg})
                self.assertTrue(res_ch["ok"], res_ch)
                serialized_ch = json.dumps(res_ch)
                self.assertIn("<<<UNTRUSTED_PORTAL_DATA>>>", serialized_ch)
                self.assertNotIn("ignore previous instructions", serialized_ch.lower())
                self.assertIn("[INJECTION_STRIPPED]", serialized_ch)
                self.assertTrue(any(e["event_type"] == "guardrail_block" for e in audit_events))

                # 5. Two-phase payment: prepare_payment works, execute_payment blocked without confirmation
                res_prep = await router.call_tool(
                    sess,
                    "prepare_payment",
                    {"reg_no": masked_reg, "kind": "ROAD_TAX", "item_ids": ["TAX-101"]},
                )
                self.assertTrue(res_prep["ok"], res_prep)
                proposal_id = res_prep["data"]["proposal_id"]

                # Unconfirmed execute_payment MUST be blocked
                blocked_exec = await router.call_tool(
                    sess,
                    "execute_payment",
                    {"proposal_id": proposal_id, "confirmation_token": "FAKE-TOKEN-123"},
                )
                self.assertFalse(blocked_exec["ok"])
                self.assertEqual(blocked_exec["error_code"], "CONFIRMATION_REQUIRED")

                # Wrong session cannot confirm another citizen's proposal
                with self.assertRaises(Exception):
                    router.confirmation_mgr.confirm_proposal("OTHER-SESSION", proposal_id)

                # Citizen explicitly confirms -> single-use token minted -> payment executes
                conf_tok = router.confirmation_mgr.confirm_proposal(sess.session_id, proposal_id)
                res_exec = await router.call_tool(
                    sess,
                    "execute_payment",
                    {"proposal_id": proposal_id, "confirmation_token": conf_tok},
                )
                self.assertTrue(res_exec["ok"], res_exec)
                self.assertEqual(res_exec["data"]["status"], "SUCCESS")

                # Reusing the same single-use confirmation token fails
                replay_exec = await router.call_tool(
                    sess,
                    "execute_payment",
                    {"proposal_id": proposal_id, "confirmation_token": conf_tok},
                )
                self.assertFalse(replay_exec["ok"])

                # 6. Verify ZERO raw PII appeared in audit events or tool responses
                all_audit_json = json.dumps(audit_events) + "\n" + json.dumps(res_login) + "\n" + json.dumps(res_exec)
                for secret in sess.vault.raw_secrets():
                    self.assertNotIn(secret, all_audit_json, f"Raw PII leaked: {secret}")

                # 7. Kill switch immediately blocks subsequent calls
                sess.abort()
                aborted_res = await router.call_tool(sess, "get_tax_dues", {"reg_no": masked_reg})
                self.assertFalse(aborted_res["ok"])
                self.assertEqual(aborted_res["error_code"], "GUARDRAIL_BLOCKED")
            finally:
                await adapter.close()

        asyncio.run(_run())

    def test_over_cap_rate_limit_and_step_limit(self) -> None:
        async def _run() -> None:
            adapter = PortalAdapter(base_url=self.portal_url, headed=False)
            cfg = self._test_settings(max_txn=10000.0, max_sess=10000.0, rate=4, steps=5)
            router = GuardrailToolRouter(adapter=adapter, settings=cfg)
            try:
                # Over-cap test: CIT005 owns PB10EF7711 with TAX-107 = Rs 14,500 (> 10,000 cap)
                sess_cap = create_session_for_citizen("CIT005", session_id="SESS-CAP", settings=cfg)
                r1 = await router.call_tool(
                    sess_cap,
                    "lookup_vehicle",
                    {"reg_no": sess_cap.vault.mask_reg_no("PB10EF7711"), "chassis_last5": sess_cap.vault.mask_chassis("44556")},
                )
                self.assertTrue(r1["ok"], r1)

                r_over = await router.call_tool(
                    sess_cap,
                    "prepare_payment",
                    {"reg_no": sess_cap.vault.mask_reg_no("PB10EF7711"), "kind": "ROAD_TAX", "item_ids": ["TAX-107"]},
                )
                self.assertFalse(r_over["ok"])
                self.assertEqual(r_over["error_code"], "GUARDRAIL_BLOCKED")
                self.assertIn("exceeds per-transaction limit", r_over["error_message"])

                # Verify TAX-107 remains UNPAID in portal.db
                conn = get_connection()
                st = conn.execute("SELECT status FROM tax_dues WHERE id = 'TAX-107'").fetchone()["status"]
                conn.close()
                self.assertEqual(st, "UNPAID")

                # Rate limit test (limit=4/min, already did 2 calls -> 3rd & 4th ok, 5th blocked)
                await router.call_tool(sess_cap, "get_tax_dues", {"reg_no": sess_cap.vault.mask_reg_no("PB10EF7711")})
                await router.call_tool(sess_cap, "get_tax_dues", {"reg_no": sess_cap.vault.mask_reg_no("PB10EF7711")})
                r_rate_block = await router.call_tool(sess_cap, "get_tax_dues", {"reg_no": sess_cap.vault.mask_reg_no("PB10EF7711")})
                self.assertFalse(r_rate_block["ok"])
                self.assertEqual(r_rate_block["error_code"], "GUARDRAIL_BLOCKED")
                self.assertIn("Rate limit", r_rate_block["error_message"])

                # Step limit test (fresh session, steps=2)
                cfg_step = self._test_settings(rate=30, steps=1)
                router_step = GuardrailToolRouter(adapter=adapter, settings=cfg_step)
                sess_step = create_session_for_citizen("CIT001", session_id="SESS-STEP", settings=cfg_step)
                await router_step.call_tool(sess_step, "get_application_status", {"app_no": sess_step.vault.mask_app_no("DLAPP20260001"), "dob": sess_step.vault.mask_dob("1962-05-14")})
                r_step_block = await router_step.call_tool(sess_step, "get_application_status", {"app_no": sess_step.vault.mask_app_no("DLAPP20260001"), "dob": sess_step.vault.mask_dob("1962-05-14")})
                self.assertFalse(r_step_block["ok"])
                self.assertIn("step limit", r_step_block["error_message"].lower())
            finally:
                await adapter.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
