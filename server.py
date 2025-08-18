import os
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
import requests
from flask_cors import CORS
from datetime import datetime, timedelta

load_dotenv()

app = Flask(__name__, template_folder="templates", static_folder="static")
# Enable permissive CORS for all routes during testing
CORS(
    app,
    resources={r"/*": {"origins": "*"}},
    methods=["GET", "HEAD", "POST", "OPTIONS", "PUT", "PATCH", "DELETE"],
    allow_headers=["*"],
    expose_headers=["*"],
    supports_credentials=False,
    send_wildcard=True,
    max_age=86400,
)

# Deterministic pricing (no LLM)
from pricing import price_quote

# Database setup and helpers
from db import (
    init_db_and_seed,
    fetch_ambulances,
    create_booking,
    list_bookings,
    list_bookings_for_date,
    delete_booking,
    get_booking_by_id,
    update_booking_request_fields,
)
from scheduler import recommend_schedule, check_availability, _estimate_duration_minutes as _estimate_duration_minutes, _booking_service_tags as _booking_service_tags

# Initialize database and ensure seed data exists
init_db_and_seed()

## No reimplementation here; we defer to ai_price inside desicion.py


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/price")
def api_price():
    data = request.get_json(force=True, silent=True) or {}
    # Deterministic-only pricing (no persistence here)
    out = price_quote(data)
    return jsonify(out)


@app.get("/api/ambulances")
def api_ambulances():
    """List ambulances with optional filters: location, type, feature."""
    location = request.args.get("location")
    type_ = request.args.get("type")
    feature = request.args.get("feature")
    rows = fetch_ambulances(location=location, type_=type_, feature=feature)
    return jsonify({"ambulances": rows})


@app.get("/api/bookings")
def api_bookings():
    """Return recent bookings for inspection (debug/admin)."""
    try:
        limit = int(request.args.get("limit", "50"))
    except Exception:
        limit = 50
    rows = list_bookings(limit=limit)
    return jsonify({"bookings": rows})


@app.get("/api/bookings/<int:booking_id>")
def api_booking_get(booking_id: int):
    """Return a single booking record as JSON."""
    row = get_booking_by_id(booking_id)
    if not row:
        return jsonify({"error": "not_found"}), 404
    return jsonify(row)


@app.get("/api/recommend_schedule")
def api_recommend_schedule():
    date_str = request.args.get("date") or ""
    result = recommend_schedule(date_str)
    return jsonify(result)


@app.post("/api/check_availability")
def api_check_availability():
    data = request.get_json(force=True, silent=True) or {}
    result = check_availability(data)
    return jsonify(result)


@app.post("/api/book")
def api_book():
    """Create a confirmed booking and return quote + booking id."""
    data: Dict[str, Any] = request.get_json(force=True, silent=True) or {}
    # Mark as confirmed booking in the stored request JSON
    try:
        data = dict(data)
    except Exception:
        pass
    data["booked"] = True

    out = price_quote(data)
    try:
        booking_id = create_booking(data, out)
        out["booking_id"] = booking_id
    except Exception as e:
        out.setdefault("notes", []).append(f"DB save failed: {type(e).__name__}")
    return jsonify(out)


@app.get("/schedule")
def schedule_page():
    return render_template("schedule.html")


# ---- New Calendar page ----
@app.get("/calendar")
def calendar_page():
    return render_template("calendar.html")


