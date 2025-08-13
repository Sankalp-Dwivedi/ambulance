from __future__ import annotations

import os
from typing import Any, Dict, List

from dotenv import load_dotenv

# Ensure env is loaded (DB settings, etc.)
load_dotenv()

from db import init_db_and_seed, create_booking
from pricing import price_quote


def make_booking(
    *,
    date: str,
    time: str,
    service_type: str = "one_way_discharge_transfer",
    trip_type: str = "one_way",
    pickup: str = "560123",
    dropoff: str = "639798",
    weight: float | int | None = None,
    oxygen_liters: int | None = 0,
    waiting_time_minutes: int | None = 0,
    resuscitation_needed: bool = False,
    psychiatric_case: bool = False,
    lift_landing_or_suction: bool = False,
    special_care_terminal_discharge: bool = False,
    escort_service: bool = False,
    staircase_carry: bool = False,
    bariatric_support: bool = False,
    case_cancellation_before_arrival: bool = False,
    case_cancellation_upon_arrival: bool = False,
) -> Dict[str, Any]:
    return {
        "date_of_booking": date,
        "time_of_booking": time,
        "pickup_location_postal": pickup,
        "dropoff_location_postal": dropoff,
        "patient_body_weight_kg": weight,
        "service_type": service_type,
        "trip_type": trip_type,
        "additional_requirements": {
            "oxygen_liters": oxygen_liters or 0,
            "waiting_time_minutes": waiting_time_minutes or 0,
            "resuscitation_needed": bool(resuscitation_needed),
            "psychiatric_case": bool(psychiatric_case),
            "lift_landing": bool(lift_landing_or_suction),
            "suction_required": bool(lift_landing_or_suction),
            "special_care": bool(special_care_terminal_discharge),
            "terminal_discharge": bool(special_care_terminal_discharge),
            "escort_service": bool(escort_service),
            "staircase_carry": bool(staircase_carry),
            "bariatric_support": bool(bariatric_support),
            "case_cancellation_upon_arrival": bool(case_cancellation_upon_arrival),
            "case_cancellation_before_arrival": bool(case_cancellation_before_arrival),
        },
    }


def seed_dataset() -> List[Dict[str, Any]]:
    """Bookings covering 2025-08-12 to 2025-08-17 with varied scenarios."""
    D = lambda d: d  # dates are YYYY-MM-DD

    data: List[Dict[str, Any]] = []

    # 2025-08-12 (weekday, office hours)
    data.append(make_booking(date=D("2025-08-12"), time="09:00", service_type="one_way_discharge_transfer", trip_type="one_way", weight=95, oxygen_liters=2, waiting_time_minutes=20))
    data.append(make_booking(date=D("2025-08-12"), time="15:00", service_type="one_way_discharge_transfer", trip_type="one_way", lift_landing_or_suction=True))
    # Heavy lifting 100-120kg tier
    data.append(make_booking(date=D("2025-08-12"), time="13:00", weight=110, service_type="one_way_discharge_transfer", trip_type="one_way"))

    # 2025-08-13 (weekday, non-office hours psychiatric A&E)
    data.append(make_booking(date=D("2025-08-13"), time="21:30", service_type="one_way_ae", trip_type="one_way", psychiatric_case=True))

    # 2025-08-14 (weekday, two-way with escort and heavy weight)
    data.append(make_booking(date=D("2025-08-14"), time="10:00", service_type="two_way_tcu", trip_type="two_way", escort_service=True, weight=130, waiting_time_minutes=60))

    # 2025-08-15 (weekday, special care + suction)
    data.append(make_booking(date=D("2025-08-15"), time="11:00", special_care_terminal_discharge=True, lift_landing_or_suction=True, weight=70))

    # 2025-08-16 (weekend): cancellations scenarios
    data.append(make_booking(date=D("2025-08-16"), time="12:00", case_cancellation_before_arrival=True))
    data.append(make_booking(date=D("2025-08-16"), time="14:00", case_cancellation_upon_arrival=True))

    # 2025-08-17 (weekend): overlapping jobs and mixed requirements
    data.append(make_booking(date=D("2025-08-17"), time="09:00", oxygen_liters=5))
    data.append(make_booking(date=D("2025-08-17"), time="09:10", service_type="one_way_discharge_transfer", trip_type="one_way"))
    data.append(make_booking(date=D("2025-08-17"), time="09:15", service_type="one_way_ae", psychiatric_case=True))
    data.append(make_booking(date=D("2025-08-17"), time="09:20", waiting_time_minutes=45, resuscitation_needed=True))
    data.append(make_booking(date=D("2025-08-17"), time="10:00", staircase_carry=True, bariatric_support=True, weight=85))
    data.append(make_booking(date=D("2025-08-17"), time="16:30", escort_service=True))

    return data


def run() -> None:
    init_db_and_seed()
    records = seed_dataset()
    created_ids: List[int] = []
    for idx, req in enumerate(records, start=1):
        quote = price_quote(req)
        booking_id = create_booking(req, quote)
        created_ids.append(int(booking_id))
        print(f"[{idx:02d}] booking_id={booking_id} date={req['date_of_booking']} time={req['time_of_booking']} total={quote.get('total')}")

    print(f"Inserted {len(created_ids)} bookings. IDs: {created_ids}")


if __name__ == "__main__":
    run()


