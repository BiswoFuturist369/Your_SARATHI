"""FastMCP server exposing typed Sarathi portal tools driven by Playwright."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from dotenv import load_dotenv

load_dotenv(BASE_DIR / ".env")

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ValidationError

from mcp_server.errors import PortalAdapterError
from mcp_server.playwright_adapter import PortalAdapter
from mcp_server.schemas import (
    DownloadReceiptInput,
    ExecutePaymentInput,
    GetApplicationStatusInput,
    GetPendingChallansInput,
    GetTaxDuesInput,
    LookupVehicleInput,
    PreparePaymentInput,
    ToolEnvelope,
)

TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "lookup_vehicle": {"is_write": False, "schema": LookupVehicleInput},
    "get_tax_dues": {"is_write": False, "schema": GetTaxDuesInput},
    "get_pending_challans": {"is_write": False, "schema": GetPendingChallansInput},
    "get_application_status": {"is_write": False, "schema": GetApplicationStatusInput},
    "download_receipt": {"is_write": False, "schema": DownloadReceiptInput},
    "prepare_payment": {"is_write": True, "schema": PreparePaymentInput},
    "execute_payment": {"is_write": True, "schema": ExecutePaymentInput},
}

mcp = MCPServer("sarathi-portal-mcp")
_shared_adapter: PortalAdapter | None = None


def get_adapter() -> PortalAdapter:
    """Lazily create a shared Playwright PortalAdapter for the MCP server process."""
    global _shared_adapter
    if _shared_adapter is None:
        _shared_adapter = PortalAdapter()
    return _shared_adapter


def _wrap_error(tool_name: str, is_write: bool, exc: PortalAdapterError) -> dict[str, Any]:
    return ToolEnvelope(
        ok=False,
        is_write=is_write,
        tool_name=tool_name,
        data=exc.details or None,
        error_code=exc.error_code,
        error_message=exc.message,
        screenshot_path=exc.screenshot_path,
        steps_taken=[],
    ).model_dump()


async def run_typed_tool(
    tool_name: str,
    arguments: dict[str, Any],
    adapter: PortalAdapter | None = None,
) -> dict[str, Any]:
    """Validate inputs with Pydantic, invoke the Playwright adapter, and return a ToolEnvelope dict."""
    meta = TOOL_REGISTRY.get(tool_name)
    if not meta:
        return ToolEnvelope(
            ok=False,
            is_write=False,
            tool_name=tool_name,
            error_code="INVALID_INPUT",
            error_message=f"Unknown tool: {tool_name}",
        ).model_dump()

    is_write = bool(meta["is_write"])
    schema_cls: type[BaseModel] = meta["schema"]

    try:
        validated = schema_cls(**arguments)
    except ValidationError as exc:
        return ToolEnvelope(
            ok=False,
            is_write=is_write,
            tool_name=tool_name,
            error_code="INVALID_INPUT",
            error_message=f"Input validation failed: {exc.errors()}",
        ).model_dump()

    active_adapter = adapter or get_adapter()
    try:
        if tool_name == "lookup_vehicle":
            data, steps = await active_adapter.lookup_vehicle(validated.reg_no, validated.chassis_last5)  # type: ignore[attr-defined]
        elif tool_name == "get_tax_dues":
            data, steps = await active_adapter.get_tax_dues(validated.reg_no)  # type: ignore[attr-defined]
        elif tool_name == "get_pending_challans":
            data, steps = await active_adapter.get_pending_challans(validated.reg_no)  # type: ignore[attr-defined]
        elif tool_name == "get_application_status":
            data, steps = await active_adapter.get_application_status(validated.app_no, validated.dob)  # type: ignore[attr-defined]
        elif tool_name == "download_receipt":
            data, steps = await active_adapter.download_receipt(validated.txn_id)  # type: ignore[attr-defined]
        elif tool_name == "prepare_payment":
            data, steps = await active_adapter.prepare_payment(
                validated.reg_no, validated.kind, validated.item_ids  # type: ignore[attr-defined]
            )
        elif tool_name == "execute_payment":
            data, steps = await active_adapter.execute_payment(
                validated.proposal_id, validated.confirmation_token  # type: ignore[attr-defined]
            )
        else:
            raise PortalAdapterError("INVALID_INPUT", f"Unsupported tool: {tool_name}")

        return ToolEnvelope(
            ok=True,
            is_write=is_write,
            tool_name=tool_name,
            data=data,
            steps_taken=steps,
        ).model_dump()
    except PortalAdapterError as exc:
        return _wrap_error(tool_name, is_write, exc)
    except Exception as exc:
        return ToolEnvelope(
            ok=False,
            is_write=is_write,
            tool_name=tool_name,
            error_code="INTERNAL_ERROR",
            error_message=str(exc),
        ).model_dump()


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
async def lookup_vehicle(reg_no: str, chassis_last5: str) -> dict[str, Any]:
    """Authenticate on the Rajya Parivahan Sewa portal using vehicle registration number and last 5 chassis digits, complete OTP login, and return the citizen's owned vehicles and vehicle details. Read-only (is_write=False)."""
    return await run_typed_tool("lookup_vehicle", {"reg_no": reg_no, "chassis_last5": chassis_last5})


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
async def get_tax_dues(reg_no: str) -> dict[str, Any]:
    """Navigate the legacy road tax workflow on the portal to fetch all unpaid and paid road/green tax dues for the specified vehicle registration number. Requires prior login via lookup_vehicle. Read-only (is_write=False)."""
    return await run_typed_tool("get_tax_dues", {"reg_no": reg_no})


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
async def get_pending_challans(reg_no: str) -> dict[str, Any]:
    """Navigate the portal's traffic e-Challan listing for the specified vehicle registration number and return pending and paid challans. Requires prior login via lookup_vehicle. Read-only (is_write=False)."""
    return await run_typed_tool("get_pending_challans", {"reg_no": reg_no})


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
async def get_application_status(app_no: str, dob: str) -> dict[str, Any]:
    """Look up Driving Licence or Learner's Licence application status on the portal using application number and date of birth (YYYY-MM-DD). Read-only (is_write=False)."""
    return await run_typed_tool("get_application_status", {"app_no": app_no, "dob": dob})


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
async def download_receipt(txn_id: str) -> dict[str, Any]:
    """Download the official PDF payment receipt from the portal for a completed transaction ID and return the saved local PDF file path. Read-only (is_write=False)."""
    return await run_typed_tool("download_receipt", {"txn_id": txn_id})


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def prepare_payment(reg_no: str, kind: str, item_ids: list[str]) -> dict[str, Any]:
    """Dry-run payment preparation (is_write=True, two-phase step 1): navigates the portal up to the declaration review page WITHOUT paying, and returns proposal_id, exact total amount in INR, itemized breakdown, and expiry timestamp. Always show this summary to the citizen and wait for explicit confirmation before calling execute_payment."""
    return await run_typed_tool("prepare_payment", {"reg_no": reg_no, "kind": kind, "item_ids": item_ids})


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))
async def execute_payment(proposal_id: str, confirmation_token: str) -> dict[str, Any]:
    """Execute a prepared payment (is_write=True, two-phase step 2): accepts the declaration, solves payment CAPTCHA, submits the Bank Gateway, and downloads the PDF receipt. Requires a valid single-use confirmation_token issued only after explicit citizen confirmation."""
    return await run_typed_tool(
        "execute_payment",
        {"proposal_id": proposal_id, "confirmation_token": confirmation_token},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Sarathi Portal MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http"],
        default=os.getenv("MCP_TRANSPORT", "stdio"),
    )
    args = parser.parse_args()
    mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
