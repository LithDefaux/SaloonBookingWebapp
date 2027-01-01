"""The test site's ready-made logins and sample bookings. Only used when TEST_MODE=1.

The logins are public knowledge, so a test site gets its own database, which a
real site refuses to open, and only runs under a localhost address."""

from datetime import timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from ..services.bookings import repository as bookings_table
from ..services.bookings import service as bookings
from ..services.catalog import service as catalog
from ..services.identity import service as identity
from ..services.scheduling import service as scheduling
from ..services.settings.service import get_settings, save_settings
from ..shared import clock
from ..shared.db import write_tx
from . import inbox

PASSWORD = "salon-test-login"
CUSTOMER = {"name": "Test Customer", "email": "customer@test.example", "phone": "0700 000 000"}
ACCOUNTS = [
    ("Customer", CUSTOMER["email"]),
    ("Hair stylist", "hair@salon.example"),
    ("Massage therapist", "massage@salon.example"),
    ("Nail technician", "nails@salon.example"),
    ("Admin", "admin@test.example"),
]

def check_address(base_url):
    if urlsplit(base_url).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("TEST_MODE has publicly known logins, so BASE_URL must be a localhost address.")


def fill(con, hash_password):
    """Add the logins and sample bookings to a freshly seeded database."""
    hashed, now = hash_password(PASSWORD), clock.now()
    with write_tx(con):
        con.execute(inbox.SCHEMA)
        if get_settings(con).get("test_site"):
            return
        save_settings(con, {"test_site": True})
        con.execute("UPDATE users SET password_hash = ? WHERE role = 'staff'", (hashed,))
        identity.add_user(con, "Test Admin", "admin@test.example", "admin", password_hash=hashed)
        customer_id = identity.add_user(
            con, CUSTOMER["name"], CUSTOMER["email"], "customer", phone=CUSTOMER["phone"], password_hash=hashed)
        # One finished visit per specialist, still waiting to be marked completed or no-show.
        for activity in catalog.list_activities(con):
            _past_booking(con, catalog.list_services(con, activity["id"])[0], customer_id, now)
    # One appointment far enough ahead to be moved or cancelled, one too close for that.
    settings = get_settings(con)
    cutoff = now + timedelta(hours=settings["cancellation_cutoff_hours"])
    service = catalog.get_service(con, 1)
    later = [start for start in scheduling.next_free(con, settings, service, 4) if start > cutoff]
    _book(con, service, later[-1:], customer_id)
    for service_id in (3, 5, 1):
        service = catalog.get_service(con, service_id)
        soon = [start for start in scheduling.next_free(con, settings, service) if start < cutoff]
        if _book(con, service, soon, customer_id):
            break


def _book(con, service, starts, customer_id):
    for start in starts:
        bookings.create(con, service["id"], start, {**CUSTOMER, "notes": "Sample booking"}, customer_id)
    return bool(starts)


def _past_booking(con, service, customer_id, now):
    settings = get_settings(con)
    day = now.astimezone(ZoneInfo(settings["timezone"])).date()
    for offset in range(1, 15):
        windows = scheduling.working_windows(con, settings, service["specialist_id"], day - timedelta(days=offset))
        if windows:
            start = windows[0][0]
            end = start + timedelta(minutes=service["duration_minutes"])
            bookings_table.add_booking(
                con, service_id=service["id"], staff_id=service["specialist_id"], customer_id=customer_id,
                customer_name=CUSTOMER["name"], customer_email=CUSTOMER["email"], customer_phone=CUSTOMER["phone"],
                start_at=clock.iso(start), end_at=clock.iso(end),
                blocked_until=clock.iso(end + timedelta(minutes=service["buffer_minutes"])), status="confirmed",
                price_cents=service["price_cents"], notes="Sample booking",
                created_at=clock.iso(start - timedelta(days=3)),
            )
            return
