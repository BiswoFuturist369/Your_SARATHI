"""Post-quantum cryptography helpers: ML-DSA-65 (FIPS 204) + SHA3-256.

Uses liboqs-python if installed and functional on the host, otherwise falls back
cleanly to pure-Python dilithium-py (ML_DSA_65), which implements FIPS 204.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_KEYS_DIR = BASE_DIR / "agent" / "keys"
PRIVATE_KEY_FILENAME = "mldsa65_private.key"
PUBLIC_KEY_FILENAME = "mldsa65_public.key"

ALGORITHM_NAME = "ML-DSA-65 (FIPS 204)"
GENESIS_HASH = hashlib.sha3_256(b"SARATHI_AUDIT_GENESIS_V1").hexdigest()

# Try optional liboqs first; fall back to dilithium-py (Windows-safe)
_BACKEND = "dilithium-py"
try:
    import oqs  # type: ignore

    _sig_probe = oqs.Signature("ML-DSA-65")
    _sig_probe.free()
    _BACKEND = "liboqs-python"
except Exception:
    from dilithium_py.ml_dsa import ML_DSA_65


def get_crypto_backend() -> str:
    """Return active ML-DSA-65 implementation name."""
    return _BACKEND


def canonical_json(obj: Any) -> str:
    """Serialize any JSON-compatible value deterministically."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha3_256_hex(data: bytes) -> str:
    """Compute hex-encoded SHA3-256 digest."""
    return hashlib.sha3_256(data).hexdigest()


def compute_entry_hash(entry_fields: dict[str, Any], prev_hash: str) -> str:
    """entry_hash = SHA3-256(canonical_json(entry_fields) || prev_hash)."""
    payload = canonical_json(entry_fields).encode("utf-8") + prev_hash.encode("utf-8")
    return sha3_256_hex(payload)


def compute_merkle_root(hashes: list[str]) -> str:
    """Compute a SHA3-256 Merkle root over a non-empty list of hex hashes."""
    if not hashes:
        return GENESIS_HASH
    level = [bytes.fromhex(h) for h in hashes]
    while len(level) > 1:
        next_level: list[bytes] = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if (i + 1) < len(level) else left
            next_level.append(hashlib.sha3_256(left + right).digest())
        level = next_level
    return level[0].hex()


def public_key_fingerprint(public_key: bytes) -> str:
    """Short deterministic SHA3-256 key ID / fingerprint for the public key."""
    return f"mldsa65-{sha3_256_hex(public_key)[:16]}"


def generate_keypair() -> tuple[bytes, bytes]:
    """Generate a fresh ML-DSA-65 (public_key, private_key) pair."""
    if _BACKEND == "liboqs-python":
        with oqs.Signature("ML-DSA-65") as signer:  # type: ignore[name-defined]
            pk = signer.generate_keypair()
            sk = signer.export_secret_key()
            return pk, sk
    pk, sk = ML_DSA_65.keygen()
    return pk, sk


def sign_message(private_key: bytes, message: bytes) -> bytes:
    """Sign message bytes using ML-DSA-65."""
    if _BACKEND == "liboqs-python":
        with oqs.Signature("ML-DSA-65", secret_key=private_key) as signer:  # type: ignore[name-defined]
            return signer.sign(message)
    return ML_DSA_65.sign(private_key, message)


def verify_signature(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Verify an ML-DSA-65 signature; returns True iff valid."""
    if _BACKEND == "liboqs-python":
        try:
            with oqs.Signature("ML-DSA-65") as verifier:  # type: ignore[name-defined]
                return bool(verifier.verify(message, signature, public_key))
        except Exception:
            return False
    try:
        return bool(ML_DSA_65.verify(public_key, message, signature))
    except Exception:
        return False


def get_keys_dir() -> Path:
    raw = os.getenv("AUDIT_KEYS_DIR", "")
    if raw.strip():
        p = Path(raw)
        return p if p.is_absolute() else (BASE_DIR / p)
    return DEFAULT_KEYS_DIR


def save_keypair(keys_dir: Path | None = None, overwrite: bool = False) -> tuple[Path, Path, str]:
    """Generate and persist ML-DSA-65 keypair; private key restricted to owner (0600)."""
    target_dir = keys_dir or get_keys_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    priv_path = target_dir / PRIVATE_KEY_FILENAME
    pub_path = target_dir / PUBLIC_KEY_FILENAME

    if not overwrite and priv_path.exists() and pub_path.exists():
        pub_bytes = base64.b64decode(pub_path.read_text(encoding="utf-8").strip())
        return priv_path, pub_path, public_key_fingerprint(pub_bytes)

    pk, sk = generate_keypair()
    pub_path.write_text(base64.b64encode(pk).decode("ascii") + "\n", encoding="utf-8")
    priv_path.write_text(base64.b64encode(sk).decode("ascii") + "\n", encoding="utf-8")
    try:
        os.chmod(priv_path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    return priv_path, pub_path, public_key_fingerprint(pk)


def ensure_keys_exist(keys_dir: Path | None = None) -> tuple[bytes, bytes, str]:
    """Load ML-DSA-65 keypair from disk, generating them if absent."""
    target_dir = keys_dir or get_keys_dir()
    priv_path = target_dir / PRIVATE_KEY_FILENAME
    pub_path = target_dir / PUBLIC_KEY_FILENAME
    if not priv_path.exists() or not pub_path.exists():
        save_keypair(target_dir, overwrite=False)
    pk = base64.b64decode(pub_path.read_text(encoding="utf-8").strip())
    sk = base64.b64decode(priv_path.read_text(encoding="utf-8").strip())
    return pk, sk, public_key_fingerprint(pk)


def load_public_key(keys_dir: Path | None = None) -> tuple[bytes, str]:
    target_dir = keys_dir or get_keys_dir()
    pub_path = target_dir / PUBLIC_KEY_FILENAME
    pk = base64.b64decode(pub_path.read_text(encoding="utf-8").strip())
    return pk, public_key_fingerprint(pk)
