"""Render / Docker container entrypoint.

1. Generates ML-DSA-65 keys if absent and seeds portal.db + agent.db.
2. Starts the internal Mock Legacy Portal (Flask) on 127.0.0.1:8001.
3. Launches FastAPI + Uvicorn on 0.0.0.0:$PORT.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.pq_crypto import save_keypair
from scripts.reset_demo import reset_all


def _wait_for_portal(url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"Internal portal failed to become ready at {url}")


def main() -> int:
    os.chdir(ROOT)
    print("[Boot] Generating ML-DSA-65 keys if missing...", flush=True)
    save_keypair(overwrite=False)

    print("[Boot] Seeding portal.db and initializing agent.db...", flush=True)
    reset_all()

    portal_host = os.getenv("PORTAL_HOST", "127.0.0.1")
    portal_port = os.getenv("PORTAL_PORT", "8001")
    agent_port = os.getenv("PORT", os.getenv("AGENT_PORT", "8000"))

    print(f"[Boot] Starting internal Mock Portal on {portal_host}:{portal_port}...", flush=True)
    portal_proc = subprocess.Popen(
        [sys.executable, "portal/app.py"],
        cwd=str(ROOT),
    )

    def _shutdown(signum, frame):
        if portal_proc.poll() is None:
            portal_proc.terminate()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    try:
        _wait_for_portal(f"http://{portal_host}:{portal_port}/")
        print("[Boot] Internal Mock Portal ready.", flush=True)

        print(f"[Boot] Starting FastAPI Agent Backend on 0.0.0.0:{agent_port}...", flush=True)
        agent_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "agent.main:app",
                "--host",
                "0.0.0.0",
                "--port",
                str(agent_port),
            ],
            cwd=str(ROOT),
        )
        return agent_proc.wait()
    finally:
        if portal_proc.poll() is None:
            portal_proc.terminate()
            portal_proc.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
