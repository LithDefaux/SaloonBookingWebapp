"""The admin area: activities, services, team, bookings, holidays, settings."""

import sqlite3
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import auth, bookings, clock, web
from .bookings import AffectedBookings
from .db import save_settings, write_tx
from .public import new_password

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.before_request
@auth.require("admin")
def admins_only():
    """Guards every route in this blueprint."""


def _day_bounds(day):
    start = web.datetime.combine(day, web.datetime.min.time())
    return (clock.iso(clock.local_to_utc(start, web.salon_tz())),
            clock.iso(clock.local_to_utc(start + timedelta(days=1), web.salon_tz())))


@bp.get("")
def overview():
    today_start, today_end = _day_bounds(web.today())
    now = clock.iso(clock.now())
    one = lambda sql, *params: g.db.execute(sql, params).fetchone()[0]
    return render_template(
        "admin_overview.html",
        today=g.db.execute(
            f"{bookings.BOOKING_SQL} WHERE b.start_at >= ? AND b.start_at < ? AND b.status <> 'cancelled'"
            " ORDER BY b.start_at", (today_start, today_end)).fetchall(),
        pending=one("SELECT COUNT(*) FROM bookings WHERE status = 'pending' AND start_at > ?", now),
        upcoming=one("SELECT COUNT(*) FROM bookings WHERE status IN ('pending', 'confirmed') AND start_at > ?", now),
        placeholders=one("SELECT COUNT(*) FROM services WHERE is_active AND price_is_placeholder"),
        no_login=g.db.execute(
            "SELECT name FROM users WHERE role = 'staff' AND is_active AND password_hash = ''").fetchall(),
        now=now,
    )


# --- activities and services -----------------------------------------------

@bp.get("/activities")
def activities():
    return _activities_page()


def _activities_page(affected=None, error=None):
    services = {}
    for row in g.db.execute("SELECT * FROM services ORDER BY id"):
        services.setdefault(row["activity_id"], []).append(row)
    return render_template(
        "admin_activities.html", affected=affected, error=error, services=services,
        activities=g.db.execute(
            "SELECT a.*, u.name AS specialist_name FROM activities a JOIN users u ON u.id = a.specialist_id ORDER BY a.id"
        ).fetchall(),
        team=g.db.execute(
            "SELECT u.id, u.name, a.id AS activity_id FROM users u LEFT JOIN activities a ON a.specialist_id = u.id"
            " WHERE u.role IN ('staff', 'admin') AND u.is_active ORDER BY u.name").fetchall(),
    ), 409 if affected else 400 if error else 200


@bp.post("/activities/save")
def save_activity():
    activity_id = request.form.get("id", type=int)
    try:
        name = web.text("name", "the activity name", limit=80)
        specialist_id = web.integer("specialist_id", "the specialist", 1, 2**53)
        active = int("is_active" in request.form)
        if not g.db.execute("SELECT 1 FROM users WHERE id = ? AND role IN ('staff', 'admin') AND is_active",
                            (specialist_id,)).fetchone():
            raise web.FormError("Choose a specialist from the team.")
        with write_tx(g.db):
            if activity_id is None:
                g.db.execute("INSERT INTO activities (name, specialist_id, is_active) VALUES (?, ?, 1)",
                             (name, specialist_id))
            else:
                current = g.db.execute("SELECT * FROM activities WHERE id = ?", (activity_id,)).fetchone() or abort(404)
                if (current["is_active"] and not active) or current["specialist_id"] != specialist_id:
                    bookings.require_no_upcoming(g.db, "s.activity_id = ?", (activity_id,))
                g.db.execute("UPDATE activities SET name = ?, specialist_id = ?, is_active = ? WHERE id = ?",
                             (name, specialist_id, active, activity_id))
    except web.FormError as problem:
        return _activities_page(error=str(problem))
    except sqlite3.IntegrityError:
        return _activities_page(error="That specialist already has an activity. Each activity needs its own specialist.")
    except AffectedBookings as problem:
        return _activities_page(affected=problem.bookings)
    flash(f"{name} is saved.")
    return redirect(url_for("admin.activities"))


