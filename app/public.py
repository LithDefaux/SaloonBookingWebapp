"""Pages for customers and guests."""

import sqlite3
from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from . import auth, bookings, clock, scheduling, web
from .bookings import BookingError

bp = Blueprint("public", __name__)


@bp.get("/")
def home():
    activities = []
    for row in g.db.execute(
        "SELECT a.*, u.name AS specialist_name FROM activities a JOIN users u ON u.id = a.specialist_id"
        " WHERE a.is_active AND u.is_active ORDER BY a.id"
    ).fetchall():
        services = g.db.execute(
            f"{bookings.SERVICE_SQL} WHERE a.id = ? AND {bookings.BOOKABLE} ORDER BY s.id", (row["id"],)
        ).fetchall()
        if not services:
            continue
        days = [r[0] for r in g.db.execute(
            "SELECT DISTINCT day_of_week FROM availability_rules WHERE staff_id = ?", (row["specialist_id"],))]
        quickest = min(services, key=lambda s: s["duration_minutes"])
        activities.append({
            "row": row, "services": services, "days": web.day_ranges(days), "quickest": quickest,
            "next": scheduling.next_free(g.db, g.settings, quickest, 3),
        })
    return render_template("home.html", activities=activities)


@bp.get("/activities/<int:activity_id>")
def activity(activity_id):
    return _activity_page(activity_id, request.args.get("service", type=int))


def _activity_page(activity_id, service_id, alert=None):
    services = g.db.execute(
        f"{bookings.SERVICE_SQL} WHERE a.id = ? AND {bookings.BOOKABLE} ORDER BY s.id", (activity_id,)
    ).fetchall()
    if not services:
        abort(404)
    service = next((s for s in services if s["id"] == service_id), services[0])
    return render_template(
        "activity.html", services=services, service=service, week=web.week_view(service), alert=alert,
    )


@bp.route("/book", methods=["GET", "POST"])
def book():
    service = bookings.get_service(g.db, request.values.get("service", type=int))
    start = web.parse_start(request.values.get("start"))
    if not service or not start:
        return redirect(url_for("public.home"))
    on_behalf = g.user is not None and g.user["role"] in ("staff", "admin")
    error = None

    if request.method == "POST":
        for_client = on_behalf and request.form.get("who") == "client"
        for_self = on_behalf and not for_client  # staff booking for themselves: use their account
        if not on_behalf:
            auth.rate_limit(f"book:{request.remote_addr}", 10, 3600)
        try:
            contact = {
                "name": g.user["name"] if for_self else web.text("name", "your name", limit=100),
                "email": g.user["email"] if for_self else web.email(),
                "phone": web.text("phone", "the phone number", required=False, limit=40),
                "notes": web.text("notes", "the note", required=False, limit=500, multiline=True),
            }
            if g.user and not for_client:
                contact["email"] = g.user["email"]
        except web.FormError as problem:
            error = str(problem)
        else:
            customer_id = g.user["id"] if g.user and not for_client else None
            session["contact"] = contact  # refills the form after picking another time
            try:
                booking_id, token = bookings.create(g.db, service["id"], start, contact, customer_id)
            except BookingError as problem:
                page = _activity_page(service["activity_id"], service["id"], alert=problem.message)
                return page, problem.status
            session.pop("contact", None)
            booking = bookings.get_booking(g.db, booking_id)
            pending = booking["status"] == "pending"
            web.notify(booking, "We received your booking request. The salon will confirm it."
                       if pending else "Your appointment is booked.", token)
            flash("Your request is in. The salon still has to confirm it." if pending else "Your appointment is booked.")
            return redirect(url_for("public.manage", token=token) if token else url_for("public.my_bookings"))

    details = request.form if request.method == "POST" else session.get("contact") or (g.user if not on_behalf else None) or {}
    end = clock.iso(start + timedelta(minutes=service["duration_minutes"]))
    return render_template(
        "book.html", service=service, start=clock.iso(start), end=end, details=details,
        on_behalf=on_behalf, error=error, note=details["notes"] if "notes" in details.keys() else "", cutoff=g.settings["cancellation_cutoff_hours"],
        locked=start - clock.now() < timedelta(hours=g.settings["cancellation_cutoff_hours"]),
    ), 400 if error else 200


