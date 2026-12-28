"""Creating, moving and cancelling bookings, and the rules around them."""

import hashlib
import secrets
from datetime import timedelta
from zoneinfo import ZoneInfo

from . import clock, scheduling
from .db import get_settings, write_tx

SERVICE_SQL = (
    "SELECT s.*, a.name AS activity_name, a.specialist_id, u.name AS specialist_name FROM services s"
    " JOIN activities a ON a.id = s.activity_id JOIN users u ON u.id = a.specialist_id"
)
BOOKABLE = " s.is_active AND a.is_active AND u.is_active"
BOOKING_SQL = (
    "SELECT b.*, s.name AS service_name, s.activity_id, u.name AS staff_name FROM bookings b"
    " JOIN services s ON s.id = b.service_id JOIN users u ON u.id = b.staff_id"
)


class BookingError(Exception):
    """Carries a message that is safe to show, and the HTTP status to use."""

    def __init__(self, message, status=409):
        super().__init__(message)
        self.message = message
        self.status = status


class AffectedBookings(Exception):
    def __init__(self, bookings):
        super().__init__("Existing bookings are in the way")
        self.bookings = bookings


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def get_service(con, service_id):
    return con.execute(f"{SERVICE_SQL} WHERE s.id = ? AND {BOOKABLE}", (service_id,)).fetchone()


def get_booking(con, booking_id):
    return con.execute(f"{BOOKING_SQL} WHERE b.id = ?", (booking_id,)).fetchone()


def _claim_time(con, service, start, customer_id, booking_id=0):
    """Check that a start time can be taken and work out its times. Must run
    inside write_tx, together with the write that uses the result."""
    settings = get_settings(con)
    end = start + timedelta(minutes=service["duration_minutes"])
    blocked_until = end + timedelta(minutes=service["buffer_minutes"])
    start_at, end_at, blocked_at = clock.iso(start), clock.iso(end), clock.iso(blocked_until)

    clash = con.execute(
        f"SELECT 1 FROM bookings WHERE staff_id = ? AND status IN {scheduling.ACTIVE}"
        " AND start_at < ? AND blocked_until > ? AND id <> ?",
        (service["specialist_id"], blocked_at, start_at, booking_id),
    ).fetchone()
    if clash:
        raise BookingError("Someone just took that time. Here are the times that are still free.")

    day = start.astimezone(ZoneInfo(settings["timezone"])).date()
    _, free = scheduling.day_slots(con, settings, service, day, exclude_booking=booking_id)
    if start not in free:
        raise BookingError("That time can't be booked. Here are the times that are free.")

    if customer_id is not None and con.execute(
        f"SELECT 1 FROM bookings WHERE customer_id = ? AND status IN {scheduling.ACTIVE}"
        " AND start_at < ? AND end_at > ? AND id <> ?",
        (customer_id, end_at, start_at, booking_id),
    ).fetchone():
        raise BookingError("You already have another appointment at that time. Pick a time that doesn't overlap it.")
    return settings, start_at, end_at, blocked_at


def create(con, service_id, start, contact, customer_id):
    """Book a time. Returns (booking id, guest token or None)."""
    token = secrets.token_urlsafe(32) if customer_id is None else None
    with write_tx(con):
        service = get_service(con, service_id)
        if not service:
            raise BookingError("That service isn't available.", 404)
        settings, start_at, end_at, blocked_at = _claim_time(con, service, start, customer_id)
        booking_id = con.execute(
            "INSERT INTO bookings (service_id, staff_id, customer_id, customer_name, customer_email,"
            " customer_phone, start_at, end_at, blocked_until, status, price_cents, notes, manage_token_hash,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                service["id"], service["specialist_id"], customer_id, contact["name"], contact["email"],
                contact["phone"], start_at, end_at, blocked_at,
                "confirmed" if settings["auto_confirm"] else "pending", service["price_cents"],
                contact["notes"], hash_token(token) if token else None, clock.iso(clock.now()),
            ),
        ).lastrowid
    return booking_id, token


def change_problem(booking, settings, privileged):
    """Why this booking can't be moved or cancelled now, or None if it can."""
    if booking["status"] not in ("pending", "confirmed"):
        return "This booking is no longer active."
    now = clock.now()
    start = clock.parse(booking["start_at"])
    if clock.parse(booking["end_at"]) <= now:
        return "This appointment is already over."
    if privileged:
        return None
    if start <= now:
        return "This appointment has already started."
    cutoff = settings["cancellation_cutoff_hours"]
    if start - now < timedelta(hours=cutoff):
        return f"Changes close {cutoff} hours before the appointment. Please contact the salon."
    return None


def _changeable(con, booking_id, privileged):
    booking = get_booking(con, booking_id)
    problem = change_problem(booking, get_settings(con), privileged)
    if problem:
        raise BookingError(problem, 403)
    return booking


def _renew_guest_token(con, booking):
    """Only the hash is stored, so a new email to a guest needs a new link."""
    if booking["customer_id"] is not None:
        return None
    token = secrets.token_urlsafe(32)
    con.execute("UPDATE bookings SET manage_token_hash = ? WHERE id = ?", (hash_token(token), booking["id"]))
    return token


def reschedule(con, booking_id, start, privileged):
    """Move a booking. Returns a fresh guest link token when staff moved a guest."""
    with write_tx(con):
        booking = _changeable(con, booking_id, privileged)
        service = get_service(con, booking["service_id"])
        if not service or service["specialist_id"] != booking["staff_id"]:
            raise BookingError("This service can't be rescheduled any more. Please contact the salon.")
        settings, start_at, end_at, blocked_at = _claim_time(con, service, start, booking["customer_id"], booking_id)
        status = "confirmed" if privileged or settings["auto_confirm"] else "pending"
        con.execute(
            "UPDATE bookings SET start_at = ?, end_at = ?, blocked_until = ?, status = ? WHERE id = ?",
            (start_at, end_at, blocked_at, status, booking_id),
        )
        return _renew_guest_token(con, booking) if privileged else None


def cancel(con, booking_id, privileged):
    with write_tx(con):
        _changeable(con, booking_id, privileged)
        con.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))


def set_status(con, booking_id, status):
    with write_tx(con):
        booking = get_booking(con, booking_id)
        now = clock.iso(clock.now())
        if booking["status"] not in ("pending", "confirmed"):
            raise BookingError("This booking is no longer active.")
        if status == "confirmed" and booking["status"] != "pending":
            raise BookingError("This booking is already confirmed.")
        if status == "completed" and booking["end_at"] > now:
            raise BookingError("An appointment can be marked completed once it has finished.")
        if status == "no_show" and booking["start_at"] > now:
            raise BookingError("An appointment can be marked as a no-show once it has started.")
        con.execute("UPDATE bookings SET status = ? WHERE id = ?", (status, booking_id))


def apply_schedule_change(con, change):
    """Run change(con), and undo it if it would strand an upcoming booking."""
    with write_tx(con):
        before = scheduling.unserviceable_bookings(con, get_settings(con))
        change(con)
        after = scheduling.unserviceable_bookings(con, get_settings(con))
        stranded = [row for booking_id, row in after.items() if booking_id not in before]
        if stranded:
            raise AffectedBookings(stranded)


def require_no_upcoming(con, where, params):
    """Refuse a change while upcoming active bookings match the condition."""
    rows = con.execute(
        f"{BOOKING_SQL} WHERE b.status IN {scheduling.ACTIVE} AND b.start_at > ? AND {where} ORDER BY b.start_at",
        (clock.iso(clock.now()), *params),
    ).fetchall()
    if rows:
        raise AffectedBookings(rows)
