"""Demo citizen profiles for the Citizen App switcher and allowlist enforcement."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DemoCitizenProfile:
    citizen_id: str
    display_label: str
    name: str
    phone_masked: str
    dob: str
    vehicles: tuple[dict[str, str], ...]
    applications: tuple[str, ...]


DEMO_CITIZENS: dict[str, DemoCitizenProfile] = {
    "CIT001": DemoCitizenProfile(
        citizen_id="CIT001",
        display_label="Ramesh Chandra Das (OD02AB****, OD02CD****)",
        name="Ramesh Chandra Das",
        phone_masked="+91-98XXXX4310",
        dob="1962-05-14",
        vehicles=(
            {"reg_no": "OD02AB1234", "chassis_last5": "54321", "class": "LMV (Private Car)"},
            {"reg_no": "OD02CD5678", "chassis_last5": "98765", "class": "Two Wheeler (Scooter)"},
        ),
        applications=("DLAPP20260001",),
    ),
    "CIT002": DemoCitizenProfile(
        citizen_id="CIT002",
        display_label="Sunita Mohanty (OD05XY****)",
        name="Sunita Mohanty",
        phone_masked="+91-94XXXX7821",
        dob="1978-11-23",
        vehicles=(
            {"reg_no": "OD05XY9012", "chassis_last5": "11223", "class": "LMV (SUV)"},
        ),
        applications=("DLAPP20260002",),
    ),
    "CIT005": DemoCitizenProfile(
        citizen_id="CIT005",
        display_label="Harpreet Singh Gill (PB10EF**** — Over-Cap Test)",
        name="Harpreet Singh Gill",
        phone_masked="+91-96XXXX2290",
        dob="1968-01-30",
        vehicles=(
            {"reg_no": "PB10EF7711", "chassis_last5": "44556", "class": "HGV (Goods Carrier)"},
        ),
        applications=(),
    ),
}
