"""End-to-end smoke tests for Phase 1 Mock Legacy Portal (Rajya Parivahan Sewa)."""

from __future__ import annotations

import os
import re
import sys
import time
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from portal.app import create_app
from portal.db import get_connection
from scripts.reset_demo import reset_all


def _extract_hidden(html: str, name: str) -> str:
    m = re.search(rf'name="{re.escape(name)}"\s+value="([^"]*)"', html)
    if not m:
        m = re.search(rf'value="([^"]*)"\s+name="{re.escape(name)}"', html)
    assert m, f"Hidden input '{name}' not found in HTML"
    return m.group(1)


class Phase1PortalTest(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["DEMO_CAPTCHA_MODE"] = "solver"
        os.environ["PORTAL_RANDOM_FAILURE_RATE"] = "0.0"
        os.environ["PORTAL_SESSION_TIMEOUT_SECONDS"] = "180"
        reset_all()
        self.app = create_app()
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        os.environ["DEMO_CAPTCHA_MODE"] = "solver"
        os.environ["PORTAL_RANDOM_FAILURE_RATE"] = "0.0"
        os.environ["PORTAL_SESSION_TIMEOUT_SECONDS"] = "180"

    def _login(self, reg_no: str = "OD02AB1234", chassis_last5: str = "54321") -> None:
        r = self.client.get("/login")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        csrf = _extract_hidden(html, "csrf_token")
        cap_id = _extract_hidden(html, "captcha_id")

        cap_ans = self.client.get(f"/_demo/captcha_answer?captcha_id={cap_id}").get_data(as_text=True)
        self.assertTrue(len(cap_ans) >= 4)

        r2 = self.client.post(
            "/login",
            data={
                "csrf_token": csrf,
                "captcha_id": cap_id,
                "regn_no": reg_no,
                "chassis_last5": chassis_last5,
                "captcha_text": cap_ans,
            },
            follow_redirects=True,
        )
        self.assertEqual(r2.status_code, 200)
        otp_html = r2.get_data(as_text=True)
        self.assertIn("123456", otp_html)
        csrf_otp = _extract_hidden(otp_html, "csrf_token")

        r3 = self.client.post(
            "/otp",
            data={"csrf_token": csrf_otp, "otp_code": "123456"},
            follow_redirects=True,
        )
        self.assertEqual(r3.status_code, 200)
        self.assertIn("Citizen Dashboard", r3.get_data(as_text=True))

    def test_seed_counts_and_home_page(self) -> None:
        conn = get_connection()
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM citizens").fetchone()[0], 6)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0], 8)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM challans").fetchone()[0], 4)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0], 5)
        conn.close()

        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        body = home.get_data(as_text=True)
        self.assertIn("DEMONSTRATION PROTOTYPE, NOT A GOVERNMENT WEBSITE", body)
        self.assertIn("Rajya Parivahan Sewa", body)

    def test_full_road_tax_payment_and_duplicate_refresh_block(self) -> None:
        self._login("OD02AB1234", "54321")

        # Step 1: Select vehicle
        r1 = self.client.get("/tax/select-vehicle")
        csrf1 = _extract_hidden(r1.get_data(as_text=True), "csrf_token")
        r2 = self.client.post(
            "/tax/select-vehicle",
            data={"csrf_token": csrf1, "registration_number": "OD02AB1234"},
            follow_redirects=True,
        )
        self.assertEqual(r2.status_code, 200)

        # Step 2: Select tax type
        csrf2 = _extract_hidden(r2.get_data(as_text=True), "csrf_token")
        r3 = self.client.post(
            "/tax/select-type",
            data={
                "csrf_token": csrf2,
                "vehicle_no": "OD02AB1234",
                "tax_mode": "ALL_UNPAID",
                "tax_period": "CURRENT",
            },
            follow_redirects=True,
        )
        self.assertEqual(r3.status_code, 200)
        self.assertIn("TAX-101", r3.get_data(as_text=True))

        # Step 3: Review dues
        csrf3 = _extract_hidden(r3.get_data(as_text=True), "csrf_token")
        r4 = self.client.post(
            "/tax/review",
            data={"csrf_token": csrf3, "tax_due_ids": ["TAX-101"]},
            follow_redirects=True,
        )
        self.assertEqual(r4.status_code, 200)
        self.assertIn("Back button is disabled", r4.get_data(as_text=True))

        # Step 4: Declaration
        csrf4 = _extract_hidden(r4.get_data(as_text=True), "csrf_token")
        r5 = self.client.post(
            "/payment/declaration",
            data={"csrf_token": csrf4, "declaration_agree": "YES"},
            follow_redirects=True,
        )
        self.assertEqual(r5.status_code, 200)

        # Step 5: Payment CAPTCHA
        html5 = r5.get_data(as_text=True)
        csrf5 = _extract_hidden(html5, "csrf_token")
        cap5 = _extract_hidden(html5, "captcha_id")
        ans5 = self.client.get(f"/_demo/captcha_answer?captcha_id={cap5}").get_data(as_text=True)
        r6 = self.client.post(
            "/payment/captcha",
            data={"csrf_token": csrf5, "captcha_id": cap5, "captcha_text": ans5},
            follow_redirects=True,
        )
        self.assertEqual(r6.status_code, 200)
        html6 = r6.get_data(as_text=True)
        self.assertIn("RASHTRIYA e-PAY BANK PAYMENT GATEWAY", html6)

        # Legacy quirk: refreshing bank gateway triggers Duplicate transaction detected
        refresh_try = self.client.get("/payment/gateway")
        self.assertEqual(refresh_try.status_code, 409)
        self.assertIn("Duplicate transaction detected", refresh_try.get_data(as_text=True))

        # Re-run declaration -> captcha -> gateway without refreshing and complete payment
        self.client.get("/tax/select-vehicle")
        r_rev = self.client.get("/tax/review")
        c_rev = _extract_hidden(r_rev.get_data(as_text=True), "csrf_token")
        r_dec = self.client.post("/tax/review", data={"csrf_token": c_rev, "tax_due_ids": ["TAX-101"]}, follow_redirects=True)
        c_dec = _extract_hidden(r_dec.get_data(as_text=True), "csrf_token")
        r_cap = self.client.post("/payment/declaration", data={"csrf_token": c_dec, "declaration_agree": "YES"}, follow_redirects=True)
        h_cap = r_cap.get_data(as_text=True)
        c_cap = _extract_hidden(h_cap, "csrf_token")
        cid = _extract_hidden(h_cap, "captcha_id")
        cans = self.client.get(f"/_demo/captcha_answer?captcha_id={cid}").get_data(as_text=True)
        r_gw = self.client.post("/payment/captcha", data={"csrf_token": c_cap, "captcha_id": cid, "captcha_text": cans}, follow_redirects=True)
        h_gw = r_gw.get_data(as_text=True)
        c_gw = _extract_hidden(h_gw, "csrf_token")
        nonce = _extract_hidden(h_gw, "gateway_nonce")

        r_done = self.client.post(
            "/payment/gateway",
            data={"csrf_token": c_gw, "gateway_nonce": nonce, "payment_mode": "NETBANKING"},
            follow_redirects=True,
        )
        self.assertEqual(r_done.status_code, 200)
        done_html = r_done.get_data(as_text=True)
        self.assertIn("Download receipt (PDF)", done_html)
        m_pdf = re.search(r'href="(/receipts/[^"]+/pdf)"', done_html)
        self.assertIsNotNone(m_pdf)
        pdf_resp = self.client.get(m_pdf.group(1))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.data.startswith(b"%PDF"))

        # Confirm DB updated
        conn = get_connection()
        status = conn.execute("SELECT status FROM tax_dues WHERE id = 'TAX-101'").fetchone()["status"]
        conn.close()
        self.assertEqual(status, "PAID")

    def test_challan_payment_and_application_status(self) -> None:
        # Public Application Status lookup
        r_app = self.client.get("/application-status")
        csrf_app = _extract_hidden(r_app.get_data(as_text=True), "csrf_token")
        r_res = self.client.post(
            "/application-status",
            data={"csrf_token": csrf_app, "app_no": "DLAPP20260001", "dob": "1962-05-14"},
        )
        self.assertEqual(r_res.status_code, 200)
        self.assertIn("APPROVED - Ready for Print", r_res.get_data(as_text=True))

        # Challan Payment
        self._login("OD02AB1234", "54321")
        r_ch = self.client.get("/challan/list")
        h_ch = r_ch.get_data(as_text=True)
        self.assertIn("CHL-2026-001", h_ch)
        c_ch = _extract_hidden(h_ch, "csrf_token")
        r_dec = self.client.post("/challan/list", data={"csrf_token": c_ch, "veh_reg_no": "OD02AB1234", "challan_ids": ["CHL-2026-001"]}, follow_redirects=True)
        c_dec = _extract_hidden(r_dec.get_data(as_text=True), "csrf_token")
        r_cap = self.client.post("/payment/declaration", data={"csrf_token": c_dec, "declaration_agree": "YES"}, follow_redirects=True)
        h_cap = r_cap.get_data(as_text=True)
        c_cap = _extract_hidden(h_cap, "csrf_token")
        cid = _extract_hidden(h_cap, "captcha_id")
        cans = self.client.get(f"/_demo/captcha_answer?captcha_id={cid}").get_data(as_text=True)
        r_gw = self.client.post("/payment/captcha", data={"csrf_token": c_cap, "captcha_id": cid, "captcha_text": cans}, follow_redirects=True)
        h_gw = r_gw.get_data(as_text=True)
        c_gw = _extract_hidden(h_gw, "csrf_token")
        nonce = _extract_hidden(h_gw, "gateway_nonce")
        r_done = self.client.post("/payment/gateway", data={"csrf_token": c_gw, "gateway_nonce": nonce, "payment_mode": "UPI_DEMO"}, follow_redirects=True)
        self.assertEqual(r_done.status_code, 200)
        self.assertIn("Download receipt (PDF)", r_done.get_data(as_text=True))

    def test_session_timeout_and_human_captcha_mode(self) -> None:
        os.environ["PORTAL_SESSION_TIMEOUT_SECONDS"] = "1"
        self._login("OD02AB1234", "54321")
        time.sleep(1.2)
        expired = self.client.get("/dashboard")
        self.assertEqual(expired.status_code, 401)
        self.assertIn("Session Expired. Please login again.", expired.get_data(as_text=True))

        os.environ["DEMO_CAPTCHA_MODE"] = "human"
        r = self.client.get("/login")
        cap_id = _extract_hidden(r.get_data(as_text=True), "captcha_id")
        cheat = self.client.get(f"/_demo/captcha_answer?captcha_id={cap_id}")
        self.assertEqual(cheat.status_code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
