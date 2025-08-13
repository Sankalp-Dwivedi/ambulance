## Ambulance API Reference

Base URL: `http://localhost:8000`

Auth: None (local/dev)

Content-Type: `application/json` for all JSON endpoints

Timezone: All times are provided/expected in local time with `HH:MM` 24h format unless noted.

### Common Objects

- **Booking request JSON**
  - `date_of_booking` (string, required): Date. Formats accepted: `YYYY-MM-DD`, `DD/MM/YYYY`, `DD-MM-YYYY`, `YYYY/MM/DD`
  - `time_of_booking` (string, required): Time `HH:MM` (24h)
  - `pickup_location_postal` (string, optional)
  - `dropoff_location_postal` (string, optional)
  - `patient_body_weight_kg` (number, optional)
  - `service_type` (string, optional): One of: `one_way_discharge_transfer`, `two_way_tcu`, `one_way_ae` (if omitted, inferred from `trip_type`)
  - `trip_type` (string, optional): `one_way` or `two_way`
  - `additional_requirements` (object, optional; defaults shown):
    - `oxygen_liters` (int, default 0)
    - `waiting_time_minutes` (int, default 0)
    - `resuscitation_needed` (bool, default false)
    - `psychiatric_case` (bool, default false)
    - `lift_landing` (bool, default false)
    - `suction_required` (bool, default false)
    - `special_care` (bool, default false)
    - `terminal_discharge` (bool, default false)
    - `escort_service` (bool, default false)
    - `staircase_carry` (bool, default false)
    - `bariatric_support` (bool, default false)
    - `hospital_to_airport_or_seaport` (bool, default false)
    - `case_cancellation_upon_arrival` (bool, default false)
    - `case_cancellation_before_arrival` (bool, default false)

- **Ambulance object**
  - `id` (string)
  - `location` (string): Region label
  - `type` (string): e.g., `small`, `oxygen_support`, `psychiatric_support`, `pregnancy_support`
  - `features` (string[])
  - `base_postal` (string | null)

- **Schedule assignment**
  - `booking_id` (int)
  - `ambulance_id` (string)
  - `start_time` (string `HH:MM`)
  - `end_time` (string `HH:MM`)
  - `requested_start` (string `HH:MM`)
  - `delayed` (bool)
  - `service_type`, `trip_type`, `pickup_location_postal`, `dropoff_location_postal`
  - `booking_service_tags` (string[])
  - `ambulance_type` (string)
  - `ambulance_features` (string[])
  - `ambulance_location` (string)
  - `pickup_region`, `dropoff_region` (string | null)
  - `serving_as_alternative_for` (string | null)

## Booking & Pricing

### POST `/api/price`
- **Purpose**: Deterministic quote for a booking (no persistence)
- **Body**: Booking request JSON (see above)
- **Response 200**:
```json
{
  "breakdown": { "base_fare": 20, "oxygen_per_litre": { "unit_price": 10, "quantity": 3, "amount": 30 } },
  "total": 50,
  "call_for_quote": [],
  "notes": ["Deterministic pricing applied (no LLM)"],
  "actions": {
    "base_fare_key": "one_way_discharge_transfer",
    "time_slot": "weekday_0830_1659",
    "add_ons": [ { "key": "oxygen_per_litre", "quantity": 3, "apply": true } ],
    "call_for_quote": [],
    "notes": ["Deterministic pricing applied (no LLM)"]
  },
  "pricing_source": "ambulance_pricing.json",
  "input_hash": "abcdef0123456789"
}
```
- **Example**:
```bash
curl -X POST http://localhost:8000/api/price \
  -H 'Content-Type: application/json' \
  -d '{"date_of_booking":"2025-08-12","time_of_booking":"10:00","trip_type":"one_way"}'
```

### POST `/api/book`
- **Purpose**: Create a confirmed booking; returns quote + `booking_id`
- **Body**: Booking request JSON. The server sets `"booked": true` automatically.
- **Response 200**: Same as `/api/price` plus
```json
{ "booking_id": 123 }
```
- **Example**:
```bash
curl -X POST http://localhost:8000/api/book \
  -H 'Content-Type: application/json' \
  -d '{"date_of_booking":"2025-08-12","time_of_booking":"10:00","trip_type":"one_way"}'
```

