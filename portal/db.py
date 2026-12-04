"""SQLite database helpers and schema initialization for portal.db."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def get_db_path() -> Path:
    """Resolve the portal SQLite database path from env or default."""
    raw = os.getenv("PORTAL_DB_PATH", "portal/portal.db")
    path = Path(raw)
    if not path.is_absolute():
        path = BASE_DIR / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with row_factory and foreign keys enabled."""
    target = db_path or get_db_path()
    conn = sqlite3.connect(str(target), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS citizens (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    phone_masked TEXT NOT NULL,
    dob TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vehicles (
    reg_no TEXT PRIMARY KEY,
    chassis_last5 TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    class TEXT NOT NULL,
    fuel TEXT NOT NULL,
    reg_date TEXT NOT NULL,
    FOREIGN KEY (owner_id) REFERENCES citizens(id)
);

CREATE TABLE IF NOT EXISTS tax_dues (
    id TEXT PRIMARY KEY,
    reg_no TEXT NOT NULL,
    tax_type TEXT NOT NULL,
    period TEXT NOT NULL,
    amount REAL NOT NULL,
    due_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('UNPAID', 'PAID')),
    FOREIGN KEY (reg_no) REFERENCES vehicles(reg_no)
);

CREATE TABLE IF NOT EXISTS challans (
    id TEXT PRIMARY KEY,
    reg_no TEXT NOT NULL,
    offence TEXT NOT NULL,
    amount REAL NOT NULL,
    date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'PAID')),
    FOREIGN KEY (reg_no) REFERENCES vehicles(reg_no)
);

CREATE TABLE IF NOT EXISTS applications (
    app_no TEXT PRIMARY KEY,
    citizen_id TEXT NOT NULL,
    type TEXT NOT NULL,
    dob TEXT NOT NULL,
    status TEXT NOT NULL,
    last_updated TEXT NOT NULL,
    FOREIGN KEY (citizen_id) REFERENCES citizens(id)
);

CREATE TABLE IF NOT EXISTS payments (
    txn_id TEXT PRIMARY KEY,
    reg_no TEXT NOT NULL,
    kind TEXT NOT NULL,
    amount REAL NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (reg_no) REFERENCES vehicles(reg_no)
);

CREATE TABLE IF NOT EXISTS receipts (
    txn_id TEXT PRIMARY KEY,
    html TEXT NOT NULL,
    pdf_path TEXT NOT NULL,
    FOREIGN KEY (txn_id) REFERENCES payments(txn_id)
);

CREATE TABLE IF NOT EXISTS portal_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS captcha_challenges (
    captcha_id TEXT PRIMARY KEY,
    answer TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    """Create all portal tables if they do not exist."""
    conn.executescript(SCHEMA_SQL)
    conn.commit()
