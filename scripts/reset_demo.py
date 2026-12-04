"""Wipe and reseed portal.db (and agent.db in later phases) in under 5 seconds."""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from dotenv import load_dotenv

load_dotenv(BASE_DIR / ".env")

from agent.audit import AuditLogger
from agent.pq_crypto import save_keypair
from portal.receipts import get_receipts_dir
from portal.seed import seed_portal


def reset_all() -> None:
    t0 = time.perf_counter()

    # Clear generated PDF receipts before reseeding
    receipts_dir = get_receipts_dir()
    if receipts_dir.exists():
        shutil.rmtree(receipts_dir, ignore_errors=True)
    receipts_dir.mkdir(parents=True, exist_ok=True)

    portal_db = seed_portal(wipe=True)

    # Ensure ML-DSA-65 keys exist and recreate fresh agent.db audit tables
    save_keypair(overwrite=False)
    agent_db = BASE_DIR / os.getenv("AGENT_DB_PATH", "agent/agent.db")
    if agent_db.exists():
        agent_db.unlink()
    AuditLogger(db_path=agent_db)

    elapsed = time.perf_counter() - t0
    print(f"Reset complete in {elapsed:.2f}s. Portal DB: {portal_db} | Agent DB: {agent_db}")


if __name__ == "__main__":
    reset_all()
