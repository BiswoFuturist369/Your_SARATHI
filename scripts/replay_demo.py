"""Offline fallback replay script for live stage demos without Wi-Fi or LLM API.

Boots temporary local portal + agent backend in LLM_MODE=replay, walks the full
end-to-end citizen tax payment flow, verifies the ML-DSA-65 audit chain,
demonstrates SQLite tamper detection, and resets cleanly.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import httpx

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.audit import tamper_audit_row, verify_db_chain
from agent.config import AgentSettings
from agent.main import create_agent_app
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
    raise RuntimeError(f"Portal did not start at {url}")


async def _run_replay(portal_url: str) -> None:
    settings = AgentSettings(
        portal_base_url=portal_url,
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
    app = create_agent_app(settings=settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://replay-local") as client:
        try:
            print("[1/6] Creating citizen session (CIT001)...")
            sess_res = (await client.post("/session", json={"citizen_id": "CIT001"})).json()
            sid = sess_res["session_id"]

            print("[2/6] Sending voice/text prompt in offline replay mode: 'Pay my road tax for OD02AB1234'")
            chat_resp = await client.post(
                "/chat",
                json={"session_id": sid, "citizen_id": "CIT001", "message": "Pay my road tax for OD02AB1234", "llm_mode": "replay"},
            )
            prop_id = None
            cur_ev = None
            for line in chat_resp.text.splitlines():
                if line.startswith("event:"):
                    cur_ev = line.split(":", 1)[1].strip()
                elif line.startswith("data:") and cur_ev == "confirmation_required":
                    payload = json.loads(line.split(":", 1)[1].strip())
                    prop_id = payload["proposal_id"]
                    print(f"      -> Confirmation required: Pay Rs. {payload['amount']:,.2f} for {payload['reg_no']} (proposal {prop_id})")

            assert prop_id, "Expected confirmation_required event"

            print("[3/6] Citizen taps Confirm & Pay...")
            conf_res = (await client.post("/confirm", json={"session_id": sid, "proposal_id": prop_id})).json()
            assert conf_res["ok"], conf_res
            txn_id = conf_res["data"]["txn_id"]
            print(f"      -> Payment SUCCESS! Transaction={txn_id}, PDF={conf_res['data']['pdf_path']}")

            print("[4/6] Verifying ML-DSA-65 hash-chained audit log...")
            v_ok = (await client.get("/audit/verify")).json()
            assert v_ok["valid"], v_ok
            print(f"      -> Verified {v_ok['entries_checked']} entries ({v_ok['algorithm']}, key={v_ok['public_key_fingerprint']})")

            print("[5/6] Simulating direct SQLite tamper & re-verifying...")
            tampered = tamper_audit_row(db_path=settings.agent_db_path, target_seq=2)
            v_bad = verify_db_chain(db_path=settings.agent_db_path)
            assert (not v_bad["valid"]) and v_bad["first_bad_seq"] == tampered["tampered_seq"]
            print(f"      -> Tamper detected accurately at seq={v_bad['first_bad_seq']}!")
        finally:
            await app.state.backend.adapter.close()


def main() -> int:
    reset_all()
    portal_url = "http://127.0.0.1:8025"
    env = os.environ.copy()
    env["PORTAL_HOST"] = "127.0.0.1"
    env["PORTAL_PORT"] = "8025"
    env["PORTAL_BASE_URL"] = portal_url
    env["DEMO_CAPTCHA_MODE"] = "solver"
    env["PORTAL_RANDOM_FAILURE_RATE"] = "0.0"

    proc = subprocess.Popen(
        [sys.executable, "portal/app.py"],
        cwd=str(BASE_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for(portal_url)
        asyncio.run(_run_replay(portal_url))
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        print("[6/6] Resetting demo databases back to clean initial state...")
        reset_all()
    print("Offline replay demo completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
