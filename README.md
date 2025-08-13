## Ambulance Pricing + DB

This app provides a deterministic ambulance pricing calculator with a small Flask server and a database-backed fleet and bookings store.

### Requirements

- Python 3.10+
- A database:
  - MySQL 8+ (recommended for production), or
  - SQLite (default fallback for local testing)
  
Note: If your MySQL user uses `caching_sha2_password` (default in MySQL 8), you must have the `cryptography` package installed. It's included in `requirements.txt`.

### Setup

1) Create and activate a virtualenv

```bash
python3 -m venv venv
source venv/bin/activate
```

2) Install dependencies

```bash
pip install -r requirements.txt
```

3) Configure environment variables in a `.env` file (example for MySQL)

```ini
OPENAI_API_KEY=sk-xxxxx
DB_CONNECTION=mysql
DB_HOST=127.0.0.1
DB_PORT=3306
DB_DATABASE=ambulance
DB_USERNAME=admin
DB_PASSWORD=Admin@123
```

For local testing without MySQL, you can omit the `DB_*` values and it will use SQLite file `ambulance.db` by default.

### Database: migrate and seed

The CLI script `manage.py` helps create tables and seed default fleet data.

```bash
# Create tables
python manage.py migrate

# Seed fleet (idempotent; only if empty)
python manage.py seed

# Or do both at once
python manage.py migrate-seed

# Check status
python manage.py status
```

The seed populates the `ambulances` table with a default Singapore fleet.

### Run the server

```bash
python server.py
# Server listens on http://0.0.0.0:8000
```

Open the app in a browser:

```
http://localhost:8000/
```

### API endpoints

- `GET /api/ambulances` — list ambulances.
  - Optional filters via query params: `location`, `type`, `feature`.
- `POST /api/price` — compute a deterministic quote and persist the booking.
  - Response includes `booking_id` when DB save succeeds.
- `GET /api/bookings` — list recent bookings (debug/admin).

### Notes

- If MySQL is configured, the app attempts to create the database automatically if it does not exist (requires privileges). If this fails, create the database manually.
- In case of DB errors, the server will still return pricing results and include a note like `DB save failed: ...` in the JSON response.

Troubleshooting:
- Auth plugin errors (e.g., caching_sha2_password): ensure `cryptography` is installed (it is in requirements). Reinstall deps and try again.
- Special characters in password: supported via safe URL construction; no manual escaping needed.
- To force SQLite locally, set `DB_CONNECTION=sqlite` or set `DATABASE_URL=sqlite:///ambulance.db` in `.env`.


