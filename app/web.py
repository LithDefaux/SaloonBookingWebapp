"""Helpers shared by the page modules: form parsing, formatting, notifications."""

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from flask import current_app, g, request, url_for

from . import clock, mail, scheduling

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
STATUS_LABELS = {"pending": "Waiting for confirmation", "confirmed": "Confirmed", "cancelled": "Cancelled",
                 "completed": "Completed", "no_show": "No-show"}
_EMAIL = re.compile(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+")


class FormError(Exception):
    """A problem with submitted data, worded for the person who submitted it."""


# --- reading forms ---------------------------------------------------------

def text(name, label, *, required=True, limit=200, multiline=False):
    value = request.form.get(name, "").strip()
    if not multiline:
        value = " ".join(value.split())
    if required and not value:
        raise FormError(f"Fill in {label}.")
    if len(value) > limit:
        raise FormError(f"Keep {label} under {limit} characters.")
    return value


def email(name="email"):
    value = text(name, "the email address", limit=254).lower()
    if not _EMAIL.fullmatch(value):
        raise FormError("That email address doesn't look right.")
    return value


def integer(name, label, low, high):
    try:
        value = int(request.form.get(name, ""))
    except ValueError:
        raise FormError(f"Enter {label} as a whole number.") from None
    if not low <= value <= high:
        raise FormError(f"{label[0].upper()}{label[1:]} must be between {low} and {high}.")
    return value


def money(name):
    value = request.form.get(name, "").strip().replace(",", ".")
    if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", value):
        raise FormError("Enter the price as an amount, for example 120 or 120.50.")
    whole, _, cents = value.partition(".")
    return int(whole) * 100 + int(cents.ljust(2, "0"))


def clock_time(value):
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
        raise FormError("Enter times as hours and minutes, for example 09:00.")
    return value


def local_datetime(name, label):
    try:
        value = datetime.strptime(request.form.get(name, "")[:16], "%Y-%m-%dT%H:%M")
    except ValueError:
        raise FormError(f"Choose {label}.") from None
    if not 2000 <= value.year <= 2100:
        raise FormError(f"Check the year in {label}.")
    return value


def parse_day(value, fallback):
    try:
        day = date.fromisoformat(value or "")
    except ValueError:
        return fallback
    return day if 2000 <= day.year <= 2100 else fallback


def parse_start(value):
    try:
        return clock.parse(value or "")
    except ValueError:
        return None


# --- showing values --------------------------------------------------------

def salon_tz():
    return ZoneInfo(g.settings["timezone"])


def today():
    return clock.now().astimezone(salon_tz()).date()


def local(value):
    return (clock.parse(value) if isinstance(value, str) else value).astimezone(salon_tz())


def fmt_time(value):
    moment = local(value)
    shown = f"{moment:%H:%M}"
    # When clocks go back an hour happens twice; say which one is meant.
    if moment.replace(fold=0).utcoffset() != moment.replace(fold=1).utcoffset():
        shown += f" {moment:%Z}"
    return shown


def fmt_day(value, year=False):
    day = value if isinstance(value, date) and not isinstance(value, datetime) else local(value).date()
    shown = f"{DAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}"
    return f"{shown} {day.year}" if year or day.year != today().year else shown


def last_day(end):
    """The last date a period covers. A holiday ends at midnight, which is already the next day."""
    return (local(end) - timedelta(seconds=1)).date()


def fmt_money(cents):
    amount = f"{cents // 100:,}" if cents % 100 == 0 else f"{cents / 100:,.2f}"
    return f"{amount} {g.settings['currency']}"


def fmt_minutes(minutes):
    hours, rest = divmod(minutes, 60)
    return " ".join(filter(None, [f"{hours} h" if hours else "", f"{rest} min" if rest else ""]))


def day_ranges(days):
    """[1,2,3,4,5] -> 'Tuesday to Saturday'; [0,2] -> 'Monday, Wednesday'."""
    runs = []
    for day in sorted(set(days)):
        if runs and day == runs[-1][-1] + 1:
            runs[-1].append(day)
        else:
            runs.append([day])
    parts = []
    for run in runs:
        if len(run) > 2:
            parts.append(f"{DAYS[run[0]]} to {DAYS[run[-1]]}")
        else:
            parts.extend(DAYS[day] for day in run)
    return ", ".join(parts)


# --- timetable -------------------------------------------------------------

def week_view(service, *, exclude_booking=0):
    """Everything _timetable.html needs for the week and day in the query string."""
    first_free = scheduling.next_free(g.db, g.settings, service, exclude_booking=exclude_booking)
    default = local(first_free[0]).date() if first_free else today()
    last = today() + timedelta(days=g.settings["booking_horizon_days"])
    asked = parse_day(request.args.get("day"), default)
    asked = min(max(asked, today()), last)
    monday = asked - timedelta(days=asked.weekday())
    days, hours = [], set()
    for offset in range(7):
        day = monday + timedelta(days=offset)
        shown, free = scheduling.day_slots(g.db, g.settings, service, day, exclude_booking=exclude_booking)
        free = set(free)
        by_hour = {}
        for start in shown:
            by_hour.setdefault(local(start).hour, []).append((clock.iso(start), fmt_time(start), start in free))
        hours.update(by_hour)
        days.append({"date": day, "hours": by_hour, "free": len(free)})
    selected = asked
    if not request.args.get("day") or not days[asked.weekday()]["free"]:
        selected = next((d["date"] for d in days if d["free"] and d["date"] >= asked), asked)
    return {
        "days": days,
        "hours": list(range(min(hours), max(hours) + 1)) if hours else [],
        "selected": selected,
        "previous": monday - timedelta(days=1) if monday > today() else None,
        "next": monday + timedelta(days=7) if monday + timedelta(days=7) <= last else None,
        "first_free": first_free[0] if first_free else None,
    }


# --- email -----------------------------------------------------------------

def notify(booking, headline, token=None):
    """Email the customer about their booking. Links use BASE_URL, never the
    request's Host header, which a visitor controls."""
    base = current_app.config["BASE_URL"]
    lines = [
        f"Hello {booking['customer_name']},", "", headline, "",
        f"{booking['service_name']} with {booking['staff_name']}",
        f"{fmt_day(booking['start_at'], year=True)}, {fmt_time(booking['start_at'])}"
        f" to {fmt_time(booking['end_at'])} ({g.settings['timezone']})",
        f"Price: {fmt_money(booking['price_cents'])}",
    ]
    if token:
        lines += ["", "View, move or cancel this booking:", base + url_for("public.manage", token=token),
                  "Anyone with this link can change the booking. It stops working after the appointment."]
    elif booking["customer_id"]:
        lines += ["", "Your bookings: " + base + url_for("public.my_bookings")]
    lines += ["", g.settings["salon_name"]]
    mail.send(booking["customer_email"], f"{g.settings['salon_name']}: {booking['service_name']}", "\n".join(lines))
