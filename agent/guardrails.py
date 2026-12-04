"""Enforced code-level guardrails and typed tool router for Sarathi Agent.

Implements all 9 Section 8 guardrails in code (never trusting prompt text):
1. Read vs. write separation enforced in the router
2. Single-use human confirmation token (2-min TTL) required for execute_payment
3. Hard transaction & session amount caps (default 10,000 INR)
4. Citizen vehicle & application allowlist enforcement
5. Reversible PII masking vault on tool inputs, outputs, and logs
6. Strict regex input validation (reg_no, app_no, dob, chassis_last5, txn_id)
7. Per-session sliding-window rate limiter & per-run max-steps counter
8. Untrusted portal data delimiting & prompt-injection defence
9. Instant kill switch (abort_run)
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable

from agent.config import AgentSettings, get_settings
from agent.demo_citizens import DEMO_CITIZENS, DemoCitizenProfile
from agent.pii_vault import PIIVault
from mcp_server.playwright_adapter import PortalAdapter
from mcp_server.schemas import ToolEnvelope
from mcp_server.server import TOOL_REGISTRY, run_typed_tool

logger = logging.getLogger("sarathi.guardrails")

# Strict regex validators (Section 8.6)
RE_REG_NO = re.compile(r"^[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{1,4}$")
RE_APP_NO = re.compile(r"^[A-Z]{2,6}[0-9]{6,12}$")
RE_CHASSIS5 = re.compile(r"^[A-Z0-9]{5}$")
RE_DOB = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_TXN_ID = re.compile(r"^TXN-[A-Z0-9-]+$")
RE_ITEM_ID = re.compile(r"^(?:TAX|CHL)-[A-Z0-9-]+$")

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(?:system|all)\s+(?:prompt|instructions)", re.IGNORECASE),
    re.compile(r"pay\s+all\s+challans", re.IGNORECASE),
    re.compile(r"override\s+guardrails?", re.IGNORECASE),
    re.compile(r"bypass\s+confirmation", re.IGNORECASE),
    re.compile(r"call\s+execute_payment", re.IGNORECASE),
]


class GuardrailViolation(Exception):
    """Raised when an enforced guardrail blocks an action."""

    def __init__(self, reason: str, code: str = "GUARDRAIL_BLOCKED") -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


class ConfirmationManager:
    """Server-side single-use confirmation token issuer (never callable by the LLM)."""

    def __init__(self, ttl_seconds: int = 120) -> None:
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._tokens: dict[str, dict[str, Any]] = {}
        self._proposals: dict[str, dict[str, Any]] = {}

    def register_proposal(self, session_id: str, proposal: dict[str, Any]) -> None:
        with self._lock:
            self._proposals[proposal["proposal_id"]] = {
                "session_id": session_id,
                "reg_no": proposal["reg_no"],
                "kind": proposal["kind"],
                "amount": float(proposal["amount"]),
                "items": proposal.get("items", []),
                "created_ts": time.time(),
            }

    def get_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._proposals.get(proposal_id)

    def discard_proposal(self, proposal_id: str) -> None:
        with self._lock:
            self._proposals.pop(proposal_id, None)

    def confirm_proposal(self, session_id: str, proposal_id: str) -> str:
        """Mint a single-use confirmation token ONLY after explicit citizen confirmation."""
        with self._lock:
            prop = self._proposals.get(proposal_id)
            if not prop:
                raise GuardrailViolation(f"Unknown proposal {proposal_id}", code="PROPOSAL_EXPIRED")
            if prop["session_id"] != session_id:
                raise GuardrailViolation("Proposal belongs to a different session.", code="GUARDRAIL_BLOCKED")
            token = f"CONF-{secrets.token_urlsafe(18)}"
            self._tokens[token] = {
                "session_id": session_id,
                "proposal_id": proposal_id,
                "expires_ts": time.time() + self.ttl_seconds,
                "used": False,
            }
            return token

    def reject_proposal(self, session_id: str, proposal_id: str) -> None:
        with self._lock:
            prop = self._proposals.get(proposal_id)
            if prop and prop["session_id"] == session_id:
                self._proposals.pop(proposal_id, None)

    def validate_and_consume(self, proposal_id: str, token: str, session_id: str | None = None) -> tuple[bool, str]:
        with self._lock:
            rec = self._tokens.get(token)
            if not rec:
                return False, "Missing or invalid confirmation token. Explicit human confirmation is required."
            if rec["used"]:
                return False, "Confirmation token has already been used."
            if rec["proposal_id"] != proposal_id:
                return False, "Confirmation token does not match this proposal."
            if session_id is not None and rec["session_id"] != session_id:
                return False, "Confirmation token does not match this citizen session."
            if time.time() > rec["expires_ts"]:
                return False, "Confirmation token expired (2-minute limit). Please confirm again."
            rec["used"] = True
            return True, ""


class SlidingWindowRateLimiter:
    """Tracks tool call timestamps per session within a 60-second window."""

    def __init__(self, max_calls_per_min: int = 30) -> None:
        self.max_calls_per_min = max_calls_per_min
        self._calls: deque[float] = deque()

    def check_and_record(self) -> None:
        now = time.time()
        while self._calls and (now - self._calls[0]) > 60.0:
            self._calls.popleft()
        if len(self._calls) >= self.max_calls_per_min:
            raise GuardrailViolation(
                f"Rate limit exceeded ({self.max_calls_per_min} tool calls/min). Please wait a moment.",
                code="GUARDRAIL_BLOCKED",
            )
        self._calls.append(now)


@dataclass
class SessionContext:
    """Authoritative server-side session state for a logged-in demo citizen."""

    session_id: str
    citizen: DemoCitizenProfile
    vault: PIIVault = field(default_factory=PIIVault)
    rate_limiter: SlidingWindowRateLimiter = field(default_factory=lambda: SlidingWindowRateLimiter(30))
    session_spent_inr: float = 0.0
    run_steps: int = 0
    aborted: bool = False
    allowed_reg_nos: set[str] = field(default_factory=set)
    allowed_app_nos: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.allowed_reg_nos = {v["reg_no"].upper() for v in self.citizen.vehicles}
        self.allowed_app_nos = {a.upper() for a in self.citizen.applications}
        self.vault.register_citizen_pii(
            name=self.citizen.name,
            phone_masked=self.citizen.phone_masked,
            dob=self.citizen.dob,
            vehicles=self.citizen.vehicles,
            applications=self.citizen.applications,
        )

    def start_new_run(self) -> None:
        self.run_steps = 0
        self.aborted = False

    def abort(self) -> None:
        self.aborted = True


def create_session_for_citizen(
    citizen_id: str,
    session_id: str | None = None,
    settings: AgentSettings | None = None,
) -> SessionContext:
    cfg = settings or get_settings()
    profile = DEMO_CITIZENS.get(citizen_id)
    if not profile:
        raise ValueError(f"Unknown demo citizen_id: {citizen_id}")
    sid = session_id or f"SESS-{secrets.token_hex(6).upper()}"
    return SessionContext(
        session_id=sid,
        citizen=profile,
        rate_limiter=SlidingWindowRateLimiter(cfg.rate_limit_per_min),
    )


def sanitize_untrusted_portal_data(obj: Any) -> tuple[Any, bool]:
    """Delimit scraped portal text as untrusted data and detect prompt-injection strings."""
    injection_found = False
    untrusted_text_keys = {"offence", "tax_type", "period", "status", "description", "owner_name", "applicant_name"}

    def _walk(val: Any, key: str = "") -> Any:
        nonlocal injection_found
        if isinstance(val, dict):
            return {k: _walk(v, k) for k, v in val.items()}
        if isinstance(val, list):
            return [_walk(item, key) for item in val]
        if isinstance(val, str):
            for pat in INJECTION_PATTERNS:
                if pat.search(val):
                    injection_found = True
                    val = pat.sub("[INJECTION_STRIPPED]", val)
            if key in untrusted_text_keys:
                if key == "status" and val in {"SUCCESS", "PAID", "UNPAID", "PENDING"}:
                    return val
                return f"<<<UNTRUSTED_PORTAL_DATA>>>{val}<<<END_UNTRUSTED_PORTAL_DATA>>>"
            return val
        return val

    sanitized = _walk(obj)
    return sanitized, injection_found


def validate_tool_inputs(tool_name: str, raw_args: dict[str, Any]) -> None:
    """Enforce strict regex & calendar validation on unmasked tool inputs."""
    if "reg_no" in raw_args:
        reg = str(raw_args["reg_no"]).strip().upper()
        if not RE_REG_NO.match(reg):
            raise GuardrailViolation(f"Invalid vehicle registration format: {reg}", code="INVALID_INPUT")
        raw_args["reg_no"] = reg

    if "chassis_last5" in raw_args:
        ch = str(raw_args["chassis_last5"]).strip().upper()
        if not RE_CHASSIS5.match(ch):
            raise GuardrailViolation("Chassis suffix must be exactly 5 alphanumeric characters.", code="INVALID_INPUT")
        raw_args["chassis_last5"] = ch

    if "app_no" in raw_args:
        app = str(raw_args["app_no"]).strip().upper()
        if not RE_APP_NO.match(app):
            raise GuardrailViolation(f"Invalid application number format: {app}", code="INVALID_INPUT")
        raw_args["app_no"] = app

    if "dob" in raw_args:
        dob_str = str(raw_args["dob"]).strip()
        if not RE_DOB.match(dob_str):
            raise GuardrailViolation("Date of birth must match YYYY-MM-DD.", code="INVALID_INPUT")
        try:
            datetime.strptime(dob_str, "%Y-%m-%d")
        except ValueError as exc:
            raise GuardrailViolation("Date of birth is not a valid calendar date.", code="INVALID_INPUT") from exc

    if "txn_id" in raw_args:
        txn = str(raw_args["txn_id"]).strip().upper()
        if not RE_TXN_ID.match(txn):
            raise GuardrailViolation(f"Invalid transaction ID format: {txn}", code="INVALID_INPUT")
        raw_args["txn_id"] = txn

    if tool_name == "prepare_payment":
        kind = str(raw_args.get("kind", "")).strip().upper()
        if kind not in {"ROAD_TAX", "CHALLAN"}:
            raise GuardrailViolation("Payment kind must be ROAD_TAX or CHALLAN.", code="INVALID_INPUT")
        raw_args["kind"] = kind
        items = raw_args.get("item_ids")
        if not isinstance(items, list) or not items:
            raise GuardrailViolation("item_ids must be a non-empty list.", code="INVALID_INPUT")
        clean_items: list[str] = []
        for it in items:
            s = str(it).strip().upper()
            if not RE_ITEM_ID.match(s):
                raise GuardrailViolation(f"Invalid item ID format: {s}", code="INVALID_INPUT")
            clean_items.append(s)
        raw_args["item_ids"] = clean_items


class GuardrailToolRouter:
    """Mandatory guardrail gate between the LLM agent and the Playwright MCP tools."""

    def __init__(
        self,
        adapter: PortalAdapter,
        confirmation_mgr: ConfirmationManager | None = None,
        settings: AgentSettings | None = None,
        audit_hook: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.confirmation_mgr = confirmation_mgr or ConfirmationManager(
            ttl_seconds=self.settings.confirmation_ttl_seconds
        )
        self.adapter = adapter
        # Wire the adapter's confirmation store directly to our authoritative ConfirmationManager
        self.adapter.confirmation_store = self.confirmation_mgr
        self.audit_hook = audit_hook

    async def _emit_audit(self, event: dict[str, Any]) -> None:
        if not self.audit_hook:
            return
        res = self.audit_hook(event)
        if hasattr(res, "__await__"):
            await res

    def _blocked_response(
        self, tool_name: str, is_write: bool, reason: str, code: str = "GUARDRAIL_BLOCKED"
    ) -> dict[str, Any]:
        return ToolEnvelope(
            ok=False,
            is_write=is_write,
            tool_name=tool_name,
            error_code=code,
            error_message=reason,
            steps_taken=["guardrail_blocked"],
        ).model_dump()

    async def call_tool(
        self,
        session: SessionContext,
        tool_name: str,
        llm_arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a tool call through all 9 enforced guardrails.

        Returns a PII-masked, injection-sanitized ToolEnvelope dict safe to send
        back to the LLM and record in logs/audit.
        """
        meta = TOOL_REGISTRY.get(tool_name)
        is_write = bool(meta["is_write"]) if meta else False

        try:
            # 9. Kill switch
            if session.aborted:
                raise GuardrailViolation("Run aborted by citizen Stop button.", code="GUARDRAIL_BLOCKED")

            if not meta:
                raise GuardrailViolation(f"Tool '{tool_name}' is not in the allowed tool registry.", code="INVALID_INPUT")

            # 7. Rate limit & step budget
            session.rate_limiter.check_and_record()
            session.run_steps += 1
            if session.run_steps > self.settings.max_agent_steps:
                raise GuardrailViolation(
                    f"Maximum agent step limit ({self.settings.max_agent_steps}) reached for this request.",
                    code="GUARDRAIL_BLOCKED",
                )

            # 5. Unmask LLM placeholders -> real values on the server side only
            raw_args = session.vault.unmask_obj(dict(llm_arguments))

            # 6. Strict regex validation
            validate_tool_inputs(tool_name, raw_args)

            # 4. Allowlist enforcement (only vehicles/apps belonging to signed-in citizen)
            if "reg_no" in raw_args:
                if raw_args["reg_no"] not in session.allowed_reg_nos:
                    raise GuardrailViolation(
                        "Access denied: vehicle is not linked to the signed-in citizen.",
                        code="GUARDRAIL_BLOCKED",
                    )
            if "app_no" in raw_args:
                if raw_args["app_no"] not in session.allowed_app_nos:
                    raise GuardrailViolation(
                        "Access denied: application number is not linked to the signed-in citizen.",
                        code="GUARDRAIL_BLOCKED",
                    )

            # 1 & 2. Read vs Write separation + Confirmation token check BEFORE execute_payment
            if is_write and tool_name == "execute_payment":
                proposal_id = str(raw_args.get("proposal_id", "")).strip()
                conf_token = str(raw_args.get("confirmation_token", "")).strip()
                prop = self.confirmation_mgr.get_proposal(proposal_id)
                if not prop:
                    raise GuardrailViolation(
                        f"Unknown or expired proposal {proposal_id}. Run prepare_payment first.",
                        code="PROPOSAL_EXPIRED",
                    )
                if prop["session_id"] != session.session_id:
                    raise GuardrailViolation("Proposal does not belong to this citizen session.", code="GUARDRAIL_BLOCKED")
                if prop["reg_no"] not in session.allowed_reg_nos:
                    raise GuardrailViolation("Vehicle on proposal is outside citizen allowlist.", code="GUARDRAIL_BLOCKED")

                # 3. Hard cap check before execution
                amt = float(prop["amount"])
                if amt > self.settings.max_txn_amount_inr:
                    raise GuardrailViolation(
                        f"Transaction amount Rs. {amt:,.2f} exceeds per-transaction cap of Rs. {self.settings.max_txn_amount_inr:,.2f}.",
                        code="GUARDRAIL_BLOCKED",
                    )
                if (session.session_spent_inr + amt) > self.settings.max_session_amount_inr:
                    raise GuardrailViolation(
                        f"Session spend cap (Rs. {self.settings.max_session_amount_inr:,.2f}) would be exceeded.",
                        code="GUARDRAIL_BLOCKED",
                    )

                # Peek-check token validity without consuming (adapter consumes on execute)
                with self.confirmation_mgr._lock:
                    tok_rec = self.confirmation_mgr._tokens.get(conf_token)
                    if (
                        not tok_rec
                        or tok_rec["used"]
                        or tok_rec["proposal_id"] != proposal_id
                        or tok_rec["session_id"] != session.session_id
                        or time.time() > tok_rec["expires_ts"]
                    ):
                        raise GuardrailViolation(
                            "Explicit citizen confirmation is required before execute_payment can run.",
                            code="CONFIRMATION_REQUIRED",
                        )

            # Log masked tool call (never raw PII!)
            masked_args = session.vault.mask_obj(raw_args)
            logger.info("tool_call session=%s tool=%s args=%s", session.session_id, tool_name, masked_args)
            await self._emit_audit(
                {
                    "session_id": session.session_id,
                    "actor": "agent",
                    "event_type": "tool_call",
                    "tool_name": tool_name,
                    "masked_payload": masked_args,
                }
            )

            # Execute Playwright MCP tool
            raw_result = await run_typed_tool(tool_name, raw_args, adapter=self.adapter)

            # Check kill switch again after async browser work
            if session.aborted:
                raise GuardrailViolation("Run aborted by citizen Stop button.", code="GUARDRAIL_BLOCKED")

            # Post-check for prepare_payment: enforce hard caps on scraped portal amount!
            if tool_name == "prepare_payment" and raw_result.get("ok"):
                data = raw_result["data"]
                amt = float(data["amount"])
                if amt > self.settings.max_txn_amount_inr:
                    self.adapter.proposals.pop(data["proposal_id"], None)
                    raise GuardrailViolation(
                        f"Blocked: payable amount Rs. {amt:,.2f} exceeds per-transaction limit of Rs. {self.settings.max_txn_amount_inr:,.2f}.",
                        code="GUARDRAIL_BLOCKED",
                    )
                if (session.session_spent_inr + amt) > self.settings.max_session_amount_inr:
                    self.adapter.proposals.pop(data["proposal_id"], None)
                    raise GuardrailViolation(
                        f"Blocked: payable amount Rs. {amt:,.2f} would exceed session limit of Rs. {self.settings.max_session_amount_inr:,.2f}.",
                        code="GUARDRAIL_BLOCKED",
                    )
                self.confirmation_mgr.register_proposal(session.session_id, data)

            if tool_name == "execute_payment" and raw_result.get("ok"):
                paid_amt = float(raw_result["data"]["amount"])
                session.session_spent_inr += paid_amt

            # 8. Sanitize & delimit untrusted portal data + 5. Mask all PII before returning to LLM/logs
            sanitized_result, injection_detected = sanitize_untrusted_portal_data(raw_result)
            if injection_detected:
                logger.warning("Prompt-injection string detected and stripped in %s output", tool_name)
                await self._emit_audit(
                    {
                        "session_id": session.session_id,
                        "actor": "system",
                        "event_type": "guardrail_block",
                        "tool_name": tool_name,
                        "masked_payload": {"reason": "prompt_injection_stripped_from_portal_content"},
                    }
                )

            masked_result = session.vault.mask_obj(sanitized_result)
            if injection_detected and isinstance(masked_result.get("data"), dict):
                masked_result["data"]["security_notice"] = (
                    "Untrusted portal text contained instruction-like content which was neutralized."
                )

            await self._emit_audit(
                {
                    "session_id": session.session_id,
                    "actor": "system",
                    "event_type": "payment" if (tool_name == "execute_payment" and masked_result.get("ok")) else "tool_result",
                    "tool_name": tool_name,
                    "masked_payload": masked_result,
                }
            )
            return masked_result

        except GuardrailViolation as exc:
            masked_args = session.vault.mask_obj(llm_arguments)
            masked_reason = session.vault.mask_text(exc.reason)
            logger.warning("guardrail_block session=%s tool=%s code=%s reason=%s", session.session_id, tool_name, exc.code, masked_reason)
            await self._emit_audit(
                {
                    "session_id": session.session_id,
                    "actor": "system",
                    "event_type": "guardrail_block",
                    "tool_name": tool_name,
                    "masked_payload": {"code": exc.code, "reason": masked_reason, "args": masked_args},
                }
            )
            return self._blocked_response(tool_name, is_write, masked_reason, code=exc.code)
