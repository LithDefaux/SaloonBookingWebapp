"""Salon settings."""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ...shared.errors import FormError
from . import repository

# start values, later edited in admin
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


def get_settings(con):
    return {**DEFAULT_SETTINGS, **repository.load(con)}


def save_settings(con, values):
    if "timezone" in values:
        try:
            ZoneInfo(values["timezone"])
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise FormError("Enter a timezone name such as Europe/Bucharest.") from None
    repository.save(con, values)


def is_new_site(con):
    return not repository.load(con)