# --- accounts --------------------------------------------------------------

def _landing(user):
    return url_for({"admin": "admin.overview", "staff": "staff.schedule"}.get(user["role"], "public.my_bookings"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        address = request.form.get("email", "").strip().lower()[:254]
        auth.rate_limit(f"login:{request.remote_addr}", 30, 900)
        auth.rate_limit(f"login:{request.remote_addr}:{address}", 6, 900)
        user = g.db.execute("SELECT * FROM users WHERE email = ? AND is_active", (address,)).fetchone()
        if auth.verify_password(user["password_hash"] if user else "", request.form.get("password", "")):
            auth.log_in(user)
            return redirect(auth.safe_next(request.form.get("next"), _landing(user)))
        error = "The email or password is wrong."
    return render_template("login.html", error=error, next=request.values.get("next", "")), 401 if error else 200


@bp.route("/register", methods=["GET", "POST"])
def register():
    error = None
    if request.method == "POST":
        auth.rate_limit(f"register:{request.remote_addr}", 10, 3600)
        try:
            values = (web.text("name", "your name", limit=100), web.email(),
                      web.text("phone", "the phone number", required=False, limit=40), new_password("password"))
            user_id = g.db.execute(
                "INSERT INTO users (name, email, phone, password_hash, role, created_at)"
                " VALUES (?, ?, ?, ?, 'customer', ?)", (*values, clock.iso(clock.now())),
            ).lastrowid
        except web.FormError as problem:
            error = str(problem)
        except sqlite3.IntegrityError:
            error = "There is already an account with that email. Log in instead."
        else:
            auth.log_in(g.db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())
            return redirect(auth.safe_next(request.form.get("next"), url_for("public.my_bookings")))
    return render_template("register.html", error=error, next=request.values.get("next", "")), 400 if error else 200


def new_password(field):
    password = request.form.get(field, "")
    if len(password) < auth.MIN_PASSWORD:
        raise web.FormError(f"Use a password with at least {auth.MIN_PASSWORD} characters.")
    if len(password) > 200:
        raise web.FormError("Use a password with at most 200 characters.")
    return auth.hash_password(password)


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("public.home"))


@bp.route("/account", methods=["GET", "POST"])
@auth.require()
def account():
    error = None
    if request.method == "POST":
        try:
            if request.form.get("action") == "password":
                auth.rate_limit(f"password:{g.user['id']}", 6, 900)
                if not auth.verify_password(g.user["password_hash"], request.form.get("current", "")):
                    raise web.FormError("The current password is wrong.")
                g.db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_password("password"), g.user["id"]))
                auth.log_in(g.db.execute("SELECT * FROM users WHERE id = ?", (g.user["id"],)).fetchone())
                flash("Your password is changed. Other devices are logged out.")
            else:
                g.db.execute("UPDATE users SET name = ?, phone = ? WHERE id = ?", (
                    web.text("name", "your name", limit=100),
                    web.text("phone", "the phone number", required=False, limit=40), g.user["id"]))
                flash("Your details are saved.")
            return redirect(url_for("public.account"))
        except web.FormError as problem:
            error = str(problem)
    return render_template("account.html", error=error), 400 if error else 200


# --- managing a booking ----------------------------------------------------

@bp.get("/my/bookings")
@auth.require()
def my_bookings():
    rows = g.db.execute(
        f"{bookings.BOOKING_SQL} WHERE b.customer_id = ? ORDER BY b.start_at", (g.user["id"],)
    ).fetchall()
    now = clock.iso(clock.now())
    upcoming = [r for r in rows if r["end_at"] > now and r["status"] in ("pending", "confirmed")]
    past = [r for r in reversed(rows) if r not in upcoming]
    problems = {r["id"]: bookings.change_problem(r, g.settings, False) for r in upcoming}
    return render_template("my_bookings.html", upcoming=upcoming, past=past, problems=problems)


