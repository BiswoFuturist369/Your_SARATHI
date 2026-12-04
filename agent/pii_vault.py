"""Reversible server-side PII masking vault for Sarathi Agent.

Ensures raw PII (vehicle registration numbers, chassis suffixes, phone numbers,
dates of birth, application numbers, and citizen names) never leaves the
server boundary to logs, the audit table, or the LLM prompt/tool context.
"""

from __future__ import annotations

import re
from typing import Any


REG_NO_PATTERN = re.compile(r"\b[A-Z]{2}\d{1,2}[A-Z]{1,3}\d{1,4}\b")
APP_NO_PATTERN = re.compile(r"\bDLAPP\d{6,12}\b")
DOB_PATTERN = re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")
PHONE_PATTERN = re.compile(r"(?:\+91[- ]?)?[6-9]\d{9}\b|\+91-\d{2}XXXX\d{4}")


class PIIVault:
    """Session-scoped bidirectional vault mapping raw PII <-> masked placeholders."""

    def __init__(self) -> None:
        self._raw_to_masked: dict[str, str] = {}
        self._masked_to_raw: dict[str, str] = {}
        self._counters: dict[str, int] = {}

    def register_citizen_pii(
        self,
        name: str,
        phone_masked: str,
        dob: str,
        vehicles: list[dict[str, str]] | tuple[dict[str, str], ...],
        applications: list[str] | tuple[str, ...],
    ) -> None:
        """Pre-register known citizen PII so even substrings in portal/user text are masked."""
        self.mask_name(name)
        self.mask_phone(phone_masked)
        self.mask_dob(dob)
        for v in vehicles:
            self.mask_reg_no(v["reg_no"])
            if "chassis_last5" in v:
                self.mask_chassis(v["chassis_last5"])
        for app_no in applications:
            self.mask_app_no(app_no)

    def register_secret(self, raw: str, placeholder: str) -> str:
        clean = raw.strip()
        if not clean:
            return clean
        self._raw_to_masked[clean] = placeholder
        # Only store reversible mapping when placeholder isn't generic redaction
        if placeholder != "[CHASSIS_REDACTED]":
            self._masked_to_raw[placeholder] = clean
        return placeholder

    def mask_reg_no(self, reg_no: str) -> str:
        clean = reg_no.strip().upper()
        if not re.match(r"^[A-Z0-9]{4,16}$", clean):
            return "[INVALID_REG]"
        if clean in self._raw_to_masked:
            return self._raw_to_masked[clean]
        prefix = clean[:6] if len(clean) >= 6 else clean[:2]
        candidate = f"{prefix}****"
        if candidate in self._masked_to_raw and self._masked_to_raw[candidate] != clean:
            idx = self._counters.get(candidate, 1) + 1
            self._counters[candidate] = idx
            candidate = f"{prefix}****#{idx}"
        self._raw_to_masked[clean] = candidate
        self._masked_to_raw[candidate] = clean
        return candidate

    def mask_app_no(self, app_no: str) -> str:
        clean = app_no.strip().upper()
        if clean in self._raw_to_masked:
            return self._raw_to_masked[clean]
        prefix = clean[:5] if len(clean) >= 7 else clean[:2]
        suffix = clean[-2:] if len(clean) >= 7 else ""
        candidate = f"{prefix}****{suffix}"
        if candidate in self._masked_to_raw and self._masked_to_raw[candidate] != clean:
            idx = self._counters.get(candidate, 1) + 1
            self._counters[candidate] = idx
            candidate = f"{prefix}****{suffix}#{idx}"
        self._raw_to_masked[clean] = candidate
        self._masked_to_raw[candidate] = clean
        return candidate

    def mask_dob(self, dob: str) -> str:
        clean = dob.strip()
        if clean in self._raw_to_masked:
            return self._raw_to_masked[clean]
        idx = self._counters.get("DOB", 0) + 1
        self._counters["DOB"] = idx
        placeholder = f"[DOB_{idx}]"
        self._raw_to_masked[clean] = placeholder
        self._masked_to_raw[placeholder] = clean
        return placeholder

    def mask_phone(self, phone: str) -> str:
        clean = phone.strip()
        if clean in self._raw_to_masked:
            return self._raw_to_masked[clean]
        idx = self._counters.get("PHONE", 0) + 1
        self._counters["PHONE"] = idx
        placeholder = f"[PHONE_{idx}]"
        self._raw_to_masked[clean] = placeholder
        self._masked_to_raw[placeholder] = clean
        return placeholder

    def mask_chassis(self, chassis_last5: str) -> str:
        clean = chassis_last5.strip().upper()
        if not clean:
            return clean
        if clean in self._raw_to_masked:
            return self._raw_to_masked[clean]
        idx = self._counters.get("CHASSIS", 0) + 1
        self._counters["CHASSIS"] = idx
        placeholder = f"[CHASSIS_{idx}]"
        self._raw_to_masked[clean] = placeholder
        self._masked_to_raw[placeholder] = clean
        return placeholder

    def mask_name(self, name: str) -> str:
        clean = name.strip()
        if not clean:
            return clean
        if clean in self._raw_to_masked:
            return self._raw_to_masked[clean]
        idx = self._counters.get("CITIZEN", 0) + 1
        self._counters["CITIZEN"] = idx
        placeholder = f"[CITIZEN_{idx}]"
        self._raw_to_masked[clean] = placeholder
        self._masked_to_raw[placeholder] = clean
        return placeholder

    def mask_text(self, text: str) -> str:
        """Replace all registered and pattern-matched PII occurrences inside free text."""
        if not text:
            return text
        out = text
        # Replace longer raw secrets first to avoid partial collisions
        for raw in sorted(self._raw_to_masked.keys(), key=len, reverse=True):
            masked = self._raw_to_masked[raw]
            if len(raw) >= 4:
                out = re.sub(re.escape(raw), masked, out, flags=re.IGNORECASE)

        # Catch any unregistered vehicle reg numbers, application numbers, phones
        out = REG_NO_PATTERN.sub(lambda m: self.mask_reg_no(m.group(0)), out)
        out = APP_NO_PATTERN.sub(lambda m: self.mask_app_no(m.group(0)), out)
        out = PHONE_PATTERN.sub(lambda m: self.mask_phone(m.group(0)), out)
        return out

    def unmask_text(self, text: str) -> str:
        """Restore masked placeholders back to real values for tool execution."""
        if not text:
            return text
        out = text
        for masked in sorted(self._masked_to_raw.keys(), key=len, reverse=True):
            raw = self._masked_to_raw[masked]
            out = out.replace(masked, raw)
        return out

    def mask_obj(self, obj: Any, key_hint: str = "") -> Any:
        """Recursively mask dicts, lists, and strings before sending to LLM/logs."""
        if isinstance(obj, dict):
            masked_dict: dict[str, Any] = {}
            for k, v in obj.items():
                if k in {"otp", "otp_code", "captcha", "captcha_text", "confirmation_token"}:
                    masked_dict[k] = "[REDACTED]"
                elif k == "chassis_last5" and isinstance(v, str):
                    masked_dict[k] = self.mask_chassis(v)
                elif k in {"reg_no", "primary_reg_no"} and isinstance(v, str):
                    masked_dict[k] = self.mask_reg_no(v)
                elif k in {"app_no"} and isinstance(v, str):
                    masked_dict[k] = self.mask_app_no(v)
                elif k in {"dob"} and isinstance(v, str):
                    masked_dict[k] = self.mask_dob(v)
                elif k in {"phone", "phone_masked"} and isinstance(v, str):
                    masked_dict[k] = self.mask_phone(v)
                elif k in {"owner_name", "applicant_name", "citizen_name"} and isinstance(v, str):
                    masked_dict[k] = self.mask_name(v)
                else:
                    masked_dict[k] = self.mask_obj(v, key_hint=k)
            return masked_dict
        if isinstance(obj, list):
            return [self.mask_obj(item, key_hint=key_hint) for item in obj]
        if isinstance(obj, str):
            return self.mask_text(obj)
        return obj

    def unmask_obj(self, obj: Any) -> Any:
        """Recursively restore masked placeholders inside tool arguments."""
        if isinstance(obj, dict):
            return {k: self.unmask_obj(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.unmask_obj(item) for item in obj]
        if isinstance(obj, str):
            return self.unmask_text(obj)
        return obj

    def raw_secrets(self) -> list[str]:
        """Return all raw PII strings registered in this vault (for leak-check tests)."""
        return list(self._raw_to_masked.keys())
