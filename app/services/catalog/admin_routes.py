"""Admin: activities, services."""

from flask import flash, g, redirect, render_template, request, url_for

from ...shared import forms
from ...shared.errors import FormError
from ..bookings import service as bookings
from ..bookings.service import AffectedBookings
from ..identity.access import admin_blueprint
from . import service as catalog

admin_bp = admin_blueprint("catalog_admin", __name__)


@admin_bp.get("/activities")
def activities():
    return _page()


def _page(affected=None, error=None):
    return render_template(
        "catalog/activities.html", affected=affected, error=error, services=catalog.services_by_activity(g.db),
        activities=catalog.list_activities(g.db), team=catalog.list_possible_specialists(g.db),
    ), 409 if affected else 400 if error else 200


@admin_bp.post("/activities/save")
def save_activity():
    activity_id = request.form.get("id", type=int)
    try:
        name = forms.text("name", "the activity name", limit=80)
        specialist_id = forms.integer("specialist_id", "the specialist", 1, 2**53)
        catalog.save_activity(
            g.db, activity_id, name, specialist_id, int("is_active" in request.form),
            check_unused=lambda con: bookings.require_no_upcoming(con, activity_id=activity_id))
    except FormError as problem:
        return _page(error=str(problem))
    except AffectedBookings as problem:
        return _page(affected=problem.bookings)
    flash(f"{name} is saved.")
    return redirect(url_for("catalog_admin.activities"))


@admin_bp.post("/services/save")
def save_service():
    service_id = request.form.get("id", type=int)
    try:
        values = (
            forms.text("name", "the service name", limit=80),
            forms.text("description", "the description", required=False, limit=300),
            forms.integer("duration_minutes", "the duration", 5, 720),
            forms.integer("buffer_minutes", "the buffer", 0, 240),
            forms.money("price"),
        )
        if service_id is None:
            catalog.save_new_service(g.db, request.form.get("activity_id", type=int), values)
        else:
            catalog.update_service(
                g.db, service_id, values, int("is_active" in request.form),
                keep_sample_price="price_is_placeholder" in request.form,
                check_unused=lambda con: bookings.require_no_upcoming(con, service_id=service_id))
    except FormError as problem:
        return _page(error=str(problem))
    except AffectedBookings as problem:
        return _page(affected=problem.bookings)
    flash(f"{values[0]} is saved.")
    return redirect(url_for("catalog_admin.activities"))