# ---- Calendar events feed for FullCalendar ----
@app.get("/api/calendar/events")
def api_calendar_events():
    """Return events for FullCalendar between start and end (ISO date strings).

    We aggregate per-day schedule assignments and emit one event per assignment.
    """
    start = request.args.get("start") or ""
    end = request.args.get("end") or ""
    # FullCalendar sends ISO timestamps; we only care about dates
    def _to_date(s: str) -> Optional[datetime.date]:
        s = (s or "").split("T")[0]
        try:
            return datetime.strptime(s, "%Y-%m-%d").date()
        except Exception:
            return None
    ds = _to_date(start)
    de = _to_date(end)
    if ds is None or de is None:
        # Fallback: today +/- 7
        today = datetime.utcnow().date()
        ds = today - timedelta(days=7)
        de = today + timedelta(days=7)

    # Deterministic color palette per ambulance id
    palette = [
        "#4F7CFF",  # blue
        "#2AC8DB",  # teal
        "#8BC34A",  # green
        "#FF9800",  # orange
        "#E91E63",  # pink
        "#9C27B0",  # purple
        "#00BCD4",  # cyan
        "#3F51B5",  # indigo
        "#795548",  # brown
        "#607D8B",  # blue grey
    ]

    def color_for_ambulance(aid: str | None) -> dict[str, str]:
        if not aid:
            return {"color": "#9aa0a6", "textColor": "#000"}
        # Stable simple hash
        h = 0
        for ch in str(aid):
            h = (h * 31 + ord(ch)) % 2_147_483_647
        c = palette[h % len(palette)]
        # Use white text for dark backgrounds
        text = "#fff"
        # FullCalendar recognizes 'color' for both background+border
        return {"color": c, "textColor": text}

    events = []
    cur = ds
    while cur < de:
        date_str = cur.strftime("%Y-%m-%d")
        plan = recommend_schedule(date_str)
        assignments = {int(a.get("booking_id")): a for a in plan.get("assignments", []) if a.get("booking_id") is not None}
        # Emit one event per booking on this date, assigned or not
        for b in list_bookings_for_date(date_str):
            bid = int(b.get("id"))
            req = b.get("request_json") or {}
            # Start time from request, fallback 09:00
            tval = req.get("time_of_booking") or "09:00"
            try:
                t = datetime.strptime(tval, "%H:%M").time()
            except Exception:
                t = datetime.strptime("09:00", "%H:%M").time()
            start_dt = datetime.combine(cur, t)
            # Duration heuristic (uses manual override if present)
            try:
                dur_min = int(_estimate_duration_minutes(req))
            except Exception:
                dur_min = 60
            end_dt = start_dt + timedelta(minutes=max(15, dur_min))

            a = assignments.get(bid)
            amb_id = a.get("ambulance_id") if a else None
            colors = color_for_ambulance(amb_id)
            title = f"{(amb_id or '[Unassigned]')} · #{bid}"
            events.append({
                "id": str(bid),
                "title": title,
                "start": start_dt.isoformat(),
                "end": end_dt.isoformat(),
                **colors,
                "extendedProps": {
                    "ambulance_id": amb_id,
                    "requested_start": a.get("requested_start") if a else req.get("time_of_booking"),
                    "delayed": bool(a.get("delayed")) if a else False,
                    "booking_service_tags": (a.get("booking_service_tags") if a else []) or [],
                    "ambulance_type": a.get("ambulance_type") if a else None,
                    "ambulance_features": (a.get("ambulance_features") if a else []) or [],
                    "pickup_region": a.get("pickup_region") if a else None,
                    "dropoff_region": a.get("dropoff_region") if a else None,
                    "is_unassigned": a is None,
                },
            })
        cur += timedelta(days=1)
    return jsonify(events)


