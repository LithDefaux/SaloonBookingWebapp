"""Admin: overview, all bookings."""

from datetime import timedelta

from flask import g, render_template, request

from ...shared import clock, forms
from ...shared.booking_status import LABELS
from ...shared.formatting import day_start, local, today
from ..catalog import service as catalog
from ..identity import service as identity
from ..identity.access import admin_blueprint
from . import service as bookings

admin_bp = admin_blueprint("bookings_admin", __name__)
PAGE_SIZE = 200


@admin_bp.get("")
def overview():
    start, end = day_start(today()), day_start(today() + timedelta(days=1))
    return render_template(
        "bookings/overview.html", now=clock.iso(clock.now()),
        today=bookings.list_between(g.db, clock.iso(start), clock.iso(end)),
        pending=bookings.count_upcoming(g.db, pending_only=True), upcoming=bookings.count_upcoming(g.db),
        placeholders=catalog.count_sample_prices(g.db), no_login=identity.list_staff_without_login(g.db),
    )


@admin_bp.get("/bookings")
def all_bookings():
    from_day = forms.parse_day(request.args.get("from"), today())
    staff_id = request.args.get("staff", type=int)
    status = request.args.get("status")
    rows = bookings.search(g.db, clock.iso(day_start(from_day)), staff_id=staff_id,
                           status=status if status in LABELS else None, limit=PAGE_SIZE + 1)
    days = {}
    for row in rows[:PAGE_SIZE]:
        days.setdefault(local(row["start_at"]).date(), []).append(row)
    return render_template(
        "bookings/all_bookings.html", days=days, more=len(rows) > PAGE_SIZE, from_day=from_day, staff_id=staff_id,
        status=status, now=clock.iso(clock.now()), here=request.full_path.rstrip("?"),
        team=identity.list_team_names(g.db))
