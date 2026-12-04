"""Tests for Phase 4: Post-quantum ML-DSA-65 hash-chained audit log, verifier, and tamper demo."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.audit import AuditLogger, tamper_audit_row, verify_db_chain
from agent.pq_crypto import save_keypair
from scripts.reset_demo import reset_all


class Phase4AuditTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_all()

    def test_hash_chain_mldsa65_checkpoints_export_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            keys_dir = tmp_dir / "keys"
            db_path = tmp_dir / "agent_test.db"
            bundle_path = tmp_dir / "audit_export.json"

            save_keypair(keys_dir=keys_dir, overwrite=True)
            audit = AuditLogger(db_path=db_path, keys_dir=keys_dir)

            # Append 12 entries so at least 1 Merkle checkpoint (seq=10) is written
            audit.append("SESS-1", "citizen", "user_message", {"text": "Pay my road tax for OD02AB****"})
            for i in range(1, 10):
                audit.append(
                    "SESS-1",
                    "agent" if i % 2 else "system",
                    "tool_call" if i % 2 else "tool_result",
                    {"step": i, "reg_no": "OD02AB****", "amount": 1240.0},
                    tool_name="get_tax_dues",
                )
            audit.append("SESS-1", "citizen", "confirmation", {"proposal_id": "PROP-1", "amount": 1240.0, "decision": "confirmed"})
            audit.append(
                "SESS-1",
                "system",
                "payment",
                {"data": {"txn_id": "TXN-123", "amount": 1240.0, "reg_no": "OD02AB****"}},
                tool_name="execute_payment",
            )

            # 1. Verify clean chain & checkpoint
            res = verify_db_chain(db_path=db_path, keys_dir=keys_dir)
            self.assertTrue(res["valid"], res)
            self.assertEqual(res["entries_checked"], 12)
            self.assertEqual(res["checkpoints_checked"], 1)
            self.assertIsNone(res["first_bad_seq"])
            self.assertEqual(res["algorithm"], "ML-DSA-65 (FIPS 204)")

            # 2. Verify plain-language summaries & defense-in-depth scrubbing
            entries = audit.list_entries("SESS-1")
            self.assertEqual(len(entries), 12)
            self.assertIn("Completed payment of Rs. 1,240.00", entries[-1]["summary"])
            # Ensure accidental raw reg_no / phone gets scrubbed even if passed directly
            audit.append("SESS-2", "citizen", "user_message", {"text": "Check OD02AB1234 and +919876543210", "otp": "123456"})
            s2_rows = audit.list_entries("SESS-2")
            raw_dump = json.dumps(s2_rows)
            self.assertNotIn("OD02AB1234", raw_dump)
            self.assertNotIn("9876543210", raw_dump)
            self.assertNotIn("123456", raw_dump)

            # 3. Export bundle & verify using standalone verify_audit.py CLI (offline)
            bundle = audit.export_bundle()
            bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
            cli_ok = subprocess.run(
                [sys.executable, str(BASE_DIR / "verify_audit.py"), "--bundle", str(bundle_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cli_ok.returncode, 0, cli_ok.stdout + cli_ok.stderr)
            cli_data = json.loads(cli_ok.stdout)
            self.assertTrue(cli_data["valid"])
            self.assertEqual(cli_data["entries_checked"], 13)

            # 4. Tamper directly with SQLite row seq=5 and prove exact detection
            tamper_audit_row(db_path=db_path, target_seq=5)
            after_tamper = verify_db_chain(db_path=db_path, keys_dir=keys_dir)
            self.assertFalse(after_tamper["valid"])
            self.assertEqual(after_tamper["first_bad_seq"], 5)

            cli_fail = subprocess.run(
                [
                    sys.executable,
                    str(BASE_DIR / "verify_audit.py"),
                    "--db",
                    str(db_path),
                    "--keys-dir",
                    str(keys_dir),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cli_fail.returncode, 1)
            self.assertEqual(json.loads(cli_fail.stdout)["first_bad_seq"], 5)

    def test_tamper_demo_script_on_default_agent_db(self) -> None:
        audit = AuditLogger()
        audit.append("SESS-DEMO", "citizen", "user_message", {"text": "Check tax for OD02AB****"})
        audit.append("SESS-DEMO", "agent", "tool_call", {"reg_no": "OD02AB****"}, tool_name="get_tax_dues")
        audit.append("SESS-DEMO", "system", "tool_result", {"ok": True, "amount": 1240.0}, tool_name="get_tax_dues")

        res_demo = subprocess.run(
            [sys.executable, str(BASE_DIR / "scripts" / "tamper_demo.py"), "2"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_demo.returncode, 0, res_demo.stdout + res_demo.stderr)
        self.assertIn('"first_bad_seq": 2', res_demo.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
