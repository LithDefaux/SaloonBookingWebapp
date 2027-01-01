"""Read form values."""

import re
from datetime import date, datetime

from flask import request

from . import clock
from .errors import FormError

_EMAIL = re.compile(r"[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+")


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
