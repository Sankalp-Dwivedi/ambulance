"""
AI Decision-making price agent using LangChain + GPT-5 (parsing) + deterministic Python (calculation)

Usage:
  - Ensure ambulance_pricing_sg.json is in same folder.
  - Set OPENAI_API_KEY env var.
  - Run: python decision_agent_langchain.py
"""

import os
import json
import re
from datetime import datetime
from typing import Dict, Any, List
from dotenv import load_dotenv

# LangChain imports (modern API)
from langchain_core.prompts import PromptTemplate
from langchain_core.output_parsers import StrOutputParser
from langchain_openai import ChatOpenAI
load_dotenv()

# ---- Load pricing file ----
# Keep this module for backwards compatibility. It can still be used directly
# but the server now uses `pricing.price_quote`. We keep the SG file support
# here to avoid breaking any scripts that import `ai_price`.
PRICING_FILE = "ambulance_pricing_sg.json"
with open(PRICING_FILE, "r") as f:
    PRICING = json.load(f)

# ---- Helper: determine time slot (same rule as before) ----
def get_time_slot_and_day(date_str: str, time_str: str) -> str:
    """Return pricing time slot label for the given date and time.

    Accepts multiple common date formats to be robust against client inputs:
    - YYYY-MM-DD (native HTML date input)
    - DD/MM/YYYY
    - DD-MM-YYYY
    - YYYY/MM/DD
    """
    candidates = [
        ("%Y-%m-%d", "%H:%M"),
        ("%d/%m/%Y", "%H:%M"),
        ("%d-%m-%Y", "%H:%M"),
        ("%Y/%m/%d", "%H:%M"),
    ]
    last_error = None
    for df, tf in candidates:
        try:
            dt = datetime.strptime(f"{date_str} {time_str}", f"{df} {tf}")
            break
        except Exception as e:  # pragma: no cover - robustness
            last_error = e
            dt = None
    if dt is None:
        raise ValueError(f"Unrecognized date/time format: {date_str} {time_str}") from last_error
    # Monday=0 ... Sunday=6
    is_weekday = dt.weekday() < 5
    hm = dt.strftime("%H:%M")
    if is_weekday:
        if "08:30" <= hm <= "16:59":
            return "weekday_0830_1659"
        else:
            return "weekday_1700_0829"
    else:
        return "weekend_ph_0830_1659"

# ---- Prompt template for the LLM to parse booking JSON ----
PARSER_PROMPT = """You are an expert assistant that *only* extracts pricing actions from a booking request.
Given the booking JSON (below) and the pricing keys available, output a *single* valid JSON object (no extra text) with the following structure:

{{
  "base_fare_key": "<one of: one_way_discharge_transfer | two_way_tcu | one_way_ae>",
  "time_slot": "<one of: weekday_0830_1659 | weekday_1700_0829 | weekend_ph_0830_1659>",
  "add_ons": [
     {{
        "key": "<pricing key name, e.g. oxygen_per_litre, resuscitation, psychiatric_case_ae, waiting_time_per_30min, heavy_lifting_80_100kg, heavy_lifting_100_120kg, heavy_lifting_121kg_or_two_way, lift_landing_or_suction, special_care_terminal_discharge, escort_service_min_2hrs>",
        "quantity": <integer, optional - for per-litre or count-based>,
        "apply": <true|false>,
        "meta": "<free text: e.g. 'office_hours'|'non_office_hours' when needed>"
     }}
  ],
  "call_for_quote": [ "<list any keys that need manual quote>" ],
  "notes": [ "<any explanatory notes>" ]
}}

Rules:
- Do NOT compute totals. Only identify which add_ons should apply and quantities.
- Infer add-ons based on booking fields (e.g., patient_body_weight_kg -> heavy lifting thresholds).
- For psychiatric transfers, set meta to 'office_hours' or 'non_office_hours' where appropriate.
- For waiting time, return number of 30-minute blocks as 'quantity' (round up).
- If a pricing key in PRICING is 'call_for_quote', include it in call_for_quote.
- Return strictly JSON (no commentary).

Bookings JSON:
{booking_json}

Available pricing keys (from your pricing file):
{pricing_keys}

Return the JSON now.
"""

# ---- Helper to extract JSON object from model output robustly ----
def extract_json_from_text(text: str) -> Dict[str, Any]:
    # Find first { ... } block
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ValueError("No JSON object found in LLM output.")
    raw = m.group(0)
    return json.loads(raw)

