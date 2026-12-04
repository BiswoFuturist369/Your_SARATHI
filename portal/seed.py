"""Idempotent seed script for portal.db (Rajya Parivahan Sewa Demo)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from dotenv import load_dotenv

load_dotenv(BASE_DIR / ".env")

from portal.db import get_connection, get_db_path, init_schema
from portal.receipts import generate_receipt_assets

CITIZENS = [
    ("CIT001", "Ramesh Chandra Das", "+91-98XXXX4310", "1962-05-14"),
    ("CIT002", "Sunita Mohanty", "+91-94XXXX7821", "1978-11-23"),
    ("CIT003", "Arvind Kumar Verma", "+91-99XXXX1104", "1985-03-09"),
    ("CIT004", "Meenakshi Iyer", "+91-97XXXX6532", "1991-08-17"),
    ("CIT005", "Harpreet Singh Gill", "+91-96XXXX2290", "1968-01-30"),
    ("CIT006", "Ananya Chatterjee", "+91-90XXXX5543", "1999-12-02"),
]

VEHICLES = [
    ("OD02AB1234", "54321", "CIT001", "LMV (Private Car)", "PETROL", "2019-04-12"),
    ("OD02CD5678", "98765", "CIT001", "Two Wheeler (Scooter)", "PETROL", "2021-07-19"),
    ("OD05XY9012", "11223", "CIT002", "LMV (SUV)", "DIESEL", "2020-02-05"),
    ("DL04CA4455", "33445", "CIT003", "LMV (Sedan)", "CNG", "2022-09-01"),
    ("DL04CA8899", "77889", "CIT003", "Two Wheeler (Motorcycle)", "ELECTRIC", "2023-06-15"),
    ("KA01MJ3344", "66778", "CIT004", "LMV (Hatchback)", "PETROL", "2018-11-28"),
    ("PB10EF7711", "44556", "CIT005", "HGV (Goods Carrier)", "DIESEL", "2017-03-10"),
    ("WB02GH2020", "20201", "CIT006", "Two Wheeler (Scooter)", "PETROL", "2024-01-18"),
]

TAX_DUES = [
    ("TAX-100", "OD02AB1234", "Quarterly Road Tax", "Q2 2026-27 (Jul-Sep)", 1240.0, "2026-09-30", "PAID"),
    ("TAX-101", "OD02AB1234", "Quarterly Road Tax", "Q3 2026-27 (Oct-Dec)", 1240.0, "2026-12-31", "UNPAID"),
    ("TAX-102", "OD02CD5678", "Annual Green Tax", "FY 2026-27", 650.0, "2026-12-20", "UNPAID"),
    ("TAX-103", "OD05XY9012", "Annual Road Tax", "FY 2026-27", 4800.0, "2026-12-15", "UNPAID"),
    ("TAX-104", "DL04CA4455", "Annual Road Tax", "FY 2026-27", 3200.0, "2026-09-01", "PAID"),
    ("TAX-105", "DL04CA8899", "EV Registration Fee", "2023-2028", 500.0, "2023-06-15", "PAID"),
    ("TAX-106", "KA01MJ3344", "Half-Yearly Road Tax", "H2 2026", 2150.0, "2026-12-25", "UNPAID"),
    ("TAX-107", "PB10EF7711", "Annual Heavy Goods Road Tax", "FY 2026-27", 14500.0, "2026-12-10", "UNPAID"),
    ("TAX-108", "WB02GH2020", "Annual Road Tax", "FY 2026-27", 890.0, "2026-12-28", "UNPAID"),
]

CHALLANS = [
    ("CHL-2026-001", "OD02AB1234", "Exceeding Speed Limit (72 km/h in 50 zone)", 1000.0, "2026-10-12", "PENDING"),
    ("CHL-2026-002", "OD02CD5678", "Riding without Rear-View Mirror", 500.0, "2026-11-03", "PENDING"),
    ("CHL-2026-003", "OD05XY9012", "PUC Certificate Expired", 1500.0, "2026-11-18", "PENDING"),
    ("CHL-2026-004", "DL04CA4455", "Improper Parking at No-Parking Zone", 500.0, "2026-09-20", "PAID"),
]

APPLICATIONS = [
    ("DLAPP20260001", "CIT001", "Driving Licence Renewal", "1962-05-14", "APPROVED - Ready for Print", "2026-11-28"),
    ("DLAPP20260002", "CIT002", "Learner's Licence (LMV)", "1978-11-23", "TEST_SCHEDULED (Slot: 2026-12-10 10:30 AM)", "2026-12-01"),
    ("DLAPP20260003", "CIT003", "Duplicate Driving Licence", "1985-03-09", "UNDER_SCRUTINY (RTO Verification Pending)", "2026-11-25"),
    ("DLAPP20260004", "CIT004", "International Driving Permit", "1991-08-17", "OBJECTION_RAISED (Address Proof Blurred)", "2026-11-30"),
    ("DLAPP20260005", "CIT006", "New Driving Licence (MCWG)", "1999-12-02", "DISPATCHED (Speed Post Tracking: IN88412091)", "2026-12-02"),
]

INITIAL_PAYMENTS = [
    ("TXN-SEED-0001", "OD02AB1234", "ROAD_TAX", 1240.0, "SUCCESS", "2026-09-18T10:15:00Z"),
    ("TXN-SEED-0002", "DL04CA4455", "CHALLAN", 500.0, "SUCCESS", "2026-09-21T14:40:00Z"),
]


def seed_portal(wipe: bool = False) -> Path:
    """Seed portal.db idempotently (or wipe and reseed when wipe=True)."""
    db_path = get_db_path()
    if wipe and db_path.exists():
        os.remove(db_path)

    conn = get_connection(db_path)
    init_schema(conn)

    conn.executemany(
        "INSERT OR IGNORE INTO citizens (id, name, phone_masked, dob) VALUES (?, ?, ?, ?)",
        CITIZENS,
    )
    conn.executemany(
        "INSERT OR IGNORE INTO vehicles (reg_no, chassis_last5, owner_id, class, fuel, reg_date) VALUES (?, ?, ?, ?, ?, ?)",
        VEHICLES,
    )
    conn.executemany(
        "INSERT OR IGNORE INTO tax_dues (id, reg_no, tax_type, period, amount, due_date, status) VALUES (?, ?, ?, ?, ?, ?, ?)",
        TAX_DUES,
    )
    conn.executemany(
        "INSERT OR IGNORE INTO challans (id, reg_no, offence, amount, date, status) VALUES (?, ?, ?, ?, ?, ?)",
        CHALLANS,
    )
    conn.executemany(
        "INSERT OR IGNORE INTO applications (app_no, citizen_id, type, dob, status, last_updated) VALUES (?, ?, ?, ?, ?, ?)",
        APPLICATIONS,
    )
    conn.executemany(
        "INSERT OR IGNORE INTO payments (txn_id, reg_no, kind, amount, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        INITIAL_PAYMENTS,
    )
    conn.execute(
        "INSERT OR IGNORE INTO portal_meta (key, value) VALUES ('visitor_count', '184291')"
    )

    # Ensure seeded payments also have receipt HTML + PDF files
    seed_items = {
        "TXN-SEED-0001": {
            "owner_name": "Ramesh Chandra Das",
            "vehicle_class": "LMV (Private Car)",
            "items": [("TAX-100", "Quarterly Road Tax (Q2 2026-27)", 1240.0)],
        },
        "TXN-SEED-0002": {
            "owner_name": "Arvind Kumar Verma",
            "vehicle_class": "LMV (Sedan)",
            "items": [("CHL-2026-004", "Improper Parking at No-Parking Zone", 500.0)],
        },
    }
    for txn_id, reg_no, kind, amount, status, created_at in INITIAL_PAYMENTS:
        existing = conn.execute(
            "SELECT pdf_path FROM receipts WHERE txn_id = ?", (txn_id,)
        ).fetchone()
        if not existing or not Path(existing["pdf_path"]).exists():
            meta = seed_items[txn_id]
            html, pdf_path = generate_receipt_assets(
                txn_id=txn_id,
                reg_no=reg_no,
                owner_name=meta["owner_name"],
                vehicle_class=meta["vehicle_class"],
                kind=kind,
                amount=amount,
                created_at=created_at,
                items=meta["items"],
            )
            conn.execute(
                "INSERT OR REPLACE INTO receipts (txn_id, html, pdf_path) VALUES (?, ?, ?)",
                (txn_id, html, str(pdf_path)),
            )

    conn.commit()
    conn.close()
    return db_path


if __name__ == "__main__":
    wipe_flag = "--wipe" in sys.argv
    path = seed_portal(wipe=wipe_flag)
    print(f"Seeded portal database at {path}")