### GET `/api/bookings`
- **Purpose**: List recent bookings
- **Query**: `limit` (int, default 50)
- **Response 200**:
```json
{
  "bookings": [
    {
      "id": 123,
      "created_at": "2025-08-12T06:13:05.548466",
      "quote_total": 50,
      "request_json": { "...": "..." },
      "quote_json": { "...": "..." }
    }
  ]
}
```

### DELETE `/api/bookings/{booking_id}`
- **Purpose**: Delete a booking
- **Response**: `{"ok": true}` with 200 if deleted; 404 if not found

### GET `/api/bookings/{booking_id}/calendar.ics`
- **Purpose**: Download an .ics calendar file for the booking
- **Response 200**: `text/calendar` attachment
- **Response 404**: `{"error":"not_found"}`

## Ambulances & Schedules

### GET `/api/ambulances`
- **Purpose**: List ambulances with optional filters
- **Query**:
  - `location` (string)
  - `type` (string)
  - `feature` (string; filter applied after fetch)
- **Response 200**:
```json
{ "ambulances": [ { "id": "AMB-SG-001", "location": "Central Singapore", "type": "small", "features": ["basic_support"], "base_postal": "179097" } ] }
```

### GET `/api/ambulances/{amb_id}`
- **Purpose**: Get details for one ambulance
- **Response 200**: Ambulance object
- **Response 404**: `{"error":"not_found","id":"..."}`
- **Example**:
```bash
curl http://localhost:8000/api/ambulances/AMB-SG-001
```

### GET `/api/ambulances/{amb_id}/schedule`
- **Purpose**: Multi-day schedule summary for one ambulance
- **Query**:
  - `start` (date; optional; defaults to today)
  - `days` (int 1–31; default 7)
- **Response 200**:
```json
{
  "ambulance": { "id": "AMB-SG-001", "...": "..." },
  "dates": [
    {
      "date": "2025-08-12",
      "assignments": [ { "booking_id": 123, "start_time": "10:00", "end_time": "11:00", "...": "..." } ],
      "busy_minutes": 60
    }
  ],
  "range": { "start": "2025-08-12", "days": 7 }
}
```

### GET `/api/recommend_schedule`
- **Purpose**: Compute a daily schedule assignment across all ambulances
- **Query**: `date` (string, any accepted date format)
- **Response 200**:
```json
{
  "date": "2025-08-12",
  "assignments": [ { "booking_id": 123, "ambulance_id": "AMB-SG-001", "start_time": "10:00", "end_time": "11:00", "...": "..." } ],
  "unassigned": [],
  "fleet_size": 12,
  "notes": ["Planned 1 assignments for 1 bookings", "Greedy scheduler: earliest-available ambulance selected per job"]
}
```

### POST `/api/check_availability`
- **Purpose**: Check whether a booking request is available at the requested time; propose alternatives if not
- **Body**: Booking request JSON
- **Response 200**:
```json
{
  "date": "2025-08-12",
  "requested_start": "10:00",
  "requested_end": "11:00",
  "duration_minutes": 60,
  "required_ambulance_type": "oxygen_support",
  "heavy_lifting": false,
  "available": true,
  "ambulance_id": "AMB-SG-002"
}
```
- If not available:
```json
{
  "date": "2025-08-12",
  "requested_start": "10:00",
  "requested_end": "11:00",
  "duration_minutes": 60,
  "required_ambulance_type": null,
  "heavy_lifting": false,
  "available": false,
  "next_available_time": "10:30",
  "next_ambulance_id": "AMB-SG-010",
  "alternative_ambulances": [
    { "ambulance_id": "AMB-SG-011", "ambulance_type": "small", "ambulance_location": "West Singapore", "ambulance_features": ["basic_support"], "base_postal": "640123", "reason": "available_now", "distance_score": 999 }
  ]
}
```
- **Example**:
```bash
curl -X POST http://localhost:8000/api/check_availability \
  -H 'Content-Type: application/json' \
  -d '{"date_of_booking":"2025-08-12","time_of_booking":"10:00","trip_type":"one_way"}'
```

## Calendar APIs (FullCalendar integration)

### GET `/api/calendar/events`
- **Purpose**: Feed events for FullCalendar between `start` and `end`
- **Query**:
  - `start` (ISO date/time; only `YYYY-MM-DD` part used)
  - `end` (ISO date/time; exclusive)
  - If either is missing/invalid, defaults to `[today-7, today+7]`
