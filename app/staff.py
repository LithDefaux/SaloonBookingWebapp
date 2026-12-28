"""The specialist's own area. Admins can open it for any specialist."""

from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import auth, bookings, clock, web
from .bookings import AffectedBookings

bp = Blueprint("staff", __name__)


def _specialist():
    """Whose schedule this is. Staff always get their own, whatever they send."""
    if g.user["role"] == "staff":
        return g.user
    staff_id = request.values.get("staff", type=int)
    if staff_id:
        row = g.db.execute("SELECT * FROM users WHERE id = ? AND role IN ('staff', 'admin')", (staff_id,)).fetchone()
    else:
        row = g.db.execute("SELECT u.* FROM activities a JOIN users u ON u.id = a.specialist_id ORDER BY a.id").fetchone()
    return row or abort(404)


def _url(specialist, **args):
    if g.user["role"] == "admin":
        args["staff"] = specialist["id"]
    return url_for("staff.schedule", **args)


@bp.get("/staff/schedule")
@auth.require("staff", "admin")
def schedule():
    return _page(_specialist())


def _page(specialist, *, rules=None, time_off=None, affected=None, error=None):
    asked = web.parse_day(request.args.get("day"), web.today())
    monday = asked - timedelta(days=asked.weekday())
    midnight = web.datetime.min.time()
    first = clock.local_to_utc(web.datetime.combine(monday, midnight), web.salon_tz())
    last = clock.local_to_utc(web.datetime.combine(monday + timedelta(days=7), midnight), web.salon_tz())
    rows = g.db.execute(
        f"{bookings.BOOKING_SQL} WHERE b.staff_id = ? AND b.start_at >= ? AND b.start_at < ? ORDER BY b.start_at",
        (specialist["id"], clock.iso(first), clock.iso(last)),
    ).fetchall()
    days = [{"date": monday + timedelta(days=i), "bookings": []} for i in range(7)]
    for row in rows:
        days[web.local(row["start_at"]).weekday()]["bookings"].append(row)
    if rules is None:
        rules = [[] for _ in range(7)]
        for rule in g.db.execute(
            "SELECT * FROM availability_rules WHERE staff_id = ? ORDER BY start_time", (specialist["id"],)
        ):
            rules[rule["day_of_week"]].append((rule["start_time"], rule["end_time"]))
    now = clock.iso(clock.now())
    return render_template(
        "staff_schedule.html", specialist=specialist, days=days, monday=monday, now=now,
        previous=_url(specialist, day=monday - timedelta(days=7)), next=_url(specialist, day=monday + timedelta(days=7)),
        here=_url(specialist, day=asked), rules=rules, draft=time_off or {}, affected=affected, error=error,
        time_off=g.db.execute(
            "SELECT * FROM time_off WHERE staff_id = ? AND end_at > ? ORDER BY start_at", (specialist["id"], now)
        ).fetchall(),
        specialists=g.db.execute(
            "SELECT u.id, u.name, a.name AS activity_name FROM activities a JOIN users u ON u.id = a.specialist_id ORDER BY a.id"
        ).fetchall() if g.user["role"] == "admin" else [],
    ), 409 if affected else 400 if error else 200


@bp.post("/staff/availability")
@auth.require("staff", "admin")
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
                if web.clock_time(start) >= web.clock_time(end):
                    raise web.FormError(f"On {web.DAYS[day]}, each period must end after it starts.")
                if start < previous_end:
                    raise web.FormError(f"On {web.DAYS[day]}, two periods overlap.")
                previous_end = end

        def change(con):
            con.execute("DELETE FROM availability_rules WHERE staff_id = ?", (specialist["id"],))
            con.executemany(
                "INSERT INTO availability_rules (staff_id, day_of_week, start_time, end_time) VALUES (?, ?, ?, ?)",
                [(specialist["id"], day, *pair) for day, pairs in enumerate(rules) for pair in pairs],
            )

        bookings.apply_schedule_change(g.db, change)
    except web.FormError as problem:
        return _page(specialist, rules=rules, error=str(problem))
    except AffectedBookings as problem:
        return _page(specialist, rules=rules, affected=problem.bookings)
    flash("The timetable is saved.")
    return redirect(_url(specialist))


@bp.post("/staff/time-off")
@auth.require("staff", "admin")
def add_time_off():
    specialist = _specialist()
    try:
        start = clock.local_to_utc(web.local_datetime("start", "when the time off starts"), web.salon_tz())
        end = clock.local_to_utc(web.local_datetime("end", "when the time off ends"), web.salon_tz(), end=True)
        reason = web.text("reason", "the reason", required=False, limit=200)
        if start >= end:
            raise web.FormError("Time off must end after it starts.")
        if end <= clock.now():
            raise web.FormError("That period is already over.")
        bookings.apply_schedule_change(g.db, lambda con: con.execute(
            "INSERT INTO time_off (staff_id, start_at, end_at, reason) VALUES (?, ?, ?, ?)",
            (specialist["id"], clock.iso(start), clock.iso(end), reason)))
    except web.FormError as problem:
        return _page(specialist, time_off=request.form, error=str(problem))
    except AffectedBookings as problem:
        return _page(specialist, time_off=request.form, affected=problem.bookings)
    flash("The time off is saved.")
    return redirect(_url(specialist))


@bp.post("/staff/time-off/<int:time_off_id>/delete")
@auth.require("staff", "admin")
def delete_time_off(time_off_id):
    specialist = _specialist()
    g.db.execute("DELETE FROM time_off WHERE id = ? AND staff_id = ?", (time_off_id, specialist["id"]))
    flash("The time off is removed.")
    return redirect(_url(specialist))


@bp.post("/staff/bookings/<int:booking_id>/status")
@auth.require("staff", "admin")
def set_status(booking_id):
    booking = bookings.get_booking(g.db, booking_id)
    if not booking or (g.user["role"] != "admin" and booking["staff_id"] != g.user["id"]):
        abort(404)
    status = request.form.get("status")
    if status not in ("confirmed", "completed", "no_show"):
        abort(400, "Unknown status.")
    bookings.set_status(g.db, booking_id, status)
    if status == "confirmed":
        hint = "" if booking["customer_id"] else " To move or cancel it, use the link in our earlier email."
        web.notify(booking, "The salon confirmed your appointment." + hint)
    flash(f"{booking['customer_name']}: {web.STATUS_LABELS[status].lower()}.")
    return redirect(auth.safe_next(request.form.get("back"), url_for("staff.schedule")))