@bp.post("/services/save")
def save_service():
    service_id = request.form.get("id", type=int)
    try:
        values = (
            web.text("name", "the service name", limit=80),
            web.text("description", "the description", required=False, limit=300),
            web.integer("duration_minutes", "the duration", 5, 720),
            web.integer("buffer_minutes", "the buffer", 0, 240),
            web.money("price"),
        )
        active = int("is_active" in request.form)
        with write_tx(g.db):
            if service_id is None:
                activity_id = request.form.get("activity_id", type=int)
                if not g.db.execute("SELECT 1 FROM activities WHERE id = ?", (activity_id,)).fetchone():
                    abort(404)
                g.db.execute(
                    "INSERT INTO services (name, description, duration_minutes, buffer_minutes, price_cents, activity_id)"
                    " VALUES (?, ?, ?, ?, ?, ?)", (*values, activity_id))
            else:
                current = g.db.execute("SELECT * FROM services WHERE id = ?", (service_id,)).fetchone() or abort(404)
                if current["is_active"] and not active:
                    bookings.require_no_upcoming(g.db, "b.service_id = ?", (service_id,))
                # Entering a different price means it is a real one now.
                still_sample = "price_is_placeholder" in request.form and values[-1] == current["price_cents"]
                g.db.execute(
                    "UPDATE services SET name = ?, description = ?, duration_minutes = ?, buffer_minutes = ?,"
                    " price_cents = ?, price_is_placeholder = ?, is_active = ? WHERE id = ?",
                    (*values, int(still_sample), active, service_id))
    except web.FormError as problem:
        return _activities_page(error=str(problem))
    except AffectedBookings as problem:
        return _activities_page(affected=problem.bookings)
    flash(f"{values[0]} is saved.")
    return redirect(url_for("admin.activities"))


# --- team ------------------------------------------------------------------

@bp.get("/staff")
def team():
    return _team_page()


def _team_page(affected=None, error=None):
    return render_template(
        "admin_staff.html", affected=affected, error=error,
        team=g.db.execute(
            "SELECT u.*, a.name AS activity_name FROM users u LEFT JOIN activities a ON a.specialist_id = u.id"
            " WHERE u.role IN ('staff', 'admin') ORDER BY u.is_active DESC, u.role DESC, u.id").fetchall(),
    ), 409 if affected else 400 if error else 200


