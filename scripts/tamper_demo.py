"""Tamper demo: modifies one audit_log row directly in SQLite and runs verify_db_chain."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.audit import tamper_audit_row, verify_db_chain


def main() -> int:
    target_seq = int(sys.argv[1]) if len(sys.argv) > 1 else None
    before = verify_db_chain()
    print("Before tampering:", json.dumps(before, indent=2))

    tampered = tamper_audit_row(target_seq=target_seq)
    print(f"\nTampered directly in SQLite at seq={tampered['tampered_seq']}!")

    after = verify_db_chain()
    print("\nAfter tampering:", json.dumps(after, indent=2))
    return 0 if (not after["valid"] and after["first_bad_seq"] == tampered["tampered_seq"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