- **Response 200**: Array of events
```json
[
  {
    "id": "123",
    "title": "AMB-SG-001 · #123",
    "start": "2025-08-12T10:00:00",
    "end": "2025-08-12T11:00:00",
    "color": "#4F7CFF",
    "textColor": "#fff",
    "extendedProps": {
      "ambulance_id": "AMB-SG-001",
      "requested_start": "10:00",
      "delayed": false,
      "booking_service_tags": ["basic support","one way"],
      "ambulance_type": "small",
      "ambulance_features": ["basic_support"],
      "pickup_region": "Central Singapore",
      "dropoff_region": "West Singapore",
      "is_unassigned": false
    }
  }
]
```

### POST `/api/calendar/events/{booking_id}/move`
- **Purpose**: Update a booking’s date/time based on drag/resize in the calendar
- **Body**:
```json
{
  "date": "YYYY-MM-DD",     // optional; inferred from "start" if full ISO is provided
  "start": "HH:MM or ISO",  // optional
  "end": "HH:MM or ISO"     // optional; if provided, sets manual_duration_minutes
}
```
- Also accepted: `start_time` and `end_time` as `HH:MM`.
- **Response**:
  - 200: `{"ok": true}` if updated
  - 400: `{"ok": false}` if update failed

## UI Pages

- GET `/` → index form (HTML)
- GET `/schedule` → daily schedule view (HTML)
- GET `/calendar` → weekly/monthly calendar (HTML)

## Error Handling

- 400: Bad request for failed updates (e.g., calendar move)
- 404: Not found for missing ambulance or booking resources
- 500: Unhandled errors (server-side exceptions)

## Tips and Notes

- Only confirmed bookings (where `request_json.booked` is true or missing) appear in the schedule and calendar feeds.
- Duration is derived from service/trip and `additional_requirements` (e.g., waiting time, escort service); can be overridden with `manual_duration_minutes` via the calendar move endpoint (by providing both `start` and `end` times).
- For schedule generation and availability checks, suitable ambulance type is inferred (e.g., `oxygen_support` for oxygen/resuscitation; `psychiatric_support` for psychiatric cases).

### Quick Start Examples

- Create a booking:
```bash
curl -X POST http://localhost:8000/api/book \
  -H 'Content-Type: application/json' \
  -d '{"date_of_booking":"2025-08-12","time_of_booking":"10:00","trip_type":"one_way","service_type":"one_way_discharge_transfer"}'
```

- List bookings:
```bash
curl http://localhost:8000/api/bookings?limit=10
```

- Get calendar events for a week:
```bash
curl "http://localhost:8000/api/calendar/events?start=2025-08-11&end=2025-08-18"
```

- Drag/resize update (move booking 123):
```bash
curl -X POST http://localhost:8000/api/calendar/events/123/move \
  -H 'Content-Type: application/json' \
  -d '{"start":"2025-08-12T11:00:00","end":"2025-08-12T12:00:00"}'
```

- Delete a booking:
```bash
curl -X DELETE http://localhost:8000/api/bookings/123
```

- Ambulance schedule for 14 days:
```bash
curl "http://localhost:8000/api/ambulances/AMB-SG-001/schedule?start=2025-08-12&days=14"
```

- ICS export:
```bash
curl -OJ http://localhost:8000/api/bookings/123/calendar.ics
```

- Check availability:
```bash
curl -X POST http://localhost:8000/api/check_availability \
  -H 'Content-Type: application/json' \
  -d '{"date_of_booking":"2025-08-12","time_of_booking":"10:00","additional_requirements":{"oxygen_liters":2}}'
```

- Recommend schedule:
```bash
curl "http://localhost:8000/api/recommend_schedule?date=2025-08-12"
```

- List ambulances:
```bash
curl "http://localhost:8000/api/ambulances?type=oxygen_support"
```

- Get specific ambulance:
```bash
curl "http://localhost:8000/api/ambulances/AMB-SG-001"
```

- Open UI:
  - `http://localhost:8000/` (index)
  - `http://localhost:8000/schedule`
  - `http://localhost:8000/calendar`

- **Base URL**: Replace `localhost:8000` if your server runs on a different host/port (env `PORT`, default 8000).

- **Formats**:
  - Dates: `YYYY-MM-DD` preferred
  - Times: `HH:MM` 24-hour

- **Persistence**:
  - Only `/api/book` persists bookings. `/api/price` does not.

- **Filtering**:
  - `feature` filter on `/api/ambulances` is applied in memory after fetch.


