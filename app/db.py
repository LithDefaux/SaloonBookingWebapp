"""SQLite connection, schema, settings and seed data."""

import json
import os
import sqlite3
from contextlib import contextmanager

from . import clock

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    phone TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL DEFAULT '',   -- empty: cannot log in until an admin sets a password
    role TEXT NOT NULL CHECK (role IN ('customer', 'staff', 'admin')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    specialist_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY,
    activity_id INTEGER NOT NULL REFERENCES activities(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
    buffer_minutes INTEGER NOT NULL DEFAULT 0 CHECK (buffer_minutes >= 0),
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    price_is_placeholder INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS availability_rules (
    id INTEGER PRIMARY KEY,
    staff_id INTEGER NOT NULL REFERENCES users(id),
    day_of_week INTEGER NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    CHECK (start_time < end_time)
);
CREATE INDEX IF NOT EXISTS ix_rules_staff ON availability_rules (staff_id, day_of_week);
CREATE TABLE IF NOT EXISTS time_off (
    id INTEGER PRIMARY KEY,
    staff_id INTEGER REFERENCES users(id),    -- NULL: whole-salon holiday
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    CHECK (start_at < end_at)
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    service_id INTEGER NOT NULL REFERENCES services(id),
    staff_id INTEGER NOT NULL REFERENCES users(id),
    customer_id INTEGER REFERENCES users(id), -- NULL: guest
    customer_name TEXT NOT NULL,
    customer_email TEXT NOT NULL,
    customer_phone TEXT NOT NULL DEFAULT '',
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    blocked_until TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'confirmed', 'cancelled', 'completed', 'no_show')),
    price_cents INTEGER NOT NULL,             -- price at the time of booking
    notes TEXT NOT NULL DEFAULT '',
    manage_token_hash TEXT UNIQUE,
    created_at TEXT NOT NULL,
    CHECK (start_at < end_at AND end_at <= blocked_until)
);
CREATE INDEX IF NOT EXISTS ix_bookings_staff ON bookings (staff_id, start_at);
CREATE INDEX IF NOT EXISTS ix_bookings_customer ON bookings (customer_id, start_at);
CREATE TABLE IF NOT EXISTS business_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rate_events (
    bucket TEXT NOT NULL,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rate ON rate_events (bucket, at);
"""

# Everything below is starting data. After the first start it lives in the
# database and is edited in the admin area.
DEFAULT_SETTINGS = {
    "salon_name": "Salon Linden",
    "timezone": "Europe/Bucharest",
    "currency": "RON",
    "business_hours": [["09:00", "20:00"]] * 6 + [None],  # Monday to Sunday
    "cancellation_cutoff_hours": 24,
    "auto_confirm": True,
    "slot_step_minutes": 15,
    "booking_horizon_days": 60,
}

SEED = [
    {
        "activity": "Hair styling", "specialist": "Hair stylist", "email": "hair@salon.example",
        "days": [1, 2, 3, 4, 5], "hours": [("09:00", "13:00"), ("14:00", "18:00")],
        "services": [
            ("Haircut and styling", "Wash, cut and blow-dry.", 45, 10, 12000),
            ("Hair coloring", "Full color, rinse and finish.", 120, 15, 35000),
        ],
    },
    {
        "activity": "Massage", "specialist": "Massage therapist", "email": "massage@salon.example",
        "days": [0, 1, 2, 3, 4], "hours": [("12:00", "16:00"), ("16:30", "20:00")],
        "services": [
            ("Relaxation massage", "Slow, full-body massage.", 60, 15, 18000),
            ("Back and neck massage", "Focused work on back, neck and shoulders.", 30, 15, 10000),
        ],
    },
    {
        "activity": "Nail care", "specialist": "Nail technician", "email": "nails@salon.example",
        "days": [0, 2, 4, 5], "hours": [("10:00", "14:00"), ("14:30", "18:00")],
        "services": [
            ("Manicure", "Shape, cuticle care and polish.", 45, 10, 9000),
            ("Pedicure", "Soak, shape, foot care and polish.", 60, 10, 13000),
        ],
    },
]


def connect(path):
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 10000")
    con.execute("PRAGMA synchronous = NORMAL")
    return con


@contextmanager
def write_tx(con):
    """Take SQLite's single write lock up front, so that every check inside
    the block still holds when the block writes."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def get_settings(con):
    settings = dict(DEFAULT_SETTINGS)
    for row in con.execute("SELECT key, value FROM business_settings"):
        settings[row["key"]] = json.loads(row["value"])
    return settings


def save_settings(con, values):
    con.executemany(
        "INSERT INTO business_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        [(key, json.dumps(value)) for key, value in values.items()],
    )


def initialise(path, hash_password, fill_test_site=None):
    """Create the schema, seed an empty database and make sure an admin exists.
    Safe to run on every start. A test site has its own database, filled by
    fill_test_site; real and test sites refuse to open each other's."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    con = connect(path)
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA)
    with write_tx(con):
        if not con.execute("SELECT 1 FROM business_settings").fetchone():
            save_settings(con, DEFAULT_SETTINGS)
            _seed(con)
        elif bool(get_settings(con).get("test_site")) != bool(fill_test_site):
            raise SystemExit(f"{path} belongs to a {'real' if fill_test_site else 'test'} site. Use another DATABASE_PATH.")
        if not fill_test_site:
            _bootstrap_admin(con, hash_password)
    if fill_test_site:
        fill_test_site(con, hash_password)
    con.close()


def _seed(con):
    now = clock.iso(clock.now())
    for item in SEED:
        staff_id = con.execute(
            "INSERT INTO users (name, email, role, created_at) VALUES (?, ?, 'staff', ?)",
            (item["specialist"], item["email"], now),
        ).lastrowid
        activity_id = con.execute(
            "INSERT INTO activities (name, specialist_id) VALUES (?, ?)", (item["activity"], staff_id)
        ).lastrowid
        con.executemany(
            "INSERT INTO services (activity_id, name, description, duration_minutes, buffer_minutes,"
            " price_cents, price_is_placeholder) VALUES (?, ?, ?, ?, ?, ?, 1)",
            [(activity_id, *service) for service in item["services"]],
        )
        con.executemany(
            "INSERT INTO availability_rules (staff_id, day_of_week, start_time, end_time) VALUES (?, ?, ?, ?)",
            [(staff_id, day, start, end) for day in item["days"] for start, end in item["hours"]],
        )


def _bootstrap_admin(con, hash_password):
    if con.execute("SELECT 1 FROM users WHERE role = 'admin'").fetchone():
        return
    email = os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "").strip().lower()
    password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD", "")
    if not email or not password:
        print("No admin exists. Set BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD, then restart.", flush=True)
        return
    if len(password) < 10:
        raise SystemExit("BOOTSTRAP_ADMIN_PASSWORD must have at least 10 characters.")
    if con.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        raise SystemExit("BOOTSTRAP_ADMIN_EMAIL already belongs to a customer or staff account. Use another address.")
    con.execute(
        "INSERT INTO users (name, email, password_hash, role, created_at) VALUES ('Admin', ?, ?, 'admin', ?)",
        (email, hash_password(password), clock.iso(clock.now())),
    )
