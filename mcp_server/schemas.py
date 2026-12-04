"""Typed Pydantic schemas for all Sarathi MCP tools."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class LookupVehicleInput(BaseModel):
    reg_no: str = Field(
        ...,
        description="Indian vehicle registration number (uppercase, e.g. OD02AB1234).",
        min_length=4,
        max_length=16,
    )
    chassis_last5: str = Field(
        ...,
        description="Exact last 5 characters of the vehicle chassis number (e.g. 54321).",
        min_length=5,
        max_length=5,
    )


class GetTaxDuesInput(BaseModel):
    reg_no: str = Field(
        ...,
        description="Vehicle registration number to check unpaid/paid road tax dues (e.g. OD02AB1234).",
        min_length=4,
        max_length=16,
    )


class GetPendingChallansInput(BaseModel):
    reg_no: str = Field(
        ...,
        description="Vehicle registration number to list traffic e-Challans (e.g. OD02AB1234).",
        min_length=4,
        max_length=16,
    )


class GetApplicationStatusInput(BaseModel):
    app_no: str = Field(
        ...,
        description="Driving Licence or Learner's Licence application number (e.g. DLAPP20260001).",
        min_length=5,
        max_length=32,
    )
    dob: str = Field(
        ...,
        description="Applicant date of birth in YYYY-MM-DD format (e.g. 1962-05-14).",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )


class DownloadReceiptInput(BaseModel):
    txn_id: str = Field(
        ...,
        description="Completed portal transaction ID (e.g. TXN-SEED-0001).",
        min_length=4,
        max_length=64,
    )


class PreparePaymentInput(BaseModel):
    reg_no: str = Field(
        ...,
        description="Vehicle registration number to prepare payment for (e.g. OD02AB1234).",
        min_length=4,
        max_length=16,
    )
    kind: Literal["ROAD_TAX", "CHALLAN"] = Field(
        ...,
        description="Payment category: either ROAD_TAX or CHALLAN.",
    )
    item_ids: list[str] = Field(
        ...,
        description="List of specific tax due IDs (e.g. ['TAX-101']) or challan IDs (e.g. ['CHL-2026-001']) to pay.",
        min_length=1,
    )


class ExecutePaymentInput(BaseModel):
    proposal_id: str = Field(
        ...,
        description="Proposal ID returned by a prior prepare_payment call.",
        min_length=4,
        max_length=64,
    )
    confirmation_token: str = Field(
        ...,
        description="Single-use human confirmation token minted only after the citizen explicitly confirmed.",
        min_length=6,
        max_length=128,
    )


class ToolEnvelope(BaseModel):
    ok: bool
    is_write: bool
    tool_name: str
    data: dict[str, Any] | list[Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    screenshot_path: str | None = None
    steps_taken: list[str] = Field(default_factory=list)
