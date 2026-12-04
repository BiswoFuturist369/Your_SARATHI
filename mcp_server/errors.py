"""Structured error definitions for Playwright portal adapters and MCP tools."""

from __future__ import annotations

from typing import Literal

ErrorCode = Literal[
    "SESSION_EXPIRED",
    "GATEWAY_TIMEOUT",
    "DUPLICATE_TXN",
    "INVALID_INPUT",
    "AUTH_REQUIRED",
    "NOT_FOUND",
    "CAPTCHA_HUMAN_REQUIRED",
    "PORTAL_UNREACHABLE",
    "CONFIRMATION_REQUIRED",
    "PROPOSAL_EXPIRED",
    "GUARDRAIL_BLOCKED",
    "INTERNAL_ERROR",
]


class PortalAdapterError(Exception):
    """Structured error raised when the legacy portal returns an error or unexpected state."""

    def __init__(
        self,
        error_code: ErrorCode,
        message: str,
        screenshot_path: str | None = None,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.screenshot_path = screenshot_path
        self.details = details or {}

    def to_dict(self) -> dict:
        return {
            "ok": False,
            "error_code": self.error_code,
            "error_message": self.message,
            "screenshot_path": self.screenshot_path,
            "details": self.details,
        }
