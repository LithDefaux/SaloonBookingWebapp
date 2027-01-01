"""Creating, moving and cancelling bookings, and the rules around them."""

import hashlib
import secrets
from datetime import timedelta
from zoneinfo import ZoneInfo

from ...shared import clock
from ...shared.booking_status import ACTIVE
from ...shared.db import write_tx
from ..catalog import service as catalog
from ..scheduling import service as scheduling
from ..settings.service import get_settings
from . import repository
from .repository import (  # noqa: F401
    get_booking, list_between, list_for_customer, list_for_staff, search,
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


def get_by_token(con, token):
    """Guest link, works until the appointment ends."""
    return repository.get_by_token_hash(con, hash_token(token), clock.iso(clock.now()))


def count_upcoming(con, *, pending_only=False):
    return repository.count_upcoming(con, clock.iso(clock.now()), pending_only=pending_only)


def _claim_time(con, service, start, customer_id, booking_id=0):
    """Check that a start time can be taken and work out its times. Must run
    inside write_tx, together with the write that uses the result."""
    settings = get_settings(con)
    end = start + timedelta(minutes=service["duration_minutes"])
    blocked_until = end + timedelta(minutes=service["buffer_minutes"])
    start_at, end_at, blocked_at = clock.iso(start), clock.iso(end), clock.iso(blocked_until)

    if repository.staff_is_busy(con, service["specialist_id"], start_at, blocked_at, booking_id):
        raise BookingError("Someone just took that time. Here are the times that are still free.")

    day = start.astimezone(ZoneInfo(settings["timezone"])).date()
    _, free = scheduling.day_slots(con, settings, service, day, exclude_booking=booking_id)
    if start not in free:
        raise BookingError("That time can't be booked. Here are the times that are free.")

    if customer_id is not None and repository.customer_is_busy(con, customer_id, start_at, end_at, booking_id):
        raise BookingError("You already have another appointment at that time. Pick a time that doesn't overlap it.")
    return settings, start_at, end_at, blocked_at


def create(con, service_id, start, contact, customer_id):
    """Book a time. Returns (booking id, guest token or None)."""
    token = secrets.token_urlsafe(32) if customer_id is None else None
    with write_tx(con):
        service = catalog.get_service(con, service_id)
        if not service:
            raise BookingError("That service isn't available.", 404)
        settings, start_at, end_at, blocked_at = _claim_time(con, service, start, customer_id)
        booking_id = repository.add_booking(
            con, service_id=service["id"], staff_id=service["specialist_id"], customer_id=customer_id,
            customer_name=contact["name"], customer_email=contact["email"], customer_phone=contact["phone"],
            start_at=start_at, end_at=end_at, blocked_until=blocked_at,
            status="confirmed" if settings["auto_confirm"] else "pending", price_cents=service["price_cents"],
            notes=contact["notes"], manage_token_hash=hash_token(token) if token else None,
            created_at=clock.iso(clock.now()),
        )
    return booking_id, token


def change_problem(booking, settings, privileged):
    """Why this booking can't be moved or cancelled now, or None if it can."""
    if booking["status"] not in ACTIVE:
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
    repository.update_token_hash(con, booking["id"], hash_token(token))
    return token


def reschedule(con, booking_id, start, privileged):
    """Move a booking. Returns a fresh guest link token when staff moved a guest."""
    with write_tx(con):
        booking = _changeable(con, booking_id, privileged)
        service = catalog.get_service(con, booking["service_id"])
        if not service or service["specialist_id"] != booking["staff_id"]:
            raise BookingError("This service can't be rescheduled any more. Please contact the salon.")
        settings, start_at, end_at, blocked_at = _claim_time(con, service, start, booking["customer_id"], booking_id)
        status = "confirmed" if privileged or settings["auto_confirm"] else "pending"
        repository.update_times(con, booking_id, start_at, end_at, blocked_at, status)
        return _renew_guest_token(con, booking) if privileged else None


def cancel(con, booking_id, privileged):
    with write_tx(con):
        _changeable(con, booking_id, privileged)
        repository.update_status(con, booking_id, "cancelled")


def set_status(con, booking_id, status):
    with write_tx(con):
        booking = get_booking(con, booking_id)
        now = clock.iso(clock.now())
        if booking["status"] not in ACTIVE:
            raise BookingError("This booking is no longer active.")
        if status == "confirmed" and booking["status"] != "pending":
            raise BookingError("This booking is already confirmed.")
        if status == "completed" and booking["end_at"] > now:
            raise BookingError("An appointment can be marked completed once it has finished.")
        if status == "no_show" and booking["start_at"] > now:
            raise BookingError("An appointment can be marked as a no-show once it has started.")
        repository.update_status(con, booking_id, status)


# protect bookings from other changes
def _unserviceable(con, settings):
    """Upcoming active bookings that no longer fit their specialist's bookable time."""
    tz = ZoneInfo(settings["timezone"])
    result = {}
    for row in repository.list_active_after(con, clock.iso(clock.now())):
        start, end = clock.parse(row["start_at"]), clock.parse(row["blocked_until"])
        windows = scheduling.bookable_windows(con, settings, row["staff_id"], start.astimezone(tz).date())
        if not any(w_start <= start and end <= w_end for w_start, w_end in windows):
            result[row["id"]] = row
    return result


def apply_schedule_change(con, change):
    """Run change(con), and undo it if it would strand an upcoming booking."""
    with write_tx(con):
        before = _unserviceable(con, get_settings(con))
        change(con)
        after = _unserviceable(con, get_settings(con))
        stranded = [row for booking_id, row in after.items() if booking_id not in before]
        if stranded:
            raise AffectedBookings(stranded)


def require_no_upcoming(con, *, activity_id=None, service_id=None, staff_id=None):
    """Stop a change if upcoming bookings need it."""
    rows = repository.list_active_after(
        con, clock.iso(clock.now()), activity_id=activity_id, service_id=service_id, staff_id=staff_id)
    if rows:
        raise AffectedBookings(rows)
