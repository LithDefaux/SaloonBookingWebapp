"""Admin: settings, holidays."""

from datetime import timedelta

from flask import flash, g, redirect, render_template, request, url_for

from ...shared import clock, forms
from ...shared.errors import FormError
from ...shared.formatting import DAYS, day_start, today
from ..bookings import service as bookings
from ..bookings.service import AffectedBookings
from ..identity.access import admin_blueprint
from ..scheduling import service as scheduling
from . import service as settings_service

admin_bp = admin_blueprint("settings_admin", __name__)


@admin_bp.get("/settings")
def settings():
    return _page()


def _page(draft=None, holiday=None, affected=None, error=None):
    return render_template(
        "settings/settings.html", values=draft or g.settings, holiday=holiday or {}, affected=affected, error=error,
        holidays=scheduling.upcoming_time_off(g.db, None),
    ), 409 if affected else 400 if error else 200


@admin_bp.post("/settings/save")
def save_settings_form():
    form = request.form
    hours = [[form.get(f"open{day}", ""), form.get(f"close{day}", "")] for day in range(7)]
    draft = {**g.settings, **{key: form.get(key, "") for key in (
        "salon_name", "timezone", "currency", "cancellation_cutoff_hours", "slot_step_minutes", "booking_horizon_days")},
        "auto_confirm": "auto_confirm" in form, "business_hours": hours}
    try:
        for day, pair in enumerate(hours):
            if any(pair) and forms.clock_time(pair[0]) >= forms.clock_time(pair[1]):
                raise FormError(f"On {DAYS[day]}, closing time must be after opening time.")
        values = {
            "salon_name": forms.text("salon_name", "the salon name", limit=60),
            "timezone": forms.text("timezone", "the timezone", limit=60),
            "currency": forms.text("currency", "the currency", limit=5).upper(),
            "business_hours": [pair if any(pair) else None for pair in hours],
            "cancellation_cutoff_hours": forms.integer("cancellation_cutoff_hours", "the cancellation cutoff", 0, 720),
            "auto_confirm": "auto_confirm" in form,
            "slot_step_minutes": forms.integer("slot_step_minutes", "the slot step", 5, 120),
            "booking_horizon_days": forms.integer("booking_horizon_days", "the booking horizon", 1, 365),
        }
        bookings.apply_schedule_change(g.db, lambda con: settings_service.save_settings(con, values))
    except FormError as problem:
        return _page(draft, error=str(problem))
    except AffectedBookings as problem:
        return _page(draft, affected=problem.bookings)
    flash("The settings are saved.")
    return redirect(url_for("settings_admin.settings"))


@admin_bp.post("/holidays/add")
def add_holiday():
    first = forms.parse_day(request.form.get("first"), None)
    last = forms.parse_day(request.form.get("last"), first)
    try:
        reason = forms.text("reason", "the reason", required=False, limit=200)
        if not first or last < first or last < today():
            raise FormError("Choose a first day and a last day that isn't over yet.")
        start, end = clock.iso(day_start(first)), clock.iso(day_start(last + timedelta(days=1)))
        bookings.apply_schedule_change(g.db, lambda con: scheduling.add_time_off(con, None, start, end, reason))
    except FormError as problem:
        return _page(holiday=request.form, error=str(problem))
    except AffectedBookings as problem:
        return _page(holiday=request.form, affected=problem.bookings)
    flash("The holiday is saved.")
    return redirect(url_for("settings_admin.settings"))


@admin_bp.post("/holidays/<int:holiday_id>/delete")
def delete_holiday(holiday_id):
    scheduling.delete_time_off(g.db, holiday_id, None)
    flash("The holiday is removed.")
    return redirect(url_for("settings_admin.settings"))
