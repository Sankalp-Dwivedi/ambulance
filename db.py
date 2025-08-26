from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import JSON, DateTime, Float, Integer, String, Text, create_engine, func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


def _build_database_url() -> str:
    """Construct the SQLAlchemy database URL from environment variables.

    Supported:
    - MySQL via PyMySQL when DB_CONNECTION=mysql
    - Fallback to SQLite file if not configured
    """
    connection = (os.getenv("DB_CONNECTION", "sqlite") or "sqlite").strip().lower()
    if connection == "mysql":
        username = os.getenv("DB_USERNAME", "root")
        password = os.getenv("DB_PASSWORD", "")
        host = os.getenv("DB_HOST", "127.0.0.1")
        port = int(os.getenv("DB_PORT", "3306") or 3306)
        database = os.getenv("DB_DATABASE", "ambulance")

        # Build URL objects to ensure credentials are properly escaped (e.g., '@' in password)
        admin_url = URL.create(
            drivername="mysql+pymysql",
            username=username,
            password=password,
            host=host,
            port=port,
            database="mysql",
            query={"charset": "utf8mb4"},
        )
        target_url = URL.create(
            drivername="mysql+pymysql",
            username=username,
            password=password,
            host=host,
            port=port,
            database=database,
            query={"charset": "utf8mb4"},
        )

        # Best-effort: ensure database exists (requires privileges)
        try:
            admin_engine = create_engine(admin_url, future=True, pool_pre_ping=True)
            with admin_engine.connect() as conn:
                conn.execute(text(
                    f"CREATE DATABASE IF NOT EXISTS `{database}` "
                    "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                ))
                conn.commit()
            admin_engine.dispose()
        except Exception:
            # Non-fatal: if we cannot ensure it, the subsequent connection may fail and will bubble up
            pass

        return target_url

    # Default: local SQLite file to keep dev experience simple
    return os.getenv("DATABASE_URL", "sqlite:///ambulance.db")


# Engine and base
ENGINE = create_engine(_build_database_url(), echo=False, future=True, pool_pre_ping=True)


class Base(DeclarativeBase):
    pass


class Ambulance(Base):
    __tablename__ = "ambulances"

    # Fleet identifier, e.g. AMB-SG-001
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    location: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    # Array of feature strings (stored as JSON)
    features: Mapped[Any] = mapped_column(JSON, nullable=False)
    # Base/home postal code for the ambulance (for dispatch distance heuristics)
    base_postal: Mapped[str | None] = mapped_column(String(16), nullable=True, default=None)
    # GPS coordinates for precise distance calculations
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)


class Booking(Base):
    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    request_json: Mapped[Any] = mapped_column(JSON, nullable=False)
    quote_json: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    quote_total: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Optional fields for integrations and full addresses (non-required)
    call_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    full_pickup_address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    full_dropoff_address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


DEFAULT_AMBULANCE_FLEET: List[Dict[str, Any]] = [
    # Central (anchor postal 179097) - Marina Bay area
    {"id": "AMB-SG-001", "location": "Central Singapore", "type": "small", "features": ["basic_support"], "base_postal": "179097", "latitude": 1.2966, "longitude": 103.8764},
    {"id": "AMB-SG-002", "location": "Central Singapore", "type": "oxygen_support", "features": ["oxygen_supply", "basic_support"], "base_postal": "179097", "latitude": 1.2800, "longitude": 103.8500},
    {"id": "AMB-SG-003", "location": "Central Singapore", "type": "pregnancy_support", "features": ["maternity_support", "basic_support"], "base_postal": "179097", "latitude": 1.3048, "longitude": 103.8318},

    # North (anchor postal 760106) - Yishun area
    {"id": "AMB-SG-004", "location": "North Singapore", "type": "oxygen_support", "features": ["oxygen_supply", "basic_support"], "base_postal": "760106", "latitude": 1.4304, "longitude": 103.8354},
    {"id": "AMB-SG-005", "location": "North Singapore", "type": "oxygen_support", "features": ["oxygen_supply", "basic_support"], "base_postal": "760106", "latitude": 1.4200, "longitude": 103.8400},
    {"id": "AMB-SG-006", "location": "North Singapore", "type": "psychiatric_support", "features": ["psychiatric_case_ready", "basic_support"], "base_postal": "760106", "latitude": 1.4400, "longitude": 103.8300},

    # East (anchor postal 529510) - Bedok area
    {"id": "AMB-SG-007", "location": "East Singapore", "type": "pregnancy_support", "features": ["maternity_support", "basic_support"], "base_postal": "529510", "latitude": 1.3236, "longitude": 103.9273},
    {"id": "AMB-SG-008", "location": "East Singapore", "type": "psychiatric_support", "features": ["psychiatric_case_ready", "basic_support"], "base_postal": "529510", "latitude": 1.3300, "longitude": 103.9200},
    {"id": "AMB-SG-009", "location": "East Singapore", "type": "oxygen_support", "features": ["oxygen_supply", "basic_support"], "base_postal": "529510", "latitude": 1.3150, "longitude": 103.9350},

    # West (anchor postal 640123) - Jurong area
    {"id": "AMB-SG-010", "location": "West Singapore", "type": "oxygen_support", "features": ["oxygen_supply", "basic_support"], "base_postal": "640123", "latitude": 1.3329, "longitude": 103.7436},
    {"id": "AMB-SG-011", "location": "West Singapore", "type": "small", "features": ["basic_support"], "base_postal": "640123", "latitude": 1.3400, "longitude": 103.7300},
    {"id": "AMB-SG-012", "location": "West Singapore", "type": "oxygen_support", "features": ["oxygen_supply", "basic_support"], "base_postal": "640123", "latitude": 1.3250, "longitude": 103.7500},
]


# Approximate coordinates for anchor Singapore postal codes used in our seed data
SINGAPORE_POSTAL_TO_LATLON: Dict[str, tuple[float, float]] = {
    # Central Singapore (Clarke Quay / Downtown Core vicinity)
    "179097": (1.2906, 103.8465),
    # North Singapore (Yishun vicinity)
    "760106": (1.4295, 103.8350),
    # East Singapore (Tampines vicinity)
    "529510": (1.3536, 103.9455),
    # West Singapore (Jurong West vicinity)
    "640123": (1.3476, 103.6980),
}


def init_db_and_seed() -> None:
    """Create tables and seed the `ambulances` table if empty."""
    Base.metadata.create_all(ENGINE)

    with Session(ENGINE) as session:
        # --- Best-effort migrations for new Booking optional columns ---
        try:
            session.execute(text("ALTER TABLE bookings ADD COLUMN call_id VARCHAR(128)"))
            session.commit()
        except Exception:
            session.rollback()
        try:
            session.execute(text("ALTER TABLE bookings ADD COLUMN full_pickup_address TEXT"))
            session.commit()
        except Exception:
            session.rollback()
        try:
            session.execute(text("ALTER TABLE bookings ADD COLUMN full_dropoff_address TEXT"))
            session.commit()
        except Exception:
            session.rollback()

        # Best-effort migration: ensure base_postal column exists
        try:
            session.execute(text("ALTER TABLE ambulances ADD COLUMN base_postal VARCHAR(16)"))
            session.commit()
        except Exception:
            session.rollback()
            # Column likely already exists; ignore
            
        # Best-effort migration: ensure latitude/longitude columns exist
        try:
            session.execute(text("ALTER TABLE ambulances ADD COLUMN latitude FLOAT"))
            session.execute(text("ALTER TABLE ambulances ADD COLUMN longitude FLOAT"))
            session.commit()
        except Exception:
            session.rollback()
            # Columns likely already exist; ignore

        existing_count = session.scalar(select(func.count()).select_from(Ambulance)) or 0
        if existing_count == 0:
            session.add_all([Ambulance(**row) for row in DEFAULT_AMBULANCE_FLEET])
            session.commit()
        else:
            # Backfill base_postal for existing rows based on location if missing
            default_by_location = {
                "Central Singapore": "179097",
                "North Singapore": "760106",
                "East Singapore": "529510",
                "West Singapore": "640123",
            }
            try:
                for loc, postal in default_by_location.items():
                    session.execute(
                        text(
                            "UPDATE ambulances SET base_postal = :postal "
                            "WHERE (base_postal IS NULL OR base_postal = '') AND location = :loc"
                        ),
                        {"postal": postal, "loc": loc},
                    )
                session.commit()
            except Exception:
                session.rollback()

        # Backfill latitude/longitude using known coordinates for base_postal
        try:
            for postal, coords in SINGAPORE_POSTAL_TO_LATLON.items():
                lat, lon = coords
                session.execute(
                    text(
                        "UPDATE ambulances "
                        "SET latitude = :lat, longitude = :lon "
                        "WHERE base_postal = :postal AND (latitude IS NULL OR longitude IS NULL)"
                    ),
                    {"lat": float(lat), "lon": float(lon), "postal": postal},
                )
            session.commit()
        except Exception:
            session.rollback()


def fetch_ambulances(location: Optional[str] = None, type_: Optional[str] = None, feature: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return ambulances with optional filters for location, type, and a required feature."""
    with Session(ENGINE) as session:
        stmt = select(Ambulance)
        if location:
            stmt = stmt.where(Ambulance.location == location)
        if type_:
            stmt = stmt.where(Ambulance.type == type_)
        rows = session.execute(stmt).scalars().all()

        # Optional feature filtering performed in-memory for portability across DBs
        if feature:
            rows = [r for r in rows if isinstance(r.features, list) and feature in r.features]

        return [
            {
                "id": r.id,
                "location": r.location,
                "type": r.type,
                "features": r.features,
                "base_postal": getattr(r, "base_postal", None),
                "latitude": getattr(r, "latitude", None),
                "longitude": getattr(r, "longitude", None),
            }
            for r in rows
        ]


def create_booking(request_payload: Dict[str, Any], quote_payload: Optional[Dict[str, Any]] = None) -> int:
    """Persist a booking request (and optional quote) and return the booking ID."""
    with Session(ENGINE) as session:
        total = None
        if quote_payload and isinstance(quote_payload.get("total"), (int, float)):
            total = int(quote_payload["total"])  # store as integer for simplicity
        # Extract optional integration and address fields from request payload (non-fatal if missing)
        def _clean_str(value: Any, limit: int | None = None) -> Optional[str]:
            if value is None:
                return None
            try:
                s = str(value).strip()
            except Exception:
                return None
            if not s:
                return None
            if limit is not None:
                return s[:limit]
            return s

        booking = Booking(
            request_json=request_payload,
            quote_json=quote_payload,
            quote_total=total,
            call_id=_clean_str((request_payload or {}).get("call_id"), limit=128),
            full_pickup_address=_clean_str((request_payload or {}).get("full_pickup_address")),
            full_dropoff_address=_clean_str((request_payload or {}).get("full_dropoff_address")),
        )
        session.add(booking)
        session.commit()
        session.refresh(booking)
        return int(booking.id)


def list_bookings(limit: int = 50) -> List[Dict[str, Any]]:
    """Return recent bookings for inspection (most recent first)."""
    with Session(ENGINE) as session:
        stmt = select(Booking).order_by(Booking.id.desc()).limit(limit)
        rows = session.execute(stmt).scalars().all()
        return [
            {
                "id": r.id,
                "created_at": r.created_at.isoformat(),
                "quote_total": r.quote_total,
                "request_json": r.request_json,
                "quote_json": r.quote_json,
                "call_id": getattr(r, "call_id", None),
                "full_pickup_address": getattr(r, "full_pickup_address", None),
                "full_dropoff_address": getattr(r, "full_dropoff_address", None),
            }
            for r in rows
        ]


def list_bookings_for_date(date_str: str) -> List[Dict[str, Any]]:
    """Return bookings whose request_json.date_of_booking matches the given date.

    The date comparison is string-equality on normalized YYYY-MM-DD.
    This implementation filters in Python for cross-database portability.
    """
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

    target = _normalize_date(date_str)
    if not target:
        return []

    with Session(ENGINE) as session:
        # Load all rows for simplicity and filter in Python
        rows = session.execute(select(Booking)).scalars().all()
        out: List[Dict[str, Any]] = []
        for r in rows:
            req = r.request_json if isinstance(r.request_json, dict) else {}
            date_val = _normalize_date(req.get("date_of_booking"))
            # Only count confirmed bookings (booked == True).
            # Backwards-compatibility: if the 'booked' flag is missing (older rows
            # saved before we introduced explicit confirmation), treat as booked.
            bflag = (req or {}).get("booked")
            is_confirmed = True if bflag is None else bool(bflag)
            if date_val == target and is_confirmed:
                out.append({
                    "id": r.id,
                    "created_at": r.created_at.isoformat(),
                    "quote_total": r.quote_total,
                    "request_json": req,
                    "quote_json": r.quote_json,
                    "call_id": getattr(r, "call_id", None),
                    "full_pickup_address": getattr(r, "full_pickup_address", None),
                    "full_dropoff_address": getattr(r, "full_dropoff_address", None),
                })
        # Sort by requested time if available, otherwise by id
        def _sort_key(item: Dict[str, Any]):
            t = (item.get("request_json") or {}).get("time_of_booking") or "23:59"
            try:
                tt = datetime.strptime(t, "%H:%M").time()
            except Exception:
                tt = datetime.strptime("23:59", "%H:%M").time()
            return (tt, item.get("id", 0))
        out.sort(key=_sort_key)
        return out



def delete_booking(booking_id: int) -> bool:
    """Delete a booking by id. Returns True if a row was deleted."""
    try:
        bid = int(booking_id)
    except Exception:
        return False
    with Session(ENGINE) as session:
        obj = session.get(Booking, bid)
        if obj is None:
            return False
        try:
            session.delete(obj)
            session.commit()
            return True
        except Exception:
            session.rollback()
            return False


def get_booking_by_id(booking_id: int) -> Optional[Dict[str, Any]]:
    """Return a single booking row by id as a dict, or None if not found."""
    try:
        bid = int(booking_id)
    except Exception:
        return None
    with Session(ENGINE) as session:
        obj = session.get(Booking, bid)
        if obj is None:
            return None
        return {
            "id": obj.id,
            "created_at": obj.created_at.isoformat(),
            "quote_total": obj.quote_total,
            "request_json": obj.request_json if isinstance(obj.request_json, dict) else {},
            "quote_json": obj.quote_json,
            "call_id": getattr(obj, "call_id", None),
            "full_pickup_address": getattr(obj, "full_pickup_address", None),
            "full_dropoff_address": getattr(obj, "full_dropoff_address", None),
        }


def update_booking_request_fields(booking_id: int, changes: Dict[str, Any]) -> bool:
    """Shallow-merge top-level fields into request_json for a booking.

    - For the nested key `additional_requirements`, performs a dict merge if both
      existing and changes contain a dict.
    Returns True on success, False otherwise.
    """
    try:
        bid = int(booking_id)
    except Exception:
        return False
    with Session(ENGINE) as session:
        obj = session.get(Booking, bid)
        if obj is None:
            return False
        try:
            current = obj.request_json if isinstance(obj.request_json, dict) else {}
            new_req = dict(current)
            for k, v in (changes or {}).items():
                if k == "additional_requirements" and isinstance(v, dict):
                    base = new_req.get("additional_requirements") or {}
                    if isinstance(base, dict):
                        base = dict(base)
                        base.update(v)
                        new_req["additional_requirements"] = base
                    else:
                        new_req["additional_requirements"] = v
                else:
                    new_req[k] = v
            obj.request_json = new_req
            session.add(obj)
            session.commit()
            return True
        except Exception:
            session.rollback()
            return False
