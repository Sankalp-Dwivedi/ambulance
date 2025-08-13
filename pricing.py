"""
Deterministic ambulance pricing calculator (no LLM).

- Uses `ambulance_pricing.json` for base fares and add-on rules
- Validates and normalizes the booking request with Pydantic
- Derives applicable add-ons from booking fields using pure functions
- Computes a detailed, reproducible breakdown

Public entrypoint: `price_quote(booking_input)`
"""

from __future__ import annotations

import json
from datetime import datetime
from hashlib import sha256
from typing import Any, Dict, List

from pydantic import BaseModel, field_validator


# ---- Load pricing file ----
PRICING_FILE = "ambulance_pricing.json"
with open(PRICING_FILE, "r") as f:
    PRICING: Dict[str, Any] = json.load(f)


# ---- Data models (validation + normalization) ----
class AdditionalRequirements(BaseModel):
    oxygen_liters: int | None = 0
    waiting_time_minutes: int | None = 0
    resuscitation_needed: bool = False
    psychiatric_case: bool = False
    lift_landing: bool = False
    suction_required: bool = False
    special_care: bool = False
    terminal_discharge: bool = False
    escort_service: bool = False
    staircase_carry: bool = False
    bariatric_support: bool = False
    hospital_to_airport_or_seaport: bool = False
    case_cancellation_upon_arrival: bool = False
    case_cancellation_before_arrival: bool = False

    @field_validator("oxygen_liters", "waiting_time_minutes")
    @classmethod
    def _non_negative(cls, v: int | None) -> int:
        return max(int(v or 0), 0)


class Booking(BaseModel):
    date_of_booking: str
    time_of_booking: str
    pickup_location_postal: str | None = None
    dropoff_location_postal: str | None = None
    patient_body_weight_kg: float | int | None = None
    service_type: str | None = None
    trip_type: str | None = None
    additional_requirements: AdditionalRequirements = AdditionalRequirements()

    @field_validator("date_of_booking")
    @classmethod
    def _normalize_date(cls, v: str) -> str:
        v = (v or "").strip()
        for df in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(v, df).strftime("%Y-%m-%d")
            except Exception:
                pass
        raise ValueError("Unsupported date format; expected YYYY-MM-DD or DD/MM/YYYY")

    @field_validator("time_of_booking")
    @classmethod
    def _normalize_time(cls, v: str) -> str:
        v = (v or "").strip().replace(" ", "")
        return datetime.strptime(v, "%H:%M").strftime("%H:%M")


# ---- Helpers ----
def get_time_slot_and_day(date_str: str, time_str: str) -> str:
    """Return pricing time slot for a given date and time.

    - weekday 08:30–16:59 → weekday_0830_1659
    - weekday other hours → weekday_1700_0829
    - weekends/public holidays → weekend_ph_0830_1659 (single bucket per pricing file)
    """
    # Accept the same date formats validated by the Booking model
    candidates = [
        ("%Y-%m-%d", "%H:%M"),
        ("%d/%m/%Y", "%H:%M"),
        ("%d-%m-%Y", "%H:%M"),
        ("%Y/%m/%d", "%H:%M"),
    ]
    last_error: Exception | None = None
    dt: datetime | None = None
    for df, tf in candidates:
        try:
            dt = datetime.strptime(f"{date_str} {time_str}", f"{df} {tf}")
            break
        except Exception as e:  # robustness
            last_error = e
            dt = None
    if dt is None:
        raise ValueError(f"Unrecognized date/time format: {date_str} {time_str}") from last_error

    is_weekday = dt.weekday() < 5
    hhmm = dt.strftime("%H:%M")
    if is_weekday:
        if "08:30" <= hhmm <= "16:59":
            return "weekday_0830_1659"
        else:
            return "weekday_1700_0829"
    else:
        return "weekend_ph_0830_1659"


