"""Hash-chained, ML-DSA-65 (FIPS 204) signed audit log stored in agent.db."""

from __future__ import annotations

import base64
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.config import get_settings
from agent.pq_crypto import (
    ALGORITHM_NAME,
    GENESIS_HASH,
    compute_entry_hash,
    compute_merkle_root,
    ensure_keys_exist,
    get_crypto_backend,
    load_public_key,
    sign_message,
    verify_signature,
)

CHECKPOINT_INTERVAL = 10

AUDIT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS audit_log (
    seq INTEGER PRIMARY KEY,
    ts_utc TEXT NOT NULL,
    session_id TEXT NOT NULL,
    actor TEXT NOT NULL CHECK (actor IN ('citizen', 'agent', 'system')),
    event_type TEXT NOT NULL CHECK (event_type IN ('user_message', 'tool_call', 'tool_result', 'guardrail_block', 'confirmation', 'payment')),
    tool_name TEXT,
    masked_payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL,
    signature TEXT NOT NULL,
    signer_key_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_checkpoints (
    checkpoint_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    up_to_seq INTEGER NOT NULL,
    merkle_root TEXT NOT NULL,
    last_entry_hash TEXT NOT NULL,
    signature TEXT NOT NULL,
    signer_key_id TEXT NOT NULL,
    ts_utc TEXT NOT NULL
);
"""

_SENSITIVE_KEY_RE = re.compile(r"(otp|captcha|confirmation_token|chassis)", re.IGNORECASE)


def _scrub_unmasked_patterns(obj: Any) -> Any:
    """Defense-in-depth scrub before writing audit payloads to SQLite."""
    if isinstance(obj, dict):
        clean: dict[str, Any] = {}
        for k, v in obj.items():
            if _SENSITIVE_KEY_RE.search(k):
                clean[k] = "[REDACTED]"
            else:
                clean[k] = _scrub_unmasked_patterns(v)
        return clean
    if isinstance(obj, list):
        return [_scrub_unmasked_patterns(i) for i in obj]
    if isinstance(obj, str):
        # Mask any accidental 10-digit phone or unmasked Indian reg number pattern
        s = re.sub(r"\b[A-Z]{2}\d{1,2}[A-Z]{1,3}\d{4}\b", lambda m: m.group(0)[:6] + "****", obj)
        s = re.sub(r"(?:\+91[- ]?)?[6-9]\d{9}\b", "[PHONE_REDACTED]", s)
        return s
    return obj


def describe_entry_for_citizen(entry: dict[str, Any]) -> str:
    """Produce plain-language summary for the citizen app's 'What I did for you' view."""
    ev = entry.get("event_type", "")
    tool = entry.get("tool_name") or ""
    try:
        payload = json.loads(entry.get("masked_payload_json") or "{}")
    except Exception:
        payload = {}

    if ev == "user_message":
        text = str(payload.get("text", "")).strip()
        return f"You asked: \"{text[:80]}\"" if text else "You sent a request"
    if ev == "confirmation":
        amt = payload.get("amount")
        decision = payload.get("decision", "confirmed")
        if decision == "rejected":
            return "You cancelled the payment request"
        if amt is not None:
            return f"You approved a payment of Rs. {float(amt):,.2f}"
        return "You confirmed the payment"
    if ev == "guardrail_block":
        reason = payload.get("reason") or "Blocked by safety guardrail"
        return f"Safety check blocked an unsafe action ({reason})"
    if ev == "payment":
        data = payload.get("data") or {}
        amt = data.get("amount")
        txn = data.get("txn_id", "")
        if amt is not None:
            return f"Completed payment of Rs. {float(amt):,.2f} (Receipt {txn})"
        return "Completed portal payment"
    if ev == "tool_call":
        mapping = {
            "lookup_vehicle": "Signed in to the transport portal for your vehicle",
            "get_tax_dues": "Checked your road tax dues",
            "get_pending_challans": "Checked your pending traffic challans",
            "get_application_status": "Checked your driving licence application status",
            "download_receipt": "Downloaded your payment receipt PDF",
            "prepare_payment": "Prepared payment summary for your review",
            "execute_payment": "Submitted confirmed payment on bank gateway",
        }
        return mapping.get(tool, f"Ran portal action: {tool}")
    if ev == "tool_result":
        ok = payload.get("ok", True)
        if not ok:
            return f"Portal step '{tool}' reported: {payload.get('error_message', 'error')}"
        if tool == "get_tax_dues":
            total = (payload.get("data") or {}).get("total_unpaid_amount", 0)
            return f"Found unpaid road tax of Rs. {float(total):,.2f}"
        if tool == "get_pending_challans":
            total = (payload.get("data") or {}).get("total_pending_amount", 0)
            return f"Found pending challans totaling Rs. {float(total):,.2f}"
        if tool == "prepare_payment":
            amt = (payload.get("data") or {}).get("amount", 0)
            return f"Prepared Rs. {float(amt):,.2f} payment — awaiting your confirmation"
        return f"Finished step: {tool}"
    return f"{ev}: {tool or 'system'}"


class AuditLogger:
    """Append-only hash-chained and ML-DSA-65 signed audit store."""

    def __init__(self, db_path: Path | None = None, keys_dir: Path | None = None) -> None:
        self.db_path = db_path or get_settings().agent_db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.keys_dir = keys_dir
        self._lock = threading.Lock()
        self._pk, self._sk, self._key_id = ensure_keys_exist(self.keys_dir)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(AUDIT_SCHEMA_SQL)
            conn.commit()
        finally:
            conn.close()

    def append(
        self,
        session_id: str,
        actor: str,
        event_type: str,
        masked_payload: dict[str, Any] | list[Any],
        tool_name: str | None = None,
    ) -> dict[str, Any]:
        """Append a new entry, compute SHA3-256 chain hash, and sign with ML-DSA-65."""
        safe_payload = _scrub_unmasked_patterns(masked_payload)
        masked_payload_json = json.dumps(safe_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        ts_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        with self._lock:
            conn = self._connect()
            try:
                last = conn.execute(
                    "SELECT seq, entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1"
                ).fetchone()
                seq = (int(last["seq"]) + 1) if last else 1
                prev_hash = str(last["entry_hash"]) if last else GENESIS_HASH

                entry_fields = {
                    "seq": seq,
                    "ts_utc": ts_utc,
                    "session_id": session_id,
                    "actor": actor,
                    "event_type": event_type,
                    "tool_name": tool_name,
                    "masked_payload_json": masked_payload_json,
                }
                entry_hash = compute_entry_hash(entry_fields, prev_hash)
                sig_bytes = sign_message(self._sk, entry_hash.encode("utf-8"))
                sig_b64 = base64.b64encode(sig_bytes).decode("ascii")

                conn.execute(
                    """
                    INSERT INTO audit_log
                    (seq, ts_utc, session_id, actor, event_type, tool_name, masked_payload_json, prev_hash, entry_hash, signature, signer_key_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        seq,
                        ts_utc,
                        session_id,
                        actor,
                        event_type,
                        tool_name,
                        masked_payload_json,
                        prev_hash,
                        entry_hash,
                        sig_b64,
                        self._key_id,
                    ),
                )

                # Write a signed Merkle checkpoint every N=10 entries
                if seq % CHECKPOINT_INTERVAL == 0:
                    start_seq = seq - CHECKPOINT_INTERVAL + 1
                    window = conn.execute(
                        "SELECT entry_hash FROM audit_log WHERE seq BETWEEN ? AND ? ORDER BY seq ASC",
                        (start_seq, seq),
                    ).fetchall()
                    merkle_root = compute_merkle_root([r["entry_hash"] for r in window])
                    cp_msg = f"{seq}:{merkle_root}:{entry_hash}".encode("utf-8")
                    cp_sig_b64 = base64.b64encode(sign_message(self._sk, cp_msg)).decode("ascii")
                    conn.execute(
                        """
                        INSERT INTO audit_checkpoints
                        (up_to_seq, merkle_root, last_entry_hash, signature, signer_key_id, ts_utc)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (seq, merkle_root, entry_hash, cp_sig_b64, self._key_id, ts_utc),
                    )
                conn.commit()
            finally:
                conn.close()

        return {
            "seq": seq,
            "ts_utc": ts_utc,
            "session_id": session_id,
            "actor": actor,
            "event_type": event_type,
            "tool_name": tool_name,
            "entry_hash": entry_hash,
            "signer_key_id": self._key_id,
        }

    def list_entries(self, session_id: str | None = None) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM audit_log WHERE session_id = ? ORDER BY seq ASC",
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM audit_log ORDER BY seq ASC").fetchall()
        finally:
            conn.close()
        out = []
        for r in rows:
            d = dict(r)
            d["summary"] = describe_entry_for_citizen(d)
            out.append(d)
        return out

    def export_bundle(self, session_id: str | None = None) -> dict[str, Any]:
        """Export entries, checkpoints, and public key for offline verification."""
        conn = self._connect()
        try:
            if session_id:
                entries = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM audit_log WHERE session_id = ? ORDER BY seq ASC",
                        (session_id,),
                    ).fetchall()
                ]
            else:
                entries = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY seq ASC").fetchall()]
            checkpoints = [
                dict(r)
                for r in conn.execute("SELECT * FROM audit_checkpoints ORDER BY up_to_seq ASC").fetchall()
            ]
        finally:
            conn.close()
        return {
            "algorithm": ALGORITHM_NAME,
            "backend": get_crypto_backend(),
            "public_key_b64": base64.b64encode(self._pk).decode("ascii"),
            "public_key_fingerprint": self._key_id,
            "genesis_hash": GENESIS_HASH,
            "checkpoint_interval": CHECKPOINT_INTERVAL,
            "entries": entries,
            "checkpoints": checkpoints,
        }


