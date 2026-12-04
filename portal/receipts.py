"""HTML and PDF receipt generation for the mock legacy portal."""

from __future__ import annotations

import html as html_lib
import os
from pathlib import Path
from typing import Iterable, Tuple

from fpdf import FPDF, XPos, YPos

BASE_DIR = Path(__file__).resolve().parent.parent


def get_receipts_dir() -> Path:
    """Resolve and ensure the directory where receipt PDFs are written."""
    raw = os.getenv("PORTAL_RECEIPTS_DIR", "portal/generated_receipts")
    path = Path(raw)
    if not path.is_absolute():
        path = BASE_DIR / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def generate_receipt_assets(
    txn_id: str,
    reg_no: str,
    owner_name: str,
    vehicle_class: str,
    kind: str,
    amount: float,
    created_at: str,
    items: Iterable[Tuple[str, str, float]],
) -> Tuple[str, Path]:
    """Generate printable HTML receipt markup and a downloadable PDF file."""
    item_list = list(items)
    receipts_dir = get_receipts_dir()
    pdf_path = receipts_dir / f"{txn_id}.pdf"

    # Build printable HTML snippet
    rows_html = "\n".join(
        f"<tr>"
        f"<td>{html_lib.escape(item_id)}</td>"
        f"<td>{html_lib.escape(desc)}</td>"
        f"<td style='text-align:right;'>Rs. {amt:,.2f}</td>"
        f"</tr>"
        for item_id, desc, amt in item_list
    )

    receipt_html = f"""
    <div class="legacy-receipt" id="printable-receipt">
      <div class="receipt-banner">DEMONSTRATION PROTOTYPE RECEIPT - NOT A GOVERNMENT DOCUMENT</div>
      <div class="receipt-head">
        <h3>RAJYA PARIVAHAN SEWA (DEMO)</h3>
        <p>Department of Road Transport, State Government (Demo) - e-Payment Receipt</p>
      </div>
      <table class="legacy-table">
        <tr><th>Transaction ID</th><td><strong>{html_lib.escape(txn_id)}</strong></td><th>Payment Date (UTC)</th><td>{html_lib.escape(created_at)}</td></tr>
        <tr><th>Registration No.</th><td>{html_lib.escape(reg_no)}</td><th>Owner Name</th><td>{html_lib.escape(owner_name)}</td></tr>
        <tr><th>Vehicle Class</th><td>{html_lib.escape(vehicle_class)}</td><th>Payment Type</th><td>{html_lib.escape(kind)}</td></tr>
        <tr><th>Status</th><td colspan="3"><span class="status-paid">SUCCESS / VERIFIED</span></td></tr>
      </table>
      <h4 style="margin-top:12px;">Fee / Item Breakdown</h4>
      <table class="legacy-table">
        <thead><tr><th>Reference ID</th><th>Particulars</th><th style="text-align:right;">Amount (INR)</th></tr></thead>
        <tbody>
          {rows_html}
          <tr><th colspan="2" style="text-align:right;">Total Amount Paid</th><th style="text-align:right;">Rs. {amount:,.2f}</th></tr>
        </tbody>
      </table>
      <p class="receipt-foot">This is a computer-generated demonstration receipt. No signature is required.</p>
    </div>
    """.strip()

    # Build PDF using fpdf2 (ASCII-safe text for core Helvetica font)
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_fill_color(255, 243, 205)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(0, 8, "DEMONSTRATION PROTOTYPE - NOT A GOVERNMENT DOCUMENT (ALL DATA IS FICTIONAL)", border=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="C", fill=True)
    pdf.ln(4)

    pdf.set_fill_color(26, 58, 107)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, "RAJYA PARIVAHAN SEWA (DEMO) - e-PAYMENT RECEIPT", new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="C", fill=True)
    pdf.set_text_color(0, 0, 0)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 7, "Department of Road Transport, State Government (Demo)", new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="C")
    pdf.ln(4)

    meta_rows = [
        ("Transaction ID", txn_id),
        ("Payment Timestamp (UTC)", created_at),
        ("Registration Number", reg_no),
        ("Registered Owner", owner_name),
        ("Vehicle Class", vehicle_class),
        ("Service Category", kind),
        ("Payment Status", "SUCCESS / VERIFIED"),
    ]
    for label, val in meta_rows:
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(60, 7, f" {label}", border=1)
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 7, f" {val}", border=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.ln(6)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 8, "Fee / Item Breakdown", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.set_fill_color(230, 236, 245)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(42, 8, " Reference ID", border=1, fill=True)
    pdf.cell(108, 8, " Particulars", border=1, fill=True)
    pdf.cell(40, 8, " Amount (INR) ", border=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="R", fill=True)

    pdf.set_font("Helvetica", "", 10)
    for item_id, desc, amt in item_list:
        safe_desc = desc.encode("latin-1", "replace").decode("latin-1")
        pdf.cell(42, 8, f" {item_id}", border=1)
        pdf.cell(108, 8, f" {safe_desc[:58]}", border=1)
        pdf.cell(40, 8, f"Rs. {amt:,.2f} ", border=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="R")

    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(150, 8, " Total Amount Paid ", border=1, align="R")
    pdf.cell(40, 8, f"Rs. {amount:,.2f} ", border=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="R")

    pdf.ln(8)
    pdf.set_font("Helvetica", "I", 9)
    pdf.cell(0, 6, "Note: Computer-generated demonstration receipt from Sarathi Agent hackathon prototype.", new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="C")

    pdf.output(str(pdf_path))
    return receipt_html, pdf_path