@bp.post("/staff/save")
def save_staff():
    user_id = request.form.get("id", type=int)
    try:
        name = web.text("name", "the name", limit=100)
        address = web.email()
        phone = web.text("phone", "the phone number", required=False, limit=40)
        password_hash = new_password("password") if request.form.get("password") else None
        active = int("is_active" in request.form)
        with write_tx(g.db):
            if user_id is None:
                role = "admin" if request.form.get("role") == "admin" else "staff"
                g.db.execute(
                    "INSERT INTO users (name, email, phone, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (name, address, phone, password_hash or "", role, clock.iso(clock.now())))
            else:
                current = g.db.execute("SELECT * FROM users WHERE id = ? AND role IN ('staff', 'admin')",
                                       (user_id,)).fetchone() or abort(404)
                if user_id == g.user["id"]:
                    if not active:
                        raise web.FormError("You can't deactivate your own account.")
                    if password_hash:
                        raise web.FormError("Change your own password on the Account page.")
                elif current["is_active"] and not active:
                    bookings.require_no_upcoming(g.db, "b.staff_id = ?", (user_id,))
                g.db.execute(
                    "UPDATE users SET name = ?, email = ?, phone = ?, password_hash = ?, is_active = ? WHERE id = ?",
                    (name, address, phone, password_hash or current["password_hash"], active, user_id))
    except web.FormError as problem:
        return _team_page(error=str(problem))
    except sqlite3.IntegrityError:
        return _team_page(error="Another account already uses that email.")
    except AffectedBookings as problem:
        return _team_page(affected=problem.bookings)
    flash(f"{name} is saved.")
    return redirect(url_for("admin.team"))


# --- bookings --------------------------------------------------------------

@bp.get("/bookings")
def all_bookings():
    from_day = web.parse_day(request.args.get("from"), web.today())
    staff_id = request.args.get("staff", type=int)
    status = request.args.get("status")
    where, params = ["b.start_at >= ?"], [_day_bounds(from_day)[0]]
    if staff_id:
        where.append("b.staff_id = ?")
        params.append(staff_id)
    if status in web.STATUS_LABELS:
        where.append("b.status = ?")
        params.append(status)
    rows = g.db.execute(
        f"{bookings.BOOKING_SQL} WHERE {' AND '.join(where)} ORDER BY b.start_at LIMIT 201", params).fetchall()
    days = {}
    for row in rows[:200]:
        days.setdefault(web.local(row["start_at"]).date(), []).append(row)
    return render_template(
        "admin_bookings.html", days=days, more=len(rows) > 200, from_day=from_day, staff_id=staff_id, status=status,
        now=clock.iso(clock.now()), here=request.full_path.rstrip("?"),
        team=g.db.execute("SELECT id, name FROM users WHERE role IN ('staff', 'admin') ORDER BY name").fetchall())


# --- holidays and settings -------------------------------------------------

@bp.get("/settings")
def settings():
    return _settings_page()


def _settings_page(draft=None, holiday=None, affected=None, error=None):
    return render_template(
        "admin_settings.html", values=draft or g.settings, holiday=holiday or {}, affected=affected, error=error,
        holidays=g.db.execute("SELECT * FROM time_off WHERE staff_id IS NULL AND end_at > ? ORDER BY start_at",
                              (clock.iso(clock.now()),)).fetchall(),
    ), 409 if affected else 400 if error else 200


@bp.post("/settings/save")
def save_settings_form():
    form = request.form
    hours = [[form.get(f"open{day}", ""), form.get(f"close{day}", "")] for day in range(7)]
    draft = {**g.settings, **{key: form.get(key, "") for key in (
        "salon_name", "timezone", "currency", "cancellation_cutoff_hours", "slot_step_minutes", "booking_horizon_days")},
        "auto_confirm": "auto_confirm" in form, "business_hours": hours}
    try:
        for day, pair in enumerate(hours):
            if any(pair) and web.clock_time(pair[0]) >= web.clock_time(pair[1]):
                raise web.FormError(f"On {web.DAYS[day]}, closing time must be after opening time.")
        values = {
            "salon_name": web.text("salon_name", "the salon name", limit=60),
            "timezone": web.text("timezone", "the timezone", limit=60),
            "currency": web.text("currency", "the currency", limit=5).upper(),
            "business_hours": [pair if any(pair) else None for pair in hours],
            "cancellation_cutoff_hours": web.integer("cancellation_cutoff_hours", "the cancellation cutoff", 0, 720),
            "auto_confirm": "auto_confirm" in form,
            "slot_step_minutes": web.integer("slot_step_minutes", "the slot step", 5, 120),
            "booking_horizon_days": web.integer("booking_horizon_days", "the booking horizon", 1, 365),
        }
        try:
            ZoneInfo(values["timezone"])
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise web.FormError("Enter a timezone name such as Europe/Bucharest.") from None
        bookings.apply_schedule_change(g.db, lambda con: save_settings(con, values))
    except web.FormError as problem:
        return _settings_page(draft, error=str(problem))
    except AffectedBookings as problem:
        return _settings_page(draft, affected=problem.bookings)
    flash("The settings are saved.")
    return redirect(url_for("admin.settings"))


@bp.post("/holidays/add")
def add_holiday():
    first = web.parse_day(request.form.get("first"), None)
    last = web.parse_day(request.form.get("last"), first)
    try:
        reason = web.text("reason", "the reason", required=False, limit=200)
        if not first or last < first or last < web.today():
            raise web.FormError("Choose a first day and a last day that isn't over yet.")
        bookings.apply_schedule_change(g.db, lambda con: con.execute(
            "INSERT INTO time_off (staff_id, start_at, end_at, reason) VALUES (NULL, ?, ?, ?)",
            (_day_bounds(first)[0], _day_bounds(last)[1], reason)))
    except web.FormError as problem:
        return _settings_page(holiday=request.form, error=str(problem))
    except AffectedBookings as problem:
        return _settings_page(holiday=request.form, affected=problem.bookings)
    flash("The holiday is saved.")
    return redirect(url_for("admin.settings"))


@bp.post("/holidays/<int:holiday_id>/delete")
def delete_holiday(holiday_id):
    g.db.execute("DELETE FROM time_off WHERE id = ? AND staff_id IS NULL", (holiday_id,))
    flash("The holiday is removed.")
    return redirect(url_for("admin.settings"))