def verify_audit_records(
    entries: list[dict[str, Any]],
    checkpoints: list[dict[str, Any]],
    public_key: bytes,
    public_key_fingerprint: str,
) -> dict[str, Any]:
    """Walk the hash chain, ML-DSA-65 signatures, and checkpoints."""
    if not entries:
        return {
            "valid": True,
            "entries_checked": 0,
            "checkpoints_checked": 0,
            "first_bad_seq": None,
            "reason": "Audit log is empty.",
            "algorithm": ALGORITHM_NAME,
            "backend": get_crypto_backend(),
            "public_key_fingerprint": public_key_fingerprint,
        }

    expected_prev = GENESIS_HASH
    expected_seq = 1
    entry_hashes_by_seq: dict[int, str] = {}

    for row in entries:
        seq = int(row["seq"])
        if seq != expected_seq:
            return {
                "valid": False,
                "entries_checked": expected_seq - 1,
                "checkpoints_checked": 0,
                "first_bad_seq": expected_seq,
                "reason": f"Sequence gap or out-of-order row: expected seq={expected_seq}, got seq={seq}.",
                "algorithm": ALGORITHM_NAME,
                "backend": get_crypto_backend(),
                "public_key_fingerprint": public_key_fingerprint,
            }

        if row["prev_hash"] != expected_prev:
            return {
                "valid": False,
                "entries_checked": seq,
                "checkpoints_checked": 0,
                "first_bad_seq": seq,
                "reason": f"Broken prev_hash link at seq={seq}.",
                "algorithm": ALGORITHM_NAME,
                "backend": get_crypto_backend(),
                "public_key_fingerprint": public_key_fingerprint,
            }

        entry_fields = {
            "seq": seq,
            "ts_utc": row["ts_utc"],
            "session_id": row["session_id"],
            "actor": row["actor"],
            "event_type": row["event_type"],
            "tool_name": row["tool_name"],
            "masked_payload_json": row["masked_payload_json"],
        }
        recomputed_hash = compute_entry_hash(entry_fields, row["prev_hash"])
        if recomputed_hash != row["entry_hash"]:
            return {
                "valid": False,
                "entries_checked": seq,
                "checkpoints_checked": 0,
                "first_bad_seq": seq,
                "reason": f"Hash mismatch at seq={seq} (row contents modified after signing).",
                "algorithm": ALGORITHM_NAME,
                "backend": get_crypto_backend(),
                "public_key_fingerprint": public_key_fingerprint,
            }

        try:
            sig_bytes = base64.b64decode(row["signature"])
        except Exception:
            sig_bytes = b""

        if not verify_signature(public_key, recomputed_hash.encode("utf-8"), sig_bytes):
            return {
                "valid": False,
                "entries_checked": seq,
                "checkpoints_checked": 0,
                "first_bad_seq": seq,
                "reason": f"Invalid ML-DSA-65 signature at seq={seq}.",
                "algorithm": ALGORITHM_NAME,
                "backend": get_crypto_backend(),
                "public_key_fingerprint": public_key_fingerprint,
            }

        entry_hashes_by_seq[seq] = recomputed_hash
        expected_prev = recomputed_hash
        expected_seq += 1

    # Verify Merkle checkpoints
    cp_checked = 0
    for cp in checkpoints:
        up_to = int(cp["up_to_seq"])
        start = max(1, up_to - CHECKPOINT_INTERVAL + 1)
        window_hashes = [entry_hashes_by_seq.get(s, "") for s in range(start, up_to + 1)]
        if any(not h for h in window_hashes):
            return {
                "valid": False,
                "entries_checked": len(entries),
                "checkpoints_checked": cp_checked,
                "first_bad_seq": up_to,
                "reason": f"Missing entry for checkpoint up_to_seq={up_to}.",
                "algorithm": ALGORITHM_NAME,
                "backend": get_crypto_backend(),
                "public_key_fingerprint": public_key_fingerprint,
            }
        expected_root = compute_merkle_root(window_hashes)
        if expected_root != cp["merkle_root"]:
            return {
                "valid": False,
                "entries_checked": len(entries),
                "checkpoints_checked": cp_checked,
                "first_bad_seq": up_to,
                "reason": f"Checkpoint Merkle root mismatch at up_to_seq={up_to}.",
                "algorithm": ALGORITHM_NAME,
                "backend": get_crypto_backend(),
                "public_key_fingerprint": public_key_fingerprint,
            }
        cp_msg = f"{up_to}:{cp['merkle_root']}:{cp['last_entry_hash']}".encode("utf-8")
        try:
            cp_sig = base64.b64decode(cp["signature"])
        except Exception:
            cp_sig = b""
        if not verify_signature(public_key, cp_msg, cp_sig):
            return {
                "valid": False,
                "entries_checked": len(entries),
                "checkpoints_checked": cp_checked,
                "first_bad_seq": up_to,
                "reason": f"Invalid ML-DSA-65 checkpoint signature at up_to_seq={up_to}.",
                "algorithm": ALGORITHM_NAME,
                "backend": get_crypto_backend(),
                "public_key_fingerprint": public_key_fingerprint,
            }
        cp_checked += 1

    return {
        "valid": True,
        "entries_checked": len(entries),
        "checkpoints_checked": cp_checked,
        "first_bad_seq": None,
        "reason": "All hash links, ML-DSA-65 signatures, and checkpoints verified.",
        "algorithm": ALGORITHM_NAME,
        "backend": get_crypto_backend(),
        "public_key_fingerprint": public_key_fingerprint,
    }