# ---- Rules: compute actions deterministically from booking ----
def derive_actions(booking: Booking) -> Dict[str, Any]:
    add_ons: List[Dict[str, Any]] = []
    notes: List[str] = []

    # Base fare key
    valid_base_fares = {"one_way_discharge_transfer", "two_way_tcu", "one_way_ae"}
    base_fare_key = (
        booking.service_type
        if booking.service_type in valid_base_fares
        else ("two_way_tcu" if (booking.trip_type or "").lower() == "two_way" else "one_way_discharge_transfer")
    )

    # Time slot
    time_slot = get_time_slot_and_day(booking.date_of_booking, booking.time_of_booking)

    req = booking.additional_requirements

    # Oxygen
    if (req.oxygen_liters or 0) > 0:
        add_ons.append({"key": "oxygen_per_litre", "quantity": int(req.oxygen_liters), "apply": True})

    # Resuscitation
    if req.resuscitation_needed:
        add_ons.append({"key": "resuscitation", "apply": True})

    # Psychiatric case (A&E)
    if req.psychiatric_case:
        meta = "office_hours" if time_slot == "weekday_0830_1659" else "non_office_hours"
        add_ons.append({"key": "psychiatric_case_ae", "apply": True, "meta": meta})

    # Waiting time blocks (ceil per 30 minutes)
    waiting = int(req.waiting_time_minutes or 0)
    if waiting > 0:
        blocks = (waiting + 29) // 30
        if blocks > 0:
            add_ons.append({"key": "waiting_time_per_30min", "quantity": int(blocks), "apply": True})

    # Heavy lifting
    weight_val = float(booking.patient_body_weight_kg) if booking.patient_body_weight_kg is not None else None
    if weight_val is not None:
        if 80 <= weight_val < 100:
            add_ons.append({"key": "heavy_lifting_80_100kg", "apply": True})
        elif 100 <= weight_val < 120:
            add_ons.append({"key": "heavy_lifting_100_120kg", "apply": True})
        elif weight_val >= 121:
            add_ons.append({"key": "heavy_lifting_121kg_or_two_way", "apply": True})

    # Two-way trips may require special handling per pricing sheet wording
    if (booking.trip_type or "").lower() == "two_way":
        add_ons.append({"key": "heavy_lifting_121kg_or_two_way", "apply": True})

    # No lift landing OR suction
    if req.lift_landing or req.suction_required:
        add_ons.append({"key": "lift_landing_or_suction", "apply": True})

    # Special care or terminal discharge
    if req.special_care or req.terminal_discharge:
        add_ons.append({"key": "special_care_terminal_discharge", "apply": True})

    # Escort service (min 2 hrs)
    if req.escort_service:
        add_ons.append({"key": "escort_service_min_2hrs", "apply": True})

    # Unknown extras -> call for quote
    call_for_quote: List[str] = []
    for key_name, enabled in (
        ("staircase_carry", req.staircase_carry),
        ("bariatric_support", req.bariatric_support),
        ("hospital_to_airport_or_seaport", req.hospital_to_airport_or_seaport),
    ):
        if enabled:
            call_for_quote.append(key_name)

    # Case cancellation options (mutually exclusive of normal trip pricing)
    # If either cancellation flag is set, we signal via add_ons and let the
    # calculator bypass base fare and other extras.
    if req.case_cancellation_upon_arrival and req.case_cancellation_before_arrival:
        # Prefer 'upon arrival' if both toggled accidentally.
        add_ons.append({"key": "case_cancellation_upon_arrival", "apply": True})
    elif req.case_cancellation_upon_arrival:
        add_ons.append({"key": "case_cancellation_upon_arrival", "apply": True})
    elif req.case_cancellation_before_arrival:
        add_ons.append({"key": "case_cancellation_before_arrival", "apply": True})

    notes.append("Deterministic pricing applied (no LLM)")
    return {
        "base_fare_key": base_fare_key,
        "time_slot": time_slot,
        "add_ons": add_ons,
        "call_for_quote": call_for_quote,
        "notes": notes,
    }


