"""Activities and services. check_unused(con) raises if bookings are in the way,
passed in to avoid a circular import."""

import sqlite3

from ...shared.db import write_tx
from ...shared.errors import FormError, NotFoundError
from ..identity import service as identity
from . import repository
from .repository import (  # noqa: F401
    add_activity, add_service, count_sample_prices, get_service, list_activities, list_open_activities,
    list_possible_specialists, list_services, list_specialists,
)


def services_by_activity(con):
    services = {}
    for row in repository.list_all_services(con):
        services.setdefault(row["activity_id"], []).append(row)
    return services


def save_activity(con, activity_id, name, specialist_id, active, *, check_unused):
    """No activity_id = new one."""
    if not identity.is_active_member(con, specialist_id):
        raise FormError("Choose a specialist from the team.")
    try:
        with write_tx(con):
            if activity_id is None:
                add_activity(con, name, specialist_id)
                return
            current = repository.get_activity(con, activity_id)
            if not current:
                raise NotFoundError
            if (current["is_active"] and not active) or current["specialist_id"] != specialist_id:
                check_unused(con)
            repository.update_activity(con, activity_id, name, specialist_id, active)
    except sqlite3.IntegrityError:
        raise FormError("That specialist already has an activity. Each activity needs its own specialist.") from None


def save_new_service(con, activity_id, values):
    """values: name, desc, duration, buffer, price"""
    with write_tx(con):
        if not repository.get_activity(con, activity_id):
            raise NotFoundError
        add_service(con, activity_id, *values)


def update_service(con, service_id, values, active, *, keep_sample_price, check_unused):
    with write_tx(con):
        current = repository.get_any_service(con, service_id)
        if not current:
            raise NotFoundError
        if current["is_active"] and not active:
            check_unused(con)
        # Entering a different price means it is a real one now.
        still_sample = keep_sample_price and values[-1] == current["price_cents"]
        repository.update_service(con, service_id, *values, still_sample, active)
