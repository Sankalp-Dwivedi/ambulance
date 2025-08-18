from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from db import fetch_ambulances, list_bookings_for_date


def _normalize_date(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    v = (str(value) or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(v, fmt).strftime("%Y-%m-%d")
        except Exception:
            continue
    return None


def _parse_time(value: Optional[str]) -> Optional[datetime.time]:
    if not value:
        return None
    v = (str(value) or "").strip()
    try:
        return datetime.strptime(v, "%H:%M").time()
    except Exception:
        return None


def _estimate_duration_minutes(booking_req: Dict[str, Any]) -> int:
    # Allow a manual override when the operator resizes an event on the calendar
    try:
        manual = int((booking_req or {}).get("manual_duration_minutes") or 0)
        if manual > 0:
            return manual
    except Exception:
        pass

    req = (booking_req.get("additional_requirements") or {}) if isinstance(booking_req, dict) else {}
    # Base duration
    duration = 60
    trip_type = (booking_req.get("trip_type") or "").lower()
    service_type = (booking_req.get("service_type") or "").lower()
    if trip_type == "two_way" or service_type == "two_way_tcu":
        duration = 120

    # Waiting time
    waiting = req.get("waiting_time_minutes")
    try:
        waiting_int = int(waiting or 0)
    except Exception:
        waiting_int = 0
    duration += max(0, waiting_int)

    # Escort service: minimum 2 hours
    if bool(req.get("escort_service")):
        duration = max(duration, 120)

    # Cancellation cases: minimal block
    if bool(req.get("case_cancellation_before_arrival")) or bool(req.get("case_cancellation_upon_arrival")):
        duration = max(duration, 30)

    return int(duration)


def _required_ambulance_type(booking_req: Dict[str, Any]) -> Optional[str]:
    req = (booking_req.get("additional_requirements") or {}) if isinstance(booking_req, dict) else {}
    if bool(req.get("psychiatric_case")):
        return "psychiatric_support"
    if bool(req.get("resuscitation_needed")) or ((req.get("oxygen_liters") or 0) > 0):
        return "oxygen_support"
    # default no strict requirement
    return None


def _start_of_day(date_str: str) -> datetime:
    return datetime.strptime(f"{date_str} 00:00", "%Y-%m-%d %H:%M")


def _booking_service_tags(booking_req: Dict[str, Any]) -> List[str]:
    """Return human-friendly tags describing services requested for a booking.

    The goal is readability on the schedule UI, so we keep labels concise.
    """
    tags: List[str] = []
    req = booking_req or {}
    add = (req.get("additional_requirements") or {}) if isinstance(req, dict) else {}

    # Base service and trip type as compact tags
    service_type = (req.get("service_type") or "").replace("_", " ")
    trip_type = (req.get("trip_type") or "").replace("_", " ")
    if service_type:
        tags.append(service_type)
    if trip_type:
        tags.append(trip_type)

    # Oxygen
    oxygen = add.get("oxygen_liters") or 0
    try:
        oxygen_val = int(oxygen)
    except Exception:
        oxygen_val = 0
    if oxygen_val > 0:
        tags.append(f"O2 {oxygen_val}L")

    # Waiting time
    waiting = add.get("waiting_time_minutes") or 0
    try:
        waiting_val = int(waiting)
    except Exception:
        waiting_val = 0
    if waiting_val > 0:
        tags.append(f"Waiting {waiting_val}m")

    # Booleans
    if bool(add.get("resuscitation_needed")):
        tags.append("Resuscitation")
    if bool(add.get("psychiatric_case")):
        tags.append("Psychiatric case")

    # Either lift landing or suction (support both legacy/new keys)
    if bool(add.get("lift_landing")) or bool(add.get("suction_required")) or bool(add.get("lift_landing_or_suction")):
        tags.append("Lift/Landing or Suction")

    if bool(add.get("special_care")):
        tags.append("Special care")
    if bool(add.get("terminal_discharge")):
        tags.append("Terminal discharge")
    if bool(add.get("escort_service")):
        tags.append("Escort service")
    if bool(add.get("staircase_carry")):
        tags.append("Staircase carry")
    if bool(add.get("bariatric_support")):
        tags.append("Bariatric support")
    if bool(add.get("hospital_to_airport_or_seaport")):
        tags.append("Hospital→Airport/Seaport")
    if bool(add.get("case_cancellation_before_arrival")):
        tags.append("Cancel before arrival")
    if bool(add.get("case_cancellation_upon_arrival")):
        tags.append("Cancel upon arrival")

    # Heavy lifting derived from weight
    weight = req.get("patient_body_weight_kg")
    try:
        w = float(weight) if weight is not None else None
    except Exception:
        w = None
    if w is not None:
        if 80 <= w < 100:
            tags.append("Heavy lifting 80–100kg")
        elif 100 <= w < 120:
            tags.append("Heavy lifting 100–120kg")
        elif w >= 121:
            tags.append("Heavy lifting ≥121kg")

    return tags


def _heavy_lifting_required(booking_req: Dict[str, Any]) -> bool:
    """Return True if the booking likely requires heavy lifting.

    Heuristic based on patient weight and explicit flags that imply heavy handling.
    """
    req = booking_req or {}
    add = (req.get("additional_requirements") or {}) if isinstance(req, dict) else {}
    weight = req.get("patient_body_weight_kg")
    try:
        w = float(weight) if weight is not None else None
    except Exception:
        w = None
    if w is not None and w >= 80:
        return True
    if bool(add.get("bariatric_support")) or bool(add.get("staircase_carry")):
        return True
    return False


_REGION_ANCHORS = {
    "Central Singapore": 179097,
    "North Singapore": 760106,
    "East Singapore": 529510,
    "West Singapore": 640123,
}


def _region_from_postal(postal: Optional[str]) -> Optional[str]:
    try:
        if not postal:
            return None
        p = int(str(postal)[:6])
        best_name = None
        best_dist = None
        for name, anchor in _REGION_ANCHORS.items():
            d = abs(p - int(anchor))
            if best_dist is None or d < best_dist:
                best_dist = d
                best_name = name
        return best_name
    except Exception:
        return None


def recommend_schedule(date_str: str) -> Dict[str, Any]:
    """Compute a simple daily schedule assigning bookings to ambulances.

    Strategy: sort bookings by requested time, then greedily assign each booking to the
    earliest-available ambulance that satisfies required type (if any). If none is
    available at the requested time, assign the ambulance that becomes available the
    soonest and mark the assignment as delayed.
    """
    target_date = _normalize_date(date_str)
    if not target_date:
        return {"date": date_str, "assignments": [], "unassigned": [], "notes": ["Invalid date"]}

    ambulances = fetch_ambulances()
    if not ambulances:
        return {"date": target_date, "assignments": [], "unassigned": ["no_ambulances"], "notes": ["No ambulances in fleet"]}

    bookings = list_bookings_for_date(target_date)
    # Prepare availability map
    day_start = _start_of_day(target_date)
    availability: Dict[str, datetime] = {a["id"]: day_start for a in ambulances}
    ambulance_by_id: Dict[str, Dict[str, Any]] = {a["id"]: a for a in ambulances}

    # Precompute ambulance groups by type for faster filtering (kept for potential future use)
    ambulances_by_type: Dict[str, List[Dict[str, Any]]] = {}
    for a in ambulances:
        ambulances_by_type.setdefault(a["type"], []).append(a)

    # Prepare sorted booking items with parsed time
    def _parse_booking_time(b: Dict[str, Any]) -> datetime:
        req = b.get("request_json") or {}
        t = _parse_time(req.get("time_of_booking")) or datetime.strptime("23:59", "%H:%M").time()
        return datetime.combine(day_start.date(), t)

    bookings_sorted = sorted(bookings, key=_parse_booking_time)

    assignments: List[Dict[str, Any]] = []
    unassigned: List[Dict[str, Any]] = []

    for b in bookings_sorted:
        req = b.get("request_json") or {}
        start_dt = _parse_booking_time(b)
        duration_min = _estimate_duration_minutes(req)
        required_type = _required_ambulance_type(req)
        heavy = _heavy_lifting_required(req)

        # Candidate ambulances
        preferred_id = (
            (req.get("selected_ambulance_id") or req.get("preferred_ambulance_id") or req.get("assigned_ambulance_id"))
            if isinstance(req, dict) else None
        )
        if required_type:
            # Respect hard type requirement (e.g., oxygen_support)
            candidates = [a for a in ambulances if a.get("type") == required_type]
        else:
            if heavy:
                # Heavy lifting: hard rule — exclude 'small'
                candidates = [a for a in ambulances if a.get("type") != "small"]
            else:
                # Prefer small when not heavy; fall back to all if none
                smalls = [a for a in ambulances if a.get("type") == "small"]
                candidates = smalls if smalls else list(ambulances)

        # Secondary hard rule: if heavy, still exclude 'small' even after type filter
        if heavy:
            candidates = [a for a in candidates if a.get("type") != "small"]

        # If user selected a specific ambulance (alternative), try to honor it first
        best_id: Optional[str] = None
        best_start: Optional[datetime] = None
        best_avail: Optional[datetime] = None
        best_distance: Optional[int] = None

        def _postal_distance(hub_postal: Optional[str], pickup_postal: Optional[str]) -> int:
            """Cheap numeric distance proxy between two postal codes.

            We do not call external services; we compute absolute difference
            between 6-digit codes when both are present, else return a large
            number to deprioritize unknowns.
            """
            try:
                if not hub_postal or not pickup_postal:
                    return 10_000_000
                return abs(int(str(hub_postal)[:6]) - int(str(pickup_postal)[:6]))
            except Exception:
                return 10_000_000
        # Fast-path: respect preferred ambulance if present in fleet
        if preferred_id and preferred_id in ambulance_by_id:
            avail = availability.get(preferred_id, day_start)
            proposed_start = max(avail, start_dt)
            best_id = preferred_id
            best_start = proposed_start
            best_avail = avail
            # Distance used only for tie-breaking / UI reference
            def _postal_distance(hub_postal: Optional[str], pickup_postal: Optional[str]) -> int:
                try:
                    if not hub_postal or not (req.get("pickup_location_postal")):
                        return 10_000_000
                    return abs(int(str(hub_postal)[:6]) - int(str(req.get("pickup_location_postal"))[:6]))
                except Exception:
                    return 10_000_000
            best_distance = _postal_distance(ambulance_by_id.get(preferred_id, {}).get("base_postal"), req.get("pickup_location_postal"))

        # Pick best candidate using availability and distance heuristic among eligible candidates
        for a in candidates:
            aid = a["id"]
            avail = availability.get(aid, day_start)
            proposed_start = max(avail, start_dt)
            # Compute distance to pickup
            dist = _postal_distance(a.get("base_postal"), req.get("pickup_location_postal"))

            # Primary key: earliest proposed start; tie-breakers: earlier availability, then shorter distance
            if (
                best_start is None
                or proposed_start < best_start
                or (
                    proposed_start == best_start
                    and (avail < (best_avail or avail) or (
                        avail == (best_avail or avail) and (best_distance is None or dist < best_distance)
                    ))
                )
            ):
                best_id = aid
                best_start = proposed_start
                best_avail = avail
                best_distance = dist

        if best_id is None:
            unassigned.append({"booking_id": b.get("id"), "reason": "no_candidates"})
            continue

        end_dt = best_start + timedelta(minutes=duration_min)
        delayed = best_start > start_dt

        # Record assignment
        assigned_amb = ambulance_by_id.get(best_id, {})
        assignments.append({
            "booking_id": b.get("id"),
            "ambulance_id": best_id,
            "start_time": best_start.strftime("%H:%M"),
            "end_time": end_dt.strftime("%H:%M"),
            "requested_start": start_dt.strftime("%H:%M"),
            "delayed": delayed,
            "service_type": req.get("service_type"),
            "trip_type": req.get("trip_type"),
            "pickup_location_postal": req.get("pickup_location_postal"),
            "dropoff_location_postal": req.get("dropoff_location_postal"),
            # Optional call/external linkage and addresses for UI convenience
            "call_id": b.get("call_id"),
            "full_pickup_address": b.get("full_pickup_address"),
            "full_dropoff_address": b.get("full_dropoff_address"),
            # Extra metadata for UI tags
            "booking_service_tags": _booking_service_tags(req),
            "ambulance_type": assigned_amb.get("type"),
            "ambulance_features": assigned_amb.get("features", []),
            "ambulance_location": assigned_amb.get("location"),
            # Pickup/Dropoff region tags for readability
            "pickup_region": _region_from_postal(req.get("pickup_location_postal")),
            "dropoff_region": _region_from_postal(req.get("dropoff_location_postal")),
            # If a preferred id was chosen and differs from any original recommendation, surface it
            "serving_as_alternative_for": (
                req.get("original_recommended_ambulance_id")
                if preferred_id and req.get("original_recommended_ambulance_id") and req.get("original_recommended_ambulance_id") != best_id
                else None
            ),
        })

        # Update availability for chosen ambulance
        availability[best_id] = end_dt

    notes: List[str] = [
        f"Planned {len(assignments)} assignments for {len(bookings)} bookings",
        "Greedy scheduler: earliest-available ambulance selected per job",
    ]

    return {
        "date": target_date,
        "assignments": assignments,
        "unassigned": unassigned,
        "fleet_size": len(ambulances),
        "notes": notes,
    }



# ---- Availability check for a single booking request ----
def check_availability(booking_req: Dict[str, Any]) -> Dict[str, Any]:
    """Return availability for the given request (date/time/service).

    The function inspects existing bookings for the same date, builds a simple
    per-ambulance busy schedule using the same heuristics as
    `recommend_schedule`, and determines whether any suitable ambulance is free
    exactly at the requested start time for the required duration.

    Response schema (example):
    {
      "date": "2025-08-12",
      "requested_start": "08:30",
      "requested_end": "09:45",
      "duration_minutes": 75,
      "required_ambulance_type": "oxygen_support" | null,
      "heavy_lifting": false,
      "available": true,
      "ambulance_id": "AMB-SG-002",
      "next_available_time": "08:30",        # if not available
      "next_ambulance_id": "AMB-SG-010"      # if not available
    }
    """
    date_norm = _normalize_date((booking_req or {}).get("date_of_booking"))
    t = _parse_time((booking_req or {}).get("time_of_booking"))
    if not date_norm or not t:
        return {
            "date": (booking_req or {}).get("date_of_booking"),
            "requested_start": (booking_req or {}).get("time_of_booking"),
            "duration_minutes": 0,
            "available": False,
            "notes": ["Invalid date/time"],
        }

    day_start = _start_of_day(date_norm)
    requested_start_dt = datetime.combine(day_start.date(), t)
    duration_min = _estimate_duration_minutes(booking_req)
    requested_end_dt = requested_start_dt + timedelta(minutes=duration_min)

    required_type = _required_ambulance_type(booking_req)
    heavy = _heavy_lifting_required(booking_req)

    # Candidate ambulances matching service constraints
    ambulances = fetch_ambulances()
    if required_type:
        candidates = [a for a in ambulances if a.get("type") == required_type]
    else:
        if heavy:
            candidates = [a for a in ambulances if a.get("type") != "small"]
        else:
            smalls = [a for a in ambulances if a.get("type") == "small"]
            candidates = smalls if smalls else list(ambulances)
    if heavy:
        candidates = [a for a in candidates if a.get("type") != "small"]

    # Build busy intervals per ambulance from current day plan
    schedule = recommend_schedule(date_norm)
    busy_by_amb: Dict[str, List[tuple[datetime, datetime]]] = {}
    for asg in schedule.get("assignments", []):
        try:
            s = datetime.combine(
                day_start.date(), datetime.strptime(asg["start_time"], "%H:%M").time()
            )
            e = datetime.combine(
                day_start.date(), datetime.strptime(asg["end_time"], "%H:%M").time()
            )
        except Exception:
            # Skip malformed entries just in case
            continue
        busy_by_amb.setdefault(asg.get("ambulance_id"), []).append((s, e))
    for intervals in busy_by_amb.values():
        intervals.sort(key=lambda x: x[0])

    def _intervals_free(intervals: List[tuple[datetime, datetime]], start_dt: datetime, end_dt: datetime) -> bool:
        for s, e in intervals:
            # overlap if not (end <= s or start >= e)
            if not (end_dt <= s or start_dt >= e):
                return False
        return True

    # Find a free candidate at the requested time
    chosen_id = None
    for a in candidates:
        if _intervals_free(busy_by_amb.get(a["id"], []), requested_start_dt, requested_end_dt):
            chosen_id = a["id"]
            break

    result: Dict[str, Any] = {
        "date": date_norm,
        "requested_start": requested_start_dt.strftime("%H:%M"),
        "requested_end": requested_end_dt.strftime("%H:%M"),
        "duration_minutes": duration_min,
        "required_ambulance_type": required_type,
        "heavy_lifting": heavy,
        "available": bool(chosen_id),
    }
    if chosen_id:
        result["ambulance_id"] = chosen_id
        return result

    # If none free exactly at requested time, propose earliest next slot among candidates
    def _earliest_slot(intervals: List[tuple[datetime, datetime]], start_dt: datetime, duration_minutes: int) -> datetime:
        cur = start_dt
        need = timedelta(minutes=duration_minutes)
        for s, e in sorted(intervals, key=lambda x: x[0]):
            if e <= cur:
                continue
            if s - cur >= need:
                return cur
            cur = e
        return cur

    best_time: Optional[datetime] = None
    best_id: Optional[str] = None
    for a in candidates:
        cand_time = _earliest_slot(busy_by_amb.get(a["id"], []), requested_start_dt, duration_min)
        if best_time is None or cand_time < best_time:
            best_time = cand_time
            best_id = a["id"]

    if best_time is not None:
        result["next_available_time"] = best_time.strftime("%H:%M")
        if best_id:
            result["next_ambulance_id"] = best_id

    # Additionally, surface alternative ambulances that are free in the requested slot
    # even if they do not meet the strict case requirements (type/heavy rules).
    # This helps operators pick a fallback quickly.

    def _postal_distance(hub_postal: Optional[str], pickup_postal: Optional[str]) -> int:
        try:
            if not hub_postal or not pickup_postal:
                return 10_000_000
            return abs(int(str(hub_postal)[:6]) - int(str(pickup_postal)[:6]))
        except Exception:
            return 10_000_000

    alternatives: List[Dict[str, Any]] = []
    pickup_postal = (booking_req or {}).get("pickup_location_postal")
    candidate_ids = {a["id"] for a in candidates}
    for a in ambulances:
        # Skip if it already satisfied constraints but somehow wasn't chosen
        # (should not happen here because chosen_id would have been set).
        if a["id"] in candidate_ids:
            continue
        if _intervals_free(busy_by_amb.get(a["id"], []), requested_start_dt, requested_end_dt):
            reason = "type_mismatch" if (required_type and a.get("type") != required_type) else None
            if heavy and a.get("type") == "small":
                reason = (reason + ";" if reason else "") + "small_not_suitable_for_heavy"
            dist = _postal_distance(a.get("base_postal"), pickup_postal)
            alternatives.append({
                "ambulance_id": a["id"],
                "ambulance_type": a.get("type"),
                "ambulance_location": a.get("location"),
                "ambulance_features": a.get("features", []),
                "base_postal": a.get("base_postal"),
                "reason": reason or "available_now",
                "distance_score": dist,
            })

    alternatives.sort(key=lambda x: (x.get("distance_score", 10_000_000), x.get("ambulance_id")))
    # Limit to the top 5 suggestions to keep UI concise
    if alternatives:
        result["alternative_ambulances"] = alternatives[:5]
    return result