# ---- Deterministic calculator: consumes parser output + PRICING ----
def calculate_from_actions(actions: Dict[str, Any], pricing: Dict[str, Any]) -> Dict[str, Any]:
    breakdown = {}
    total = 0
    notes = actions.get("notes", [])
    call_for_quote = list(actions.get("call_for_quote", []))

    # Base fare
    base_key = actions["base_fare_key"]
    time_slot = actions["time_slot"]
    base_fare = pricing["base_fare"].get(base_key)
    if base_fare is None:
        raise ValueError(f"Unknown base fare key: {base_key}")
    # base_fare may be dict keyed by time slot
    if isinstance(base_fare, dict):
        bf = base_fare.get(time_slot)
    else:
        bf = base_fare
    if isinstance(bf, str) and bf == "call_for_quote":
        call_for_quote.append("base_fare")
        breakdown["base_fare"] = "call_for_quote"
    else:
        breakdown["base_fare"] = bf
        total += bf

    # Add-ons
    add_ons = actions.get("add_ons", [])
    for item in add_ons:
        key = item.get("key")
        apply_flag = bool(item.get("apply", False))
        qty = item.get("quantity", None)
        meta = item.get("meta", None)

        if not apply_flag:
            continue

        pricing_info = pricing["add_on_charges"].get(key)
        # Not in pricing: treat as call_for_quote
        if pricing_info is None:
            call_for_quote.append(key)
            continue

        # Handle numeric fixed prices
        if isinstance(pricing_info, (int, float)):
            if qty is not None:
                amt = pricing_info * qty
                breakdown[key] = {"unit_price": pricing_info, "quantity": qty, "amount": amt}
                total += amt
            else:
                breakdown[key] = pricing_info
                total += pricing_info

        # Dict entries with office_hours, non_office_hours, min/max, call_for_quote flag
        elif isinstance(pricing_info, dict):
            # Psychiatric_case special structure
            if key == "psychiatric_case_ae":
                # meta should be 'office_hours' or 'non_office_hours'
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
                # for ranges we take the min by default and flag call_for_quote for possible manual pricing
                amt = pricing_info["min"]
                breakdown[key] = {"applied_amount": amt, "note": "min applied; consider call_for_quote for final pricing"}
                total += amt
                if pricing_info.get("call_for_quote"):
                    call_for_quote.append(key)
            elif pricing_info.get("call_for_quote"):
                call_for_quote.append(key)
            else:
                # unknown dict shape: flag for manual review
                call_for_quote.append(key)
        elif isinstance(pricing_info, str) and pricing_info == "call_for_quote":
            call_for_quote.append(key)
        else:
            call_for_quote.append(key)

    return {"breakdown": breakdown, "total": total, "call_for_quote": call_for_quote, "notes": notes}

# ---- Top-level function that runs the LLM parser, then calculates ----
def ai_price(booking_json: Dict[str, Any], model_name: str = "gpt-4o-mini") -> Dict[str, Any]:
    """
    Compute price for a booking.

    Robustness changes:
    - By default we derive actions deterministically from the booking to avoid
      LLM hallucinations (e.g., heavy lifting at 65 kg). Set USE_LLM=true to
      allow the LLM to parse, but results are still reconciled against the
      deterministic rules before calculation.
    """

    def _reconcile_with_deterministic(parsed_actions: Dict[str, Any]) -> Dict[str, Any]:
        """Enforce hard business rules from the raw booking data.

        We rebuild all known add-ons from the booking and override base fare
        and time slot deterministically. Any LLM-suggested add-ons that are not
        derivable from booking fields are ignored (to prevent mispricing).
        """
        auto = derive_actions_deterministically(booking_json)

        # Base fare and time slot come from deterministic rules
        reconciled: Dict[str, Any] = {
            "base_fare_key": auto["base_fare_key"],
            "time_slot": auto["time_slot"],
            # Always trust deterministic add-ons built from booking
            "add_ons": auto.get("add_ons", []),
            # Union any call-for-quote signals
            "call_for_quote": sorted(set((parsed_actions or {}).get("call_for_quote", []) + auto.get("call_for_quote", []))),
            "notes": (parsed_actions or {}).get("notes", []) + auto.get("notes", []),
        }
        return reconciled

    use_llm_env = os.getenv("USE_LLM", "0").strip().lower() in {"1", "true", "yes"}

    if not use_llm_env:
        # Pure deterministic mode
        actions = derive_actions_deterministically(booking_json)
        result = calculate_from_actions(actions, PRICING)
        result["actions"] = actions
        return result

    # Optional LLM-assisted parsing path (still validated deterministically)
    pricing_keys_list = json.dumps(PRICING["add_on_charges"], indent=2)
    prompt_filled = PARSER_PROMPT.format(
        booking_json=json.dumps(booking_json, indent=2),
        pricing_keys=pricing_keys_list,
    )

    llm = ChatOpenAI(model=model_name, temperature=0)
    prompt = PromptTemplate(input_variables=["text"], template="{text}")
    chain = prompt | llm | StrOutputParser()

    try:
        llm_output = chain.invoke({"text": prompt_filled})
        parsed_actions = extract_json_from_text(llm_output)
    except Exception as e:
        # Any failure or malformed output -> deterministic fallback
        actions = derive_actions_deterministically(booking_json)
        result = calculate_from_actions(actions, PRICING)
        result["actions"] = actions
        notes = result.get("notes", [])
        notes.append(f"LLM disabled/failed ({type(e).__name__}): deterministic pricing applied")
        result["notes"] = notes
        return result

    # Validate and reconcile against deterministic rules to prevent mistakes
    actions = _reconcile_with_deterministic(parsed_actions)

    result = calculate_from_actions(actions, PRICING)
    result["actions"] = actions
    return result


