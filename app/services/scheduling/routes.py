"""The specialist's own area. Admins can open it for any specialist."""

from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ...shared import clock, forms
from ...shared.errors import FormError
from ...shared.formatting import DAYS, day_start, local, salon_tz, today
from ..bookings import service as bookings
from ..bookings.service import AffectedBookings
from ..catalog import service as catalog
from ..identity import service as identity
from ..identity.access import require
from . import service as scheduling

bp = Blueprint("scheduling", __name__, template_folder="templates")


def _specialist():
    """Whose schedule this is. Staff always get their own, whatever they send."""
    if g.user["role"] == "staff":
        return g.user
    staff_id = request.values.get("staff", type=int)
    if staff_id:
        return identity.get_member(g.db, staff_id) or abort(404)
    specialists = catalog.list_specialists(g.db)
    return identity.get_user(g.db, specialists[0]["id"]) if specialists else abort(404)


def _url(specialist, **args):
    if g.user["role"] == "admin":
        args["staff"] = specialist["id"]
    return url_for("scheduling.schedule", **args)


@bp.get("/staff/schedule")
@require("staff", "admin")
def schedule():
    return _page(_specialist())


def _page(specialist, *, rules=None, time_off=None, affected=None, error=None):
    asked = forms.parse_day(request.args.get("day"), today())
    monday = asked - timedelta(days=asked.weekday())
    next_monday = monday + timedelta(days=7)
    days = [{"date": monday + timedelta(days=i), "bookings": []} for i in range(7)]
    for row in bookings.list_for_staff(
            g.db, specialist["id"], clock.iso(day_start(monday)), clock.iso(day_start(next_monday))):
        days[local(row["start_at"]).weekday()]["bookings"].append(row)
    return render_template(
        "scheduling/schedule.html", specialist=specialist, days=days, monday=monday, now=clock.iso(clock.now()),
        previous=_url(specialist, day=monday - timedelta(days=7)), next=_url(specialist, day=next_monday),
        here=_url(specialist, day=asked), draft=time_off or {}, affected=affected, error=error,
        rules=scheduling.weekly_rules(g.db, specialist["id"]) if rules is None else rules,
        time_off=scheduling.upcoming_time_off(g.db, specialist["id"]),
        specialists=catalog.list_specialists(g.db) if g.user["role"] == "admin" else [],
    ), 409 if affected else 400 if error else 200


@bp.post("/staff/availability")
@require("staff", "admin")
def save_availability():
    specialist = _specialist()
    rules = [
        [pair for pair in zip(request.form.getlist(f"start{day}"), request.form.getlist(f"end{day}")) if any(pair)]
        for day in range(7)
    ]
    try:
        for day, pairs in enumerate(rules):
            previous_end = ""
            for start, end in sorted(pairs):
                if forms.clock_time(start) >= forms.clock_time(end):
                    raise FormError(f"On {DAYS[day]}, each period must end after it starts.")
                if start < previous_end:
                    raise FormError(f"On {DAYS[day]}, two periods overlap.")
                previous_end = end
        periods = [(day, *pair) for day, pairs in enumerate(rules) for pair in pairs]
        bookings.apply_schedule_change(g.db, lambda con: scheduling.replace_rules(con, specialist["id"], periods))
    except FormError as problem:
        return _page(specialist, rules=rules, error=str(problem))
    except AffectedBookings as problem:
        return _page(specialist, rules=rules, affected=problem.bookings)
    flash("The timetable is saved.")
    return redirect(_url(specialist))


@bp.post("/staff/time-off")
@require("staff", "admin")
def add_time_off():
    specialist = _specialist()
    try:
        start = clock.local_to_utc(forms.local_datetime("start", "when the time off starts"), salon_tz())
        end = clock.local_to_utc(forms.local_datetime("end", "when the time off ends"), salon_tz(), end=True)
        reason = forms.text("reason", "the reason", required=False, limit=200)
        if start >= end:
            raise FormError("Time off must end after it starts.")
        if end <= clock.now():
            raise FormError("That period is already over.")
        bookings.apply_schedule_change(g.db, lambda con: scheduling.add_time_off(
            con, specialist["id"], clock.iso(start), clock.iso(end), reason))
    except FormError as problem:
        return _page(specialist, time_off=request.form, error=str(problem))
    except AffectedBookings as problem:
        return _page(specialist, time_off=request.form, affected=problem.bookings)
    flash("The time off is saved.")
    return redirect(_url(specialist))


@bp.post("/staff/time-off/<int:time_off_id>/delete")
@require("staff", "admin")
def delete_time_off(time_off_id):
    specialist = _specialist()
    scheduling.delete_time_off(g.db, time_off_id, specialist["id"])
    flash("The time off is removed.")
    return redirect(_url(specialist))
