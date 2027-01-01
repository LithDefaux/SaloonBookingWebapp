"""Pick a time, book, move, cancel."""

from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from ...shared import clock, forms
from ...shared.booking_status import ACTIVE, LABELS
from ...shared.errors import FormError
from ...shared.security import rate_limit, safe_next
from ..catalog import service as catalog
from ..identity.access import require
from ..notifications.service import notify
from ..scheduling.timetable import week_view
from . import service as bookings
from .service import BookingError

bp = Blueprint("bookings", __name__, template_folder="templates")


@bp.get("/activities/<int:activity_id>")
def activity(activity_id):
    return _activity_page(activity_id, request.args.get("service", type=int))


def _activity_page(activity_id, service_id, alert=None):
    services = catalog.list_services(g.db, activity_id)
    if not services:
        abort(404)
    service = next((s for s in services if s["id"] == service_id), services[0])
    return render_template(
        "bookings/activity.html", services=services, service=service, week=week_view(service), alert=alert,
    )


@bp.route("/book", methods=["GET", "POST"])
def book():
    service = catalog.get_service(g.db, request.values.get("service", type=int))
    start = forms.parse_start(request.values.get("start"))
    if not service or not start:
        return redirect(url_for("catalog.home"))
    on_behalf = g.user is not None and g.user["role"] in ("staff", "admin")
    error = None

    if request.method == "POST":
        for_client = on_behalf and request.form.get("who") == "client"
        for_self = on_behalf and not for_client  # staff booking for themselves: use their account
        if not on_behalf:
            rate_limit(f"book:{request.remote_addr}", 10, 3600)
        try:
            contact = {
                "name": g.user["name"] if for_self else forms.text("name", "your name", limit=100),
                "email": g.user["email"] if for_self else forms.email(),
                "phone": forms.text("phone", "the phone number", required=False, limit=40),
                "notes": forms.text("notes", "the note", required=False, limit=500, multiline=True),
            }
            if g.user and not for_client:
                contact["email"] = g.user["email"]
        except FormError as problem:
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
            notify(booking, "We received your booking request. The salon will confirm it."
                   if pending else "Your appointment is booked.", token)
            flash("Your request is in. The salon still has to confirm it." if pending else "Your appointment is booked.")
            return redirect(url_for("bookings.manage", token=token) if token else url_for("bookings.my_bookings"))

    details = request.form if request.method == "POST" else session.get("contact") or (g.user if not on_behalf else None) or {}
    end = clock.iso(start + timedelta(minutes=service["duration_minutes"]))
    return render_template(
        "bookings/book.html", service=service, start=clock.iso(start), end=end, details=details,
        on_behalf=on_behalf, error=error, note=details["notes"] if "notes" in details.keys() else "", cutoff=g.settings["cancellation_cutoff_hours"],
        locked=start - clock.now() < timedelta(hours=g.settings["cancellation_cutoff_hours"]),
    ), 400 if error else 200


# --- managing a booking ----------------------------------------------------

@bp.get("/my/bookings")
@require()
def my_bookings():
    rows = bookings.list_for_customer(g.db, g.user["id"])
    now = clock.iso(clock.now())
    upcoming = [r for r in rows if r["end_at"] > now and r["status"] in ACTIVE]
    past = [r for r in reversed(rows) if r not in upcoming]
    problems = {r["id"]: bookings.change_problem(r, g.settings, False) for r in upcoming}
    return render_template("bookings/my_bookings.html", upcoming=upcoming, past=past, problems=problems)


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
    return bookings.get_by_token(g.db, token) or abort(404, "This link has expired or is wrong.")


def _after_change(access):
    if access == "customer":
        return redirect(url_for("bookings.my_bookings"))
    fallback = url_for("bookings_admin.all_bookings" if g.user["role"] == "admin" else "scheduling.schedule")
    return redirect(safe_next(request.values.get("back"), fallback))


@bp.get("/manage/<token>")
def manage(token):
    booking = _by_token(token)
    return render_template("bookings/manage.html", booking=booking, token=token,
                           problem=bookings.change_problem(booking, g.settings, False))


@bp.post("/manage/<token>/cancel")
def manage_cancel(token):
    booking = _by_token(token)
    bookings.cancel(g.db, booking["id"], False)
    notify(booking, "Your appointment is cancelled.")
    flash("Your appointment is cancelled.")
    return redirect(url_for("bookings.manage", token=token))


@bp.route("/manage/<token>/reschedule", methods=["GET", "POST"])
def manage_reschedule(token):
    return _reschedule(_by_token(token), False, {"token": token},
                       lambda: redirect(url_for("bookings.manage", token=token)), url_for("bookings.manage", token=token))


@bp.post("/bookings/<int:booking_id>/cancel")
@require()
def cancel(booking_id):
    booking = bookings.get_booking(g.db, booking_id)
    access = _access(booking)
    bookings.cancel(g.db, booking_id, access == "staff")
    notify(booking, "Your appointment is cancelled.")
    flash("The booking is cancelled and its time is free again.")
    return _after_change(access)


@bp.route("/bookings/<int:booking_id>/reschedule", methods=["GET", "POST"])
@require()
def reschedule(booking_id):
    booking = bookings.get_booking(g.db, booking_id)
    access = _access(booking)
    args = {"booking_id": booking_id}
    if request.values.get("back"):
        args["back"] = request.values["back"]
    return _reschedule(booking, access == "staff", args, lambda: _after_change(access),
                       url_for("bookings.my_bookings") if access == "customer" else _after_change(access).location)


def _reschedule(booking, privileged, page_args, done, back_url):
    problem = bookings.change_problem(booking, g.settings, privileged)
    if problem:
        raise BookingError(problem, 403)
    alert, start = None, forms.parse_start(request.values.get("start"))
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
            notify(moved, "We received your new time. The salon still has to confirm it."
                   if pending else "Your appointment has a new time.", new_token or page_args.get("token"))
            flash("Your new time is in. The salon still has to confirm it." if pending else "The appointment is moved.")
            return done()
    service = catalog.get_service(g.db, booking["service_id"])
    if not service:
        raise BookingError("This service can't be rescheduled any more. Please contact the salon.")
    page = render_template(
        "bookings/reschedule.html", booking=booking, service=service, alert=alert, start=start and clock.iso(start),
        week=week_view(service, exclude_booking=booking["id"]), page_args=page_args, back_url=back_url,
    )
    return page, 409 if alert else 200


@bp.post("/staff/bookings/<int:booking_id>/status")
@require("staff", "admin")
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
        notify(booking, "The salon confirmed your appointment." + hint)
    flash(f"{booking['customer_name']}: {LABELS[status].lower()}.")
    return redirect(safe_next(request.form.get("back"), url_for("scheduling.schedule")))