# ---- Calculator ----
def calculate_from_actions(actions: Dict[str, Any], pricing: Dict[str, Any]) -> Dict[str, Any]:
    breakdown: Dict[str, Any] = {}
    total = 0
    notes: List[str] = list(actions.get("notes", []))
    call_for_quote: List[str] = list(actions.get("call_for_quote", []))

    # Detect cancellation mode first; in this case we will not charge base fare
    # and will only apply cancellation charge.
    cancellation_keys = {"case_cancellation_upon_arrival", "case_cancellation_before_arrival"}
    cancellation_selected = any(
        (item.get("key") in cancellation_keys) and bool(item.get("apply", False))
        for item in actions.get("add_ons", [])
    )

    # Base fare
    base_key = actions["base_fare_key"]
    time_slot = actions["time_slot"]
    base_fare = pricing["base_fare"].get(base_key)
    if base_fare is None:
        raise ValueError(f"Unknown base fare key: {base_key}")
    if isinstance(base_fare, dict):
        bf = base_fare.get(time_slot)
    else:
        bf = base_fare
    if cancellation_selected:
        breakdown["base_fare"] = 0
    elif isinstance(bf, str) and bf == "call_for_quote":
        call_for_quote.append("base_fare")
        breakdown["base_fare"] = "call_for_quote"
    else:
        breakdown["base_fare"] = bf
        total += bf

    # Add-ons
    for item in actions.get("add_ons", []):
        key = item.get("key")
        apply_flag = bool(item.get("apply", False))
        qty = item.get("quantity")
        meta = item.get("meta")
        if not apply_flag:
            continue

        # In cancellation mode, only keep cancellation charges
        if cancellation_selected and key not in cancellation_keys:
            continue

        pricing_info = pricing["add_on_charges"].get(key)
        if pricing_info is None:
            call_for_quote.append(key)
            continue

        if isinstance(pricing_info, (int, float)):
            if qty is not None:
                amt = pricing_info * int(qty)
                breakdown[key] = {"unit_price": pricing_info, "quantity": int(qty), "amount": amt}
                total += amt
            else:
                breakdown[key] = pricing_info
                total += pricing_info
        elif isinstance(pricing_info, dict):
            if key == "psychiatric_case_ae":
                if meta == "office_hours":
                    amt = pricing_info.get("office_hours")
                    breakdown[key] = amt
                    total += amt
                elif meta == "non_office_hours":
                    amt = pricing_info.get("non_office_hours")
                    breakdown[key] = amt
                    total += amt
                else:
                    call_for_quote.append(key)
            elif "min" in pricing_info and "max" in pricing_info:
                amt = pricing_info["min"]
                breakdown[key] = {"applied_amount": amt, "note": "min applied; consider call_for_quote for final pricing"}
                total += amt
                if pricing_info.get("call_for_quote"):
                    call_for_quote.append(key)
            elif pricing_info.get("call_for_quote"):
                call_for_quote.append(key)
            else:
                call_for_quote.append(key)
        elif isinstance(pricing_info, str) and pricing_info == "call_for_quote":
            call_for_quote.append(key)
        else:
            call_for_quote.append(key)

    if cancellation_selected:
        notes.append("Cancellation selected; base fare and other add-ons suppressed")

    return {"breakdown": breakdown, "total": total, "call_for_quote": call_for_quote, "notes": notes}


# ---- Public API ----
def price_quote(booking_input: Dict[str, Any] | Booking) -> Dict[str, Any]:
    """Return a deterministic quote for the given booking input.

    booking_input can be a plain dict (e.g. parsed JSON) or a `Booking` model.
    """
    booking = booking_input if isinstance(booking_input, Booking) else Booking.model_validate(booking_input)
    actions = derive_actions(booking)
    result = calculate_from_actions(actions, PRICING)
    result["actions"] = actions
    result["pricing_source"] = PRICING_FILE
    # Lightweight reproducibility hash (input + pricing file name)
    result["input_hash"] = sha256(json.dumps(booking.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()[:16]
    return result


if __name__ == "__main__":
    demo = {
        "date_of_booking": "2025-08-12",
        "time_of_booking": "22:00",
        "patient_body_weight_kg": 65,
        "service_type": "one_way_discharge_transfer",
        "trip_type": "one_way",
        "additional_requirements": {"oxygen_liters": 3, "suction_required": True, "terminal_discharge": True},
    }
    print(json.dumps(price_quote(demo), indent=2))