def verify_db_chain(db_path: Path | None = None, keys_dir: Path | None = None) -> dict[str, Any]:
    """Verify the full audit_log + audit_checkpoints tables in agent.db."""
    target_db = db_path or get_settings().agent_db_path
    pk, key_id = load_public_key(keys_dir)
    if not target_db.exists():
        return verify_audit_records([], [], pk, key_id)

    conn = sqlite3.connect(str(target_db), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        entries = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY seq ASC").fetchall()]
        checkpoints = [dict(r) for r in conn.execute("SELECT * FROM audit_checkpoints ORDER BY up_to_seq ASC").fetchall()]
    finally:
        conn.close()
    return verify_audit_records(entries, checkpoints, pk, key_id)


def tamper_audit_row(db_path: Path | None = None, target_seq: int | None = None) -> dict[str, Any]:
    """Tamper directly with one row in SQLite (demo helper to prove detection)."""
    target_db = db_path or get_settings().agent_db_path
    conn = sqlite3.connect(str(target_db), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        if target_seq is None:
            rows = conn.execute("SELECT seq FROM audit_log ORDER BY seq ASC").fetchall()
            if not rows:
                raise RuntimeError("No audit_log rows exist to tamper with.")
            # Pick row 2 if multiple rows exist, else row 1
            target_seq = int(rows[1]["seq"] if len(rows) > 1 else rows[0]["seq"])

        row = conn.execute("SELECT seq, masked_payload_json FROM audit_log WHERE seq = ?", (target_seq,)).fetchone()
        if not row:
            raise RuntimeError(f"Audit entry seq={target_seq} not found.")

        try:
            payload = json.loads(row["masked_payload_json"])
        except Exception:
            payload = {"raw": row["masked_payload_json"]}

        if isinstance(payload, dict):
            payload["_tampered_amount_inr"] = 999999
        else:
            payload = {"_tampered": True, "orig": payload}

        tampered_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        conn.execute(
            "UPDATE audit_log SET masked_payload_json = ? WHERE seq = ?",
            (tampered_json, target_seq),
        )
        conn.commit()
        return {"tampered_seq": target_seq, "new_payload_json": tampered_json}
    finally:
        conn.close()
