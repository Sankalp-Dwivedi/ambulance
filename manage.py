from __future__ import annotations

import argparse
import os
from typing import Any

from dotenv import load_dotenv

# Load .env first so DB settings are available to db module on import
load_dotenv()

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from db import (
    Base,
    ENGINE,
    Ambulance,
    Booking,
    init_db_and_seed,
)


def cmd_migrate() -> None:
    Base.metadata.create_all(ENGINE)
    print("Migration complete: tables ensured.")


def cmd_seed() -> None:
    init_db_and_seed()
    print("Seeding complete: ambulances table populated (if empty).")


def cmd_migrate_and_seed() -> None:
    init_db_and_seed()
    print("Migration + seeding complete.")


def cmd_drop() -> None:
    Base.metadata.drop_all(ENGINE)
    print("All tables dropped.")


def cmd_reset() -> None:
    Base.metadata.drop_all(ENGINE)
    init_db_and_seed()
    print("Database reset complete (dropped, migrated, seeded).")


def cmd_status() -> None:
    with Session(ENGINE) as session:
        amb_count = session.scalar(select(func.count()).select_from(Ambulance)) or 0
        booking_count = session.scalar(select(func.count()).select_from(Booking)) or 0
        print({
            "database_url": str(ENGINE.url),
            "tables": [t.name for t in Base.metadata.sorted_tables],
            "ambulances": int(amb_count),
            "bookings": int(booking_count),
        })


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Ambulance DB management CLI")
    parser.add_argument(
        "command",
        choices=[
            "migrate",
            "seed",
            "migrate-seed",
            "drop",
            "reset",
            "status",
        ],
        help="Operation to execute",
    )
    args = parser.parse_args(argv)

    cmd = args.command
    if cmd == "migrate":
        cmd_migrate()
    elif cmd == "seed":
        cmd_seed()
    elif cmd == "migrate-seed":
        cmd_migrate_and_seed()
    elif cmd == "drop":
        cmd_drop()
    elif cmd == "reset":
        cmd_reset()
    elif cmd == "status":
        cmd_status()
    else:
        parser.error(f"Unknown command: {cmd}")


if __name__ == "__main__":
    main()


