"""Generate ML-DSA-65 (FIPS 204) signing keys for the Sarathi audit log."""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agent.pq_crypto import get_crypto_backend, save_keypair


def main() -> None:
    overwrite = "--force" in sys.argv
    priv_path, pub_path, key_id = save_keypair(overwrite=overwrite)
    print(f"ML-DSA-65 keys ready (backend={get_crypto_backend()})")
    print(f"  Key ID      : {key_id}")
    print(f"  Public key  : {pub_path}")
    print(f"  Private key : {priv_path}")


if __name__ == "__main__":
    main()