def derive_actions_deterministically(booking_json: Dict[str, Any]) -> Dict[str, Any]:
    """
    Best-effort rules-based extraction of pricing actions from a booking.
    This is used as a fallback when the LLM call fails.
    """
    add_ons: List[Dict[str, Any]] = []
    notes: List[str] = []

    # Determine base fare key
    valid_base_fares = {"one_way_discharge_transfer", "two_way_tcu", "one_way_ae"}
    service_type = booking_json.get("service_type")
    trip_type = booking_json.get("trip_type")
    if service_type in valid_base_fares:
        base_fare_key = service_type
    elif (trip_type or "").lower() == "two_way":
        base_fare_key = "two_way_tcu"
    else:
        base_fare_key = "one_way_discharge_transfer"

    # Time slot
    date_str = booking_json.get("date_of_booking")
    time_str = booking_json.get("time_of_booking")
    time_slot = get_time_slot_and_day(date_str, time_str)

    # Additional requirements
    req = booking_json.get("additional_requirements", {}) or {}

    # Oxygen
    oxygen_liters = req.get("oxygen_liters")
    if isinstance(oxygen_liters, (int, float)) and oxygen_liters > 0:
        add_ons.append({
            "key": "oxygen_per_litre",
            "quantity": int(oxygen_liters),
            "apply": True
        })

    # Resuscitation
    if req.get("resuscitation_needed") is True:
        add_ons.append({"key": "resuscitation", "apply": True})

    # Psychiatric case (A&E)
    if req.get("psychiatric_case") is True:
        meta = "office_hours" if time_slot == "weekday_0830_1659" else "non_office_hours"
        add_ons.append({"key": "psychiatric_case_ae", "apply": True, "meta": meta})

    # Waiting time
    waiting_minutes = req.get("waiting_time_minutes")
    if isinstance(waiting_minutes, (int, float)) and waiting_minutes > 0:
        blocks = int((waiting_minutes + 29) // 30)
        if blocks > 0:
            add_ons.append({
                "key": "waiting_time_per_30min",
                "quantity": blocks,
                "apply": True
            })

    # Heavy lifting based on weight
    weight_kg = booking_json.get("patient_body_weight_kg")
    try:
        weight_val = float(weight_kg) if weight_kg is not None else None
    except Exception:
        weight_val = None
    if weight_val is not None:
        if 80 <= weight_val < 100:
            add_ons.append({"key": "heavy_lifting_80_100kg", "apply": True})
        elif 100 <= weight_val < 120:
            add_ons.append({"key": "heavy_lifting_100_120kg", "apply": True})
        elif weight_val >= 121:
            add_ons.append({"key": "heavy_lifting_121kg_or_two_way", "apply": True})

    # No lift landing or suction
    if req.get("lift_landing") is True or req.get("suction_required") is True:
        add_ons.append({"key": "lift_landing_or_suction", "apply": True})

    # Special care or terminal discharge
    if req.get("special_care") is True or req.get("terminal_discharge") is True:
        add_ons.append({"key": "special_care_terminal_discharge", "apply": True})

    # Escort service (min 2 hrs)
    if req.get("escort_service") is True:
        add_ons.append({"key": "escort_service_min_2hrs", "apply": True})

    # Unknown extras -> call for quote
    call_for_quote: List[str] = []
    for unknown_flag in [
        ("staircase_carry", req.get("staircase_carry")),
        ("bariatric_support", req.get("bariatric_support")),
    ]:
        key_name, enabled = unknown_flag
        if enabled is True:
            call_for_quote.append(key_name)

    notes.append("Actions derived deterministically (no LLM)")
    return {
        "base_fare_key": base_fare_key,
        "time_slot": time_slot,
        "add_ons": add_ons,
        "call_for_quote": call_for_quote,
        "notes": notes,
    }

# ---- Example booking and run ----
if __name__ == "__main__":
    # Example input - ensure keys align with your data model
    booking_example = {
        "patient_name": "John Tan",
        "date_of_booking": "2025-08-09",
        "time_of_booking": "15:30",
        "pickup_location_postal": "560123",
        "dropoff_location_postal": "639798",
        "patient_body_weight_kg": 95,
        "service_type": "one_way_ae",
        "trip_type": "one_way",
        "additional_requirements": {
            "oxygen_liters": 2,
            "resuscitation_needed": True,
            "psychiatric_case": False,
            "emergency_a_e": True,
            "waiting_time_minutes": 35,
            "lift_landing": False,
            "suction_required": False,
            "special_care": False,
            "terminal_discharge": False,
            "escort_service": True,
            "staircase_carry": False,
            "bariatric_support": False
        }
    }

    # NOTE: The LLM prompt expects the booking JSON in the freeform structure above.
    # The LLM will infer which add_ons apply and output actions JSON; then the Python calc will compute totals.

    print("Calling AI parser + calculator... (this will call the LLM)")
    try:
        out = ai_price(booking_example, model_name=os.getenv("LLM_MODEL", "gpt-4o-mini"))
        print(json.dumps(out, indent=2))
    except Exception as e:
        print("Error:", str(e))