@app.post("/api/calendar/events/<int:booking_id>/move")
def api_calendar_move(booking_id: int):
    """Update a booking's date and/or time based on drag/resize in the calendar.

    Accepts JSON
    {
      "date": "YYYY-MM-DD",  # optional; if absent infer from start
      "start": "HH:MM",       # optional new start time
      "end": "HH:MM",         # optional; used to compute manual_duration_minutes
    }
    """
    payload = request.get_json(force=True, silent=True) or {}
    # Infer date from ISO start if needed
    date_val = payload.get("date")
    if not date_val and isinstance(payload.get("start"), str) and "-" in payload["start"]:
        try:
            date_val = payload["start"].split("T")[0]
        except Exception:
            date_val = None
    # If start contains full ISO, extract time
    def _only_time(s: str | None) -> str | None:
        if not s:
            return None
        try:
            if "T" in s:
                s = s.split("T", 1)[1]
            if "+" in s:
                s = s.split("+", 1)[0]
            return s[:5]
        except Exception:
            return None
    start_time = _only_time(payload.get("start")) or payload.get("start_time")
    end_time = _only_time(payload.get("end")) or payload.get("end_time")

    changes: Dict[str, Any] = {}
    if date_val:
        changes["date_of_booking"] = date_val
    if start_time:
        changes["time_of_booking"] = start_time
    # Derive manual duration when end_time provided
    if start_time and end_time:
        try:
            st = datetime.strptime(start_time, "%H:%M")
            et = datetime.strptime(end_time, "%H:%M")
            dur = int((et - st).total_seconds() // 60)
            if dur > 0:
                changes["manual_duration_minutes"] = dur
        except Exception:
            pass

    ok = update_booking_request_fields(booking_id, changes)
    return jsonify({"ok": bool(ok)}), (200 if ok else 400)



@app.delete("/api/bookings/<int:booking_id>")
def api_delete_booking(booking_id: int):
    ok = delete_booking(booking_id)
    return jsonify({"ok": bool(ok)}), (200 if ok else 404)


# ---- New pages: Ambulances list and per-ambulance schedule ----
@app.get("/ambulances")
def ambulances_page():
    return render_template("ambulances.html")


@app.get("/ambulances/<amb_id>")
def ambulance_detail_page(amb_id: str):
    return render_template("ambulance.html", amb_id=amb_id)


@app.get("/api/ambulances/<amb_id>")
def api_get_ambulance(amb_id: str):
    rows = fetch_ambulances()
    item = next((a for a in rows if a.get("id") == amb_id), None)
    if not item:
        return jsonify({"error": "not_found", "id": amb_id}), 404
    return jsonify(item)


@app.get("/api/ambulances/<amb_id>/schedule")
def api_ambulance_schedule(amb_id: str):
    # Range params
    start_param = request.args.get("start")
    days_param = request.args.get("days", "7")
    try:
        days = max(1, min(31, int(days_param)))
    except Exception:
        days = 7

    # Validate ambulance exists
    rows = fetch_ambulances()
    amb = next((a for a in rows if a.get("id") == amb_id), None)
    if not amb:
        return jsonify({"error": "not_found", "id": amb_id}), 404

    # Determine start date (UTC today by default)
    def _norm_date(v: str | None) -> datetime.date:
        if not v:
            return datetime.utcnow().date()
        for df in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(v, df).date()
            except Exception:
                continue
        return datetime.utcnow().date()

    start_date = _norm_date(start_param)

    out_dates: list[dict[str, Any]] = []
    for i in range(days):
        d = start_date + timedelta(days=i)
        ds = d.strftime("%Y-%m-%d")
        plan = recommend_schedule(ds)
        # Filter assignments for this ambulance
        items = [a for a in (plan.get("assignments") or []) if a.get("ambulance_id") == amb_id]
        # Compute busy minutes for the day from assignment windows
        busy_min = 0
        for a in items:
            try:
                st = datetime.strptime(a["start_time"], "%H:%M")
                et = datetime.strptime(a["end_time"], "%H:%M")
                busy_min += int((et - st).total_seconds() // 60)
            except Exception:
                pass
        out_dates.append({
            "date": ds,
            "assignments": items,
            "busy_minutes": busy_min,
        })

    return jsonify({
        "ambulance": amb,
        "dates": out_dates,
        "range": {"start": start_date.strftime("%Y-%m-%d"), "days": days},
    })


# ---- Calendar export (.ics) for a booking ----
from flask import Response

@app.get("/api/bookings/<int:booking_id>/calendar.ics")
def api_booking_calendar(booking_id: int):
    row = get_booking_by_id(booking_id)
    if not row:
        return jsonify({"error": "not_found"}), 404

    req = row.get("request_json") or {}

    # --- Helpers ---
    def _normalize_date(value: Any) -> str:
        v = (str(value or "").strip())
        for df in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(v, df).strftime("%Y-%m-%d")
            except Exception:
                continue
        # Fallback to today
        return datetime.utcnow().strftime("%Y-%m-%d")

    def _parse_time(value: Any) -> str:
        v = (str(value or "").strip())
        try:
            return datetime.strptime(v, "%H:%M").strftime("%H:%M")
        except Exception:
            return "09:00"

    def _estimate_duration_minutes(booking_req: Dict[str, Any]) -> int:
        add = (booking_req.get("additional_requirements") or {}) if isinstance(booking_req, dict) else {}
        duration = 60
        trip_type = (booking_req.get("trip_type") or "").lower()
        service_type = (booking_req.get("service_type") or "").lower()
        if trip_type == "two_way" or service_type == "two_way_tcu":
            duration = 120
        try:
            waiting_int = int((add.get("waiting_time_minutes") or 0))
        except Exception:
            waiting_int = 0
        duration += max(0, waiting_int)
        if bool(add.get("escort_service")):
            duration = max(duration, 120)
        if bool(add.get("case_cancellation_before_arrival")) or bool(add.get("case_cancellation_upon_arrival")):
            duration = max(duration, 30)
        return int(duration)

    def _ics_escape(text: str) -> str:
        return (
            str(text)
            .replace("\\", "\\\\")
            .replace(";", "\\;")
            .replace(",", "\\,")
            .replace("\n", "\\n")
        )

    date_str = _normalize_date(req.get("date_of_booking"))
    time_str = _parse_time(req.get("time_of_booking"))
    start_dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
    end_dt = start_dt + timedelta(minutes=_estimate_duration_minutes(req))

    def _fmt(dt: datetime, z: bool = False) -> str:
        if z:
            return dt.strftime("%Y%m%dT%H%M%SZ")
        return dt.strftime("%Y%m%dT%H%M%S")

    pickup = (req.get("pickup_location_postal") or "")
    dropoff = (req.get("dropoff_location_postal") or "")
    title = f"Ambulance Booking #{booking_id}"
    description_parts = []
    if pickup or dropoff:
        description_parts.append(f"Route: {pickup} -> {dropoff}")
    if row.get("quote_total") is not None:
        description_parts.append(f"Estimated total: ${row['quote_total']}")
    if req.get("service_type"):
        description_parts.append(f"Service: {req.get('service_type')}")
    if req.get("trip_type"):
        description_parts.append(f"Trip: {req.get('trip_type')}")
    description = _ics_escape("\n".join(description_parts))

    ics_lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Ambulance App//EN",
        "BEGIN:VEVENT",
        f"UID:booking-{booking_id}@ambulance",
        f"DTSTAMP:{_fmt(datetime.utcnow(), z=True)}",
        f"DTSTART:{_fmt(start_dt)}",
        f"DTEND:{_fmt(end_dt)}",
        f"SUMMARY:{_ics_escape(title)}",
        f"DESCRIPTION:{description}",
        f"LOCATION:{_ics_escape(str(pickup))}",
        # Add a 15-minute prior reminder
        "BEGIN:VALARM",
        "TRIGGER:-PT15M",
        "ACTION:DISPLAY",
        "DESCRIPTION:Reminder",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    body = "\r\n".join(ics_lines) + "\r\n"
    headers = {
        "Content-Type": "text/calendar; charset=utf-8",
        "Content-Disposition": f"attachment; filename=booking-{booking_id}.ics",
    }
    return Response(body, headers=headers)


@app.get("/bookings/<int:booking_id>")
def booking_detail_page(booking_id: int):
    row = get_booking_by_id(booking_id)
    if not row:
        return jsonify({"error": "not_found"}), 404

    req = row.get("request_json") or {}
    try:
        date_str = (req.get("date_of_booking") or "")
        time_str = (req.get("time_of_booking") or "09:00")
        start_dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
    except Exception:
        # Fallbacks for mixed date formats
        try:
            start_dt = datetime.strptime("09:00", "%H:%M")
        except Exception:
            start_dt = datetime.utcnow()
    # Duration heuristic (same as scheduler)
    try:
        dur_min = int(_estimate_duration_minutes(req))
    except Exception:
        dur_min = 60
    end_dt = start_dt + timedelta(minutes=max(15, dur_min))

    # Service tags for UI chips
    try:
        service_tags = _booking_service_tags(req)
    except Exception:
        service_tags = []

    # Build Google Calendar link similar to other pages
    try:
        ds = (str(req.get("date_of_booking")) or "").replace("-", "")
        st = (str(req.get("time_of_booking")) or "09:00").replace(":", "") + "00"
        et = end_dt.strftime("%H%M00")
        start_iso = ds + "T" + st
        end_iso = ds + "T" + et
        title = f"Ambulance Booking #{booking_id}"
        details = f"Service: {req.get('service_type') or ''} | Trip: {req.get('trip_type') or ''}"
        loc = req.get("pickup_location_postal") or ""
        gcal_url = (
            "https://calendar.google.com/calendar/render?" 
            f"action=TEMPLATE&ctz=Asia/Singapore&text={title}&dates={start_iso}%2F{end_iso}&details={details}&location={loc}"
        )
    except Exception:
        gcal_url = None

    return render_template(
        "booking.html",
        booking=row,
        start_time=start_dt.strftime("%H:%M"),
        end_time=end_dt.strftime("%H:%M"),
        duration_minutes=max(15, dur_min),
        service_tags=service_tags,
        ics_url=f"/api/bookings/{booking_id}/calendar.ics",
        gcal_url=gcal_url,
    )


@app.get("/api/calls/<call_id>")
def api_get_call(call_id: str):
    """Proxy to Vapi Get Call API to fetch call details (recording, transcript, etc.).

    Env var: VAPI_TOKEN must be set to the Bearer token for Vapi.
    We also attempt to extract a convenient audio_url for the UI.
    """
    # Priority: explicit header/query from client (so operators can supply a token)
    token = (
        request.headers.get("X-Vapi-Token")
        or request.args.get("token")
        or os.getenv("VAPI_TOKEN")
        or os.getenv("VAPI_API_KEY")
        or os.getenv("VAPI_KEY")
    )
    # Also allow a full Authorization header to be forwarded from client
    auth_header = request.headers.get("Authorization")
    if not token and auth_header:
        # Support either full 'Bearer <token>' or raw token
        if auth_header.lower().startswith("bearer "):
            token = auth_header.split(" ", 1)[1]
        else:
            token = auth_header
    if not token:
        # Attempt to (re)load dotenv in case token was added post-startup
        try:
            load_dotenv(override=False)
            token = os.getenv("VAPI_TOKEN") or os.getenv("VAPI_API_KEY") or os.getenv("VAPI_KEY")
        except Exception:
            pass
    if not token:
        return jsonify({"ok": False, "error": "missing_vapi_token"}), 400
    try:
        url = f"https://api.vapi.ai/call/{call_id}"
        resp = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=30)
        try:
            data = resp.json()
        except Exception:
            data = {"raw": resp.text}

        def _find_audio_url(obj):
            try:
                if obj is None:
                    return None
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        kl = str(k).lower()
                        if kl in ("recordingurl", "audiourl", "audio_url", "audio", "recording"):
                            if isinstance(v, str) and v.startswith("http"):
                                return v
                            if isinstance(v, dict):
                                u = v.get("url") or v.get("href")
                                if isinstance(u, str) and u.startswith("http"):
                                    return u
                        # Recurse
                        av = _find_audio_url(v)
                        if av:
                            return av
                elif isinstance(obj, list):
                    for i in obj:
                        av = _find_audio_url(i)
                        if av:
                            return av
            except Exception:
                return None
            return None

        audio_url = _find_audio_url(data)
        out = {"ok": resp.ok, "status": resp.status_code, "audio_url": audio_url, "data": data}
        return jsonify(out), (200 if resp.ok else resp.status_code)
    except Exception as e:
        return jsonify({"ok": False, "error": type(e).__name__}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8000")), debug=True)


