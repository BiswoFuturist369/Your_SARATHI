"""End-to-end integration tests for Phase 5: FastAPI Agent Backend, SSE, Confirm/Reject, and Audit API."""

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

import httpx

from agent.config import AgentSettings
from agent.main import create_agent_app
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


def _parse_sse(raw_text: str) -> list[dict]:
    events = []
    cur_event = None
    cur_data = []
    for line in raw_text.splitlines():
        if line.startswith("event:"):
            cur_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            cur_data.append(line.split(":", 1)[1].strip())
        elif line.strip() == "" and cur_event is not None:
            payload_str = "\n".join(cur_data)
            events.append({"event": cur_event, "data": json.loads(payload_str) if payload_str else {}})
            cur_event = None
            cur_data = []
    return events


class Phase5BackendTest(unittest.TestCase):
    portal_proc: subprocess.Popen | None = None
    portal_url = "http://127.0.0.1:8013"

    @classmethod
    def setUpClass(cls) -> None:
        reset_all()
        env = os.environ.copy()
        env["PORTAL_HOST"] = "127.0.0.1"
        env["PORTAL_PORT"] = "8013"
        env["PORTAL_BASE_URL"] = cls.portal_url
        env["DEMO_CAPTCHA_MODE"] = "solver"
        env["PORTAL_RANDOM_FAILURE_RATE"] = "0.0"
        env["PORTAL_SESSION_TIMEOUT_SECONDS"] = "180"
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

    def _settings(self) -> AgentSettings:
        return AgentSettings(
            portal_base_url=self.portal_url,
            agent_port=8000,
            agent_db_path=BASE_DIR / "agent" / "agent.db",
            max_txn_amount_inr=10000.0,
            max_session_amount_inr=10000.0,
            rate_limit_per_min=30,
            max_agent_steps=12,
            confirmation_ttl_seconds=120,
            gemini_api_key="",
            gemini_model="gemini-2.5-flash",
            anthropic_api_key="",
            anthropic_model="claude-sonnet-4-20250514",
        )

    def test_sse_chat_confirm_receipt_hindi_and_audit_tamper(self) -> None:
        async def _run() -> None:
            app = create_agent_app(settings=self._settings())
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                try:
                    # 1. Health & Citizens (must not leak raw PII)
                    h = await client.get("/health")
                    self.assertEqual(h.status_code, 200)
                    self.assertEqual(h.json()["pq_algorithm"], "ML-DSA-65 (FIPS 204)")

                    c_resp = await client.get("/citizens")
                    self.assertEqual(c_resp.status_code, 200)
                    c_text = c_resp.text
                    self.assertNotIn("OD02AB1234", c_text)
                    self.assertNotIn("54321", c_text)
                    self.assertNotIn("1962-05-14", c_text)
                    self.assertNotIn("DLAPP20260001", c_text)

                    # 2. Create session for CIT001
                    s_resp = await client.post("/session", json={"citizen_id": "CIT001"})
                    self.assertEqual(s_resp.status_code, 200)
                    session_id = s_resp.json()["session_id"]

                    # 3. Ambiguous message -> agent asks clarifying question
                    amb_resp = await client.post(
                        "/chat",
                        json={
                            "session_id": session_id,
                            "citizen_id": "CIT001",
                            "message": "Pay my road tax",
                            "language": "en",
                            "llm_mode": "replay",
                        },
                    )
                    self.assertEqual(amb_resp.status_code, 200)
                    amb_events = _parse_sse(amb_resp.text)
                    amb_texts = [e["data"]["text"] for e in amb_events if e["event"] == "assistant_text"]
                    self.assertTrue(any("multiple vehicles" in t.lower() for t in amb_texts), amb_events)

                    # 4. Full Road Tax Flow via SSE -> stops at confirmation_required
                    chat_resp = await client.post(
                        "/chat",
                        json={
                            "session_id": session_id,
                            "citizen_id": "CIT001",
                            "message": "Pay my road tax for OD02AB1234",
                            "language": "en",
                            "llm_mode": "replay",
                        },
                    )
                    self.assertEqual(chat_resp.status_code, 200)
                    # Ensure zero raw PII leaked into SSE stream
                    self.assertNotIn("OD02AB1234", chat_resp.text)
                    self.assertNotIn("54321", chat_resp.text)
                    self.assertNotIn("Ramesh Chandra Das", chat_resp.text)

                    events = _parse_sse(chat_resp.text)
                    ev_names = [e["event"] for e in events]
                    self.assertIn("tool_started", ev_names)
                    self.assertIn("confirmation_required", ev_names)
                    self.assertEqual(events[-1]["event"], "done")
                    self.assertEqual(events[-1]["data"]["status"], "awaiting_confirmation")

                    conf_ev = next(e["data"] for e in events if e["event"] == "confirmation_required")
                    proposal_id = conf_ev["proposal_id"]
                    self.assertEqual(conf_ev["amount"], 1240.0)
                    self.assertEqual(conf_ev["reg_no"], "OD02AB****")

                    # Confirm TAX-101 is still UNPAID before user clicks Confirm
                    conn = get_connection()
                    self.assertEqual(
                        conn.execute("SELECT status FROM tax_dues WHERE id='TAX-101'").fetchone()["status"],
                        "UNPAID",
                    )
                    conn.close()

                    # 5. Citizen confirms -> real payment runs + PDF receipt downloadable
                    conf_resp = await client.post(
                        "/confirm",
                        json={"session_id": session_id, "proposal_id": proposal_id},
                    )
                    self.assertEqual(conf_resp.status_code, 200)
                    conf_json = conf_resp.json()
                    self.assertTrue(conf_json["ok"], conf_json)
                    txn_id = conf_json["data"]["txn_id"]
                    dl_url = conf_json["data"]["receipt_download_url"]

                    pdf_resp = await client.get(dl_url)
                    self.assertEqual(pdf_resp.status_code, 200)
                    self.assertTrue(pdf_resp.content.startswith(b"%PDF"))

                    conn = get_connection()
                    self.assertEqual(
                        conn.execute("SELECT status FROM tax_dues WHERE id='TAX-101'").fetchone()["status"],
                        "PAID",
                    )
                    conn.close()

                    # 6. Hindi request -> replies in Hindi
                    hi_resp = await client.post(
                        "/chat",
                        json={
                            "session_id": session_id,
                            "citizen_id": "CIT001",
                            "message": "मेरे लाइसेंस आवेदन की स्थिति बताओ",
                            "language": "hi",
                            "llm_mode": "replay",
                        },
                    )
                    self.assertEqual(hi_resp.status_code, 200)
                    hi_events = _parse_sse(hi_resp.text)
                    hi_text = next(e["data"]["text"] for e in hi_events if e["event"] == "assistant_text")
                    self.assertIn("आवेदन", hi_text)

                    # 7. Reject flow check on challan
                    ch_chat = await client.post(
                        "/chat",
                        json={
                            "session_id": session_id,
                            "citizen_id": "CIT001",
                            "message": "Pay challan for OD02AB1234",
                            "language": "en",
                            "llm_mode": "replay",
                        },
                    )
                    ch_events = _parse_sse(ch_chat.text)
                    ch_prop = next(e["data"]["proposal_id"] for e in ch_events if e["event"] == "confirmation_required")
                    rej = await client.post("/reject", json={"session_id": session_id, "proposal_id": ch_prop})
                    self.assertEqual(rej.status_code, 200)
                    self.assertEqual(rej.json()["status"], "rejected")

                    # 8. Audit endpoints: list, verify (clean), export, tamper, verify (detects exact row)
                    aud_list = await client.get(f"/audit?session_id={session_id}")
                    self.assertEqual(aud_list.status_code, 200)
                    self.assertGreaterEqual(aud_list.json()["count"], 8)
                    self.assertNotIn("OD02AB1234", aud_list.text)
                    self.assertNotIn("54321", aud_list.text)
                    self.assertNotIn("1962-05-14", aud_list.text)

                    v_ok = await client.get("/audit/verify")
                    self.assertEqual(v_ok.status_code, 200)
                    self.assertTrue(v_ok.json()["valid"], v_ok.json())

                    exp = await client.get("/audit/export")
                    self.assertEqual(exp.status_code, 200)
                    self.assertIn("public_key_b64", exp.json())

                    tamp = await client.post("/audit/tamper", json={"seq": 3})
                    self.assertEqual(tamp.status_code, 200)
                    self.assertEqual(tamp.json()["tampered_seq"], 3)

                    v_bad = await client.get("/audit/verify")
                    self.assertEqual(v_bad.status_code, 200)
                    self.assertFalse(v_bad.json()["valid"])
                    self.assertEqual(v_bad.json()["first_bad_seq"], 3)
                finally:
                    await app.state.backend.adapter.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
