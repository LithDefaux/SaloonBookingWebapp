"""The test site: ready-made logins, sample bookings and an inbox page that
takes the place of real email. Only used when TEST_MODE=1.

The logins are public knowledge, so a test site gets its own database, which a
real site refuses to open, and only runs under a localhost address."""

from datetime import timedelta
from urllib.parse import urlsplit

from flask import Blueprint, g, render_template

from . import bookings, clock, scheduling
from .db import get_settings, save_settings, write_tx

bp = Blueprint("testsite", __name__)

PASSWORD = "salon-test-login"
CUSTOMER = {"name": "Test Customer", "email": "customer@test.example", "phone": "0700 000 000"}
ACCOUNTS = [
    ("Customer", CUSTOMER["email"]),
    ("Hair stylist", "hair@salon.example"),
    ("Massage therapist", "massage@salon.example"),
    ("Nail technician", "nails@salon.example"),
    ("Admin", "admin@test.example"),
]
EMAILS_SQL = """
CREATE TABLE IF NOT EXISTS test_emails (
    id INTEGER PRIMARY KEY,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    sent_at TEXT NOT NULL
)
"""


def check_address(base_url):
    if urlsplit(base_url).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("TEST_MODE has publicly known logins, so BASE_URL must be a localhost address.")


def fill(con, hash_password):
    """Add the logins and sample bookings to a freshly seeded database."""
    hashed, now = hash_password(PASSWORD), clock.now()
    with write_tx(con):
        con.execute(EMAILS_SQL)
        if get_settings(con).get("test_site"):
            return
        save_settings(con, {"test_site": True})
        con.execute("UPDATE users SET password_hash = ? WHERE role = 'staff'", (hashed,))
        con.executemany(
            "INSERT INTO users (name, email, phone, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            [("Test Admin", "admin@test.example", "", hashed, "admin", clock.iso(now)),
             (*CUSTOMER.values(), hashed, "customer", clock.iso(now))],
        )
        customer_id = con.execute("SELECT id FROM users WHERE email = ?", (CUSTOMER["email"],)).fetchone()["id"]
        # One finished visit per specialist, still waiting to be marked completed or no-show.
        for service in con.execute(f"{bookings.SERVICE_SQL} GROUP BY a.id ORDER BY a.id").fetchall():
            _past_booking(con, service, customer_id, now)
    # One appointment far enough ahead to be moved or cancelled, one too close for that.
    settings = get_settings(con)
    cutoff = now + timedelta(hours=settings["cancellation_cutoff_hours"])
    service = bookings.get_service(con, 1)
    later = [start for start in scheduling.next_free(con, settings, service, 4) if start > cutoff]
    _book(con, service, later[-1:], customer_id)
    for service_id in (3, 5, 1):
        service = bookings.get_service(con, service_id)
        soon = [start for start in scheduling.next_free(con, settings, service) if start < cutoff]
        if _book(con, service, soon, customer_id):
            break


def _book(con, service, starts, customer_id):
    for start in starts:
        bookings.create(con, service["id"], start, {**CUSTOMER, "notes": "Sample booking"}, customer_id)
    return bool(starts)


def _past_booking(con, service, customer_id, now):
    settings = get_settings(con)
    day = now.astimezone(scheduling.ZoneInfo(settings["timezone"])).date()
    for offset in range(1, 15):
        windows = scheduling.working_windows(con, settings, service["specialist_id"], day - timedelta(days=offset))
        if windows:
            start = windows[0][0]
            end = start + timedelta(minutes=service["duration_minutes"])
            con.execute(
                "INSERT INTO bookings (service_id, staff_id, customer_id, customer_name, customer_email,"
                " customer_phone, start_at, end_at, blocked_until, status, price_cents, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', ?, 'Sample booking', ?)",
                (service["id"], service["specialist_id"], customer_id, *CUSTOMER.values(), clock.iso(start),
                 clock.iso(end), clock.iso(end + timedelta(minutes=service["buffer_minutes"])),
                 service["price_cents"], clock.iso(start - timedelta(days=3))),
            )
            return


def keep_email(to, subject, body):
    g.db.execute("INSERT INTO test_emails (recipient, subject, body, sent_at) VALUES (?, ?, ?, ?)",
                 (to, subject, body, clock.iso(clock.now())))


@bp.get("/test/inbox")
def inbox():
    emails = g.db.execute("SELECT * FROM test_emails ORDER BY id DESC LIMIT 100").fetchall()
    return render_template("test_inbox.html", emails=emails)
