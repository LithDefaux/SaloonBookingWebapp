"""Which times can be booked. Used to draw timetables and, again, inside the
write transaction when a booking is submitted."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import clock

ACTIVE = "('pending', 'confirmed')"


def _at(day, hhmm):
    return datetime.combine(day, time.fromisoformat(hhmm))


def _merge(windows):
    merged = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _subtract(windows, blocks):
    for block_start, block_end in blocks:
        remaining = []
        for start, end in windows:
            if block_end <= start or block_start >= end:
                remaining.append((start, end))
                continue
            if start < block_start:
                remaining.append((start, block_start))
            if block_end < end:
                remaining.append((block_end, end))
        windows = remaining
    return windows


def working_windows(con, settings, staff_id, day):
    """UTC windows where the specialist's timetable and business hours overlap."""
    hours = settings["business_hours"][day.weekday()]
    if not hours:
        return []
    tz = ZoneInfo(settings["timezone"])
    windows = []
    for rule in con.execute(
        "SELECT start_time, end_time FROM availability_rules WHERE staff_id = ? AND day_of_week = ?",
        (staff_id, day.weekday()),
    ):
        start, end = max(rule["start_time"], hours[0]), min(rule["end_time"], hours[1])
        if start < end:
            start_utc = clock.local_to_utc(_at(day, start), tz)
            end_utc = clock.local_to_utc(_at(day, end), tz, end=True)
            if start_utc < end_utc:
                windows.append((start_utc, end_utc))
    return _merge(windows)


def bookable_windows(con, settings, staff_id, day):
    """Working windows minus the specialist's time off and salon holidays."""
    windows = working_windows(con, settings, staff_id, day)
    if not windows:
        return []
    blocks = [
        (clock.parse(row["start_at"]), clock.parse(row["end_at"]))
        for row in con.execute(
            "SELECT start_at, end_at FROM time_off WHERE (staff_id = ? OR staff_id IS NULL)"
            " AND start_at < ? AND end_at > ?",
            (staff_id, clock.iso(windows[-1][1]), clock.iso(windows[0][0])),
        )
    ]
    return _subtract(windows, blocks)


def _steps(windows, step):
    for start, end in windows:
        while start < end:
            yield start, end
            start += step


def day_slots(con, settings, service, day, *, exclude_booking=0):
    """Return (all working times, bookable start times) for one local date."""
    staff_id = service["specialist_id"]
    step = timedelta(minutes=settings["slot_step_minutes"])
    working = working_windows(con, settings, staff_id, day)
    if not working:
        return [], []
    now = clock.now()
    shown = {start for start, _ in _steps(working, step)}
    today = now.astimezone(ZoneInfo(settings["timezone"])).date()
    free = []
    if today <= day <= today + timedelta(days=settings["booking_horizon_days"]):
        busy = [
            (clock.parse(row["start_at"]), clock.parse(row["blocked_until"]))
            for row in con.execute(
                f"SELECT start_at, blocked_until FROM bookings WHERE staff_id = ? AND status IN {ACTIVE}"
                " AND start_at < ? AND blocked_until > ? AND id <> ?",
                (staff_id, clock.iso(working[-1][1]), clock.iso(working[0][0]), exclude_booking),
            )
        ]
        needed = timedelta(minutes=service["duration_minutes"] + service["buffer_minutes"])
        for start, window_end in _steps(bookable_windows(con, settings, staff_id, day), step):
            blocked_until = start + needed
            if (
                start > now
                and blocked_until <= window_end
                and not any(start < b_end and blocked_until > b_start for b_start, b_end in busy)
            ):
                free.append(start)
    return sorted(shown | set(free)), free


def next_free(con, settings, service, limit=1, *, exclude_booking=0):
    """The first bookable times from today, at most one per day."""
    day = clock.now().astimezone(ZoneInfo(settings["timezone"])).date()
    found = []
    for offset in range(settings["booking_horizon_days"] + 1):
        _, free = day_slots(con, settings, service, day + timedelta(days=offset), exclude_booking=exclude_booking)
        if free:
            found.append(free[0])
            if len(found) == limit:
                break
    return found


def unserviceable_bookings(con, settings):
    """Upcoming active bookings that no longer fit their specialist's bookable time."""
    tz = ZoneInfo(settings["timezone"])
    result = {}
    for row in con.execute(
        "SELECT b.*, s.name AS service_name, u.name AS staff_name FROM bookings b"
        " JOIN services s ON s.id = b.service_id JOIN users u ON u.id = b.staff_id"
        f" WHERE b.status IN {ACTIVE} AND b.start_at > ? ORDER BY b.start_at",
        (clock.iso(clock.now()),),
    ):
        start, end = clock.parse(row["start_at"]), clock.parse(row["blocked_until"])
        windows = bookable_windows(con, settings, row["staff_id"], start.astimezone(tz).date())
        if not any(w_start <= start and end <= w_end for w_start, w_end in windows):
            result[row["id"]] = row
    return result
