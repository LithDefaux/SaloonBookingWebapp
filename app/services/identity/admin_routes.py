"""Admin: team."""

from flask import flash, g, redirect, render_template, request, url_for

from ...shared import forms
from ...shared.errors import FormError
from ..bookings import service as bookings
from ..bookings.service import AffectedBookings
from . import service as identity
from .access import admin_blueprint

admin_bp = admin_blueprint("identity_admin", __name__)


@admin_bp.get("/staff")
def team():
    return _page()


def _page(affected=None, error=None):
    return render_template(
        "identity/team.html", affected=affected, error=error, team=identity.list_team(g.db),
    ), 409 if affected else 400 if error else 200


@admin_bp.post("/staff/save")
def save_staff():
    user_id = request.form.get("id", type=int)
    try:
        name = forms.text("name", "the name", limit=100)
        address = forms.email()
        phone = forms.text("phone", "the phone number", required=False, limit=40)
        password = request.form.get("password")
        password_hash = identity.hash_new_password(password) if password else None
        active = int("is_active" in request.form)
        if user_id is None:
            role = "admin" if request.form.get("role") == "admin" else "staff"
            identity.add_member(g.db, name, address, phone, password_hash, role)
        else:
            identity.update_member(
                g.db, user_id, name, address, phone, password_hash, active, acting_user_id=g.user["id"],
                check_unused=lambda con: bookings.require_no_upcoming(con, staff_id=user_id))
    except FormError as problem:
        return _page(error=str(problem))
    except AffectedBookings as problem:
        return _page(affected=problem.bookings)
    flash(f"{name} is saved.")
    return redirect(url_for("identity_admin.team"))