def _access(booking):
    """'staff' for the booking's specialist or an admin, 'customer' for its owner."""
    if booking is None:
        abort(404)
    if g.user["role"] == "admin" or (g.user["role"] == "staff" and booking["staff_id"] == g.user["id"]):
        return "staff"
    if booking["customer_id"] == g.user["id"]:
        return "customer"
    abort(404)  # don't reveal that the booking exists


def _by_token(token):
    booking = g.db.execute(
        f"{bookings.BOOKING_SQL} WHERE b.manage_token_hash = ? AND b.end_at > ?",
        (bookings.hash_token(token), clock.iso(clock.now())),
    ).fetchone()
    return booking or abort(404, "This link has expired or is wrong.")


def _after_change(access):
    if access == "customer":
        return redirect(url_for("public.my_bookings"))
    fallback = url_for("admin.all_bookings" if g.user["role"] == "admin" else "staff.schedule")
    return redirect(auth.safe_next(request.values.get("back"), fallback))


@bp.get("/manage/<token>")
def manage(token):
    booking = _by_token(token)
    return render_template("manage.html", booking=booking, token=token,
                           problem=bookings.change_problem(booking, g.settings, False))


@bp.post("/manage/<token>/cancel")
def manage_cancel(token):
    booking = _by_token(token)
    bookings.cancel(g.db, booking["id"], False)
    web.notify(booking, "Your appointment is cancelled.")
    flash("Your appointment is cancelled.")
    return redirect(url_for("public.manage", token=token))


@bp.route("/manage/<token>/reschedule", methods=["GET", "POST"])
def manage_reschedule(token):
    return _reschedule(_by_token(token), False, {"token": token},
                       lambda: redirect(url_for("public.manage", token=token)), url_for("public.manage", token=token))


@bp.post("/bookings/<int:booking_id>/cancel")
@auth.require()
def cancel(booking_id):
    booking = bookings.get_booking(g.db, booking_id)
    access = _access(booking)
    bookings.cancel(g.db, booking_id, access == "staff")
    web.notify(booking, "Your appointment is cancelled.")
    flash("The booking is cancelled and its time is free again.")
    return _after_change(access)


@bp.route("/bookings/<int:booking_id>/reschedule", methods=["GET", "POST"])
@auth.require()
def reschedule(booking_id):
    booking = bookings.get_booking(g.db, booking_id)
    access = _access(booking)
    args = {"booking_id": booking_id}
    if request.values.get("back"):
        args["back"] = request.values["back"]
    return _reschedule(booking, access == "staff", args, lambda: _after_change(access),
                       url_for("public.my_bookings") if access == "customer" else _after_change(access).location)


def _reschedule(booking, privileged, page_args, done, back_url):
    problem = bookings.change_problem(booking, g.settings, privileged)
    if problem:
        raise BookingError(problem, 403)
    alert, start = None, web.parse_start(request.values.get("start"))
    if request.method == "POST":
        if not start:
            abort(400, "Choose a time first.")
        try:
            new_token = bookings.reschedule(g.db, booking["id"], start, privileged)
        except BookingError as error:
            if error.status != 409:
                raise
            alert, start = error.message, None
        else:
            moved = bookings.get_booking(g.db, booking["id"])
            # A guest who moved their own booking gets a mail with the same link.
            pending = moved["status"] == "pending"
            web.notify(moved, "We received your new time. The salon still has to confirm it."
                       if pending else "Your appointment has a new time.", new_token or page_args.get("token"))
            flash("Your new time is in. The salon still has to confirm it." if pending else "The appointment is moved.")
            return done()
    service = bookings.get_service(g.db, booking["service_id"])
    if not service:
        raise BookingError("This service can't be rescheduled any more. Please contact the salon.")
    page = render_template(
        "reschedule.html", booking=booking, service=service, alert=alert, start=start and clock.iso(start),
        week=web.week_view(service, exclude_booking=booking["id"]), page_args=page_args, back_url=back_url,
    )
    return page, 409 if alert else 200
