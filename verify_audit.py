"""Standalone offline verifier for Sarathi Agent's ML-DSA-65 hash-chained audit log.

Usage:
  python verify_audit.py                       # Verifies agent/agent.db using agent/keys/mldsa65_public.key
  python verify_audit.py --bundle export.json  # Verifies an exported JSON audit bundle offline
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.audit import verify_audit_records, verify_db_chain
from agent.pq_crypto import public_key_fingerprint


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Sarathi ML-DSA-65 hash-chained audit log")
    parser.add_argument("--db", type=str, default=None, help="Path to agent.db")
    parser.add_argument("--keys-dir", type=str, default=None, help="Directory containing mldsa65_public.key")
    parser.add_argument("--bundle", type=str, default=None, help="Path to exported JSON audit bundle")
    args = parser.parse_args()

    if args.bundle:
        bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
        pk = base64.b64decode(bundle["public_key_b64"])
        fp = bundle.get("public_key_fingerprint") or public_key_fingerprint(pk)
        result = verify_audit_records(
            entries=bundle.get("entries", []),
            checkpoints=bundle.get("checkpoints", []),
            public_key=pk,
            public_key_fingerprint=fp,
        )
    else:
        db_path = Path(args.db) if args.db else None
        keys_dir = Path(args.keys_dir) if args.keys_dir else None
        result = verify_db_chain(db_path=db_path, keys_dir=keys_dir)

    print(json.dumps(result, indent=2))
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
