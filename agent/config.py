"""Runtime configuration for Sarathi Agent guardrails, LLM, and audit."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class AgentSettings:
    portal_base_url: str
    agent_port: int
    agent_db_path: Path
    max_txn_amount_inr: float
    max_session_amount_inr: float
    rate_limit_per_min: int
    max_agent_steps: int
    confirmation_ttl_seconds: int
    gemini_api_key: str
    gemini_model: str
    anthropic_api_key: str
    anthropic_model: str


def get_settings() -> AgentSettings:
    db_raw = os.getenv("AGENT_DB_PATH", "agent/agent.db")
    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)

    return AgentSettings(
        portal_base_url=os.getenv("PORTAL_BASE_URL", "http://127.0.0.1:8001").rstrip("/"),
        agent_port=int(os.getenv("AGENT_PORT", "8000")),
        agent_db_path=db_path,
        max_txn_amount_inr=float(os.getenv("MAX_TXN_AMOUNT_INR", "10000")),
        max_session_amount_inr=float(os.getenv("MAX_SESSION_AMOUNT_INR", "10000")),
        rate_limit_per_min=int(os.getenv("RATE_LIMIT_PER_MIN", "30")),
        max_agent_steps=int(os.getenv("MAX_AGENT_STEPS", "12")),
        confirmation_ttl_seconds=int(os.getenv("CONFIRMATION_TTL_SECONDS", "120")),
        gemini_api_key=(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-20250514").strip(),
    )
