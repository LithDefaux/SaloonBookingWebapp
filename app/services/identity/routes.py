"""Login, register, account."""

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for

from ...shared import forms
from ...shared.errors import FormError
from ...shared.security import rate_limit, safe_next
from . import service as identity
from .access import log_in, require

bp = Blueprint("identity", __name__, template_folder="templates")


def _landing(user):
    return url_for({"admin": "bookings_admin.overview", "staff": "scheduling.schedule"}.get(
        user["role"], "bookings.my_bookings"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        address = request.form.get("email", "").strip().lower()[:254]
        rate_limit(f"login:{request.remote_addr}", 30, 900)
        rate_limit(f"login:{request.remote_addr}:{address}", 6, 900)
        user = identity.authenticate(g.db, address, request.form.get("password", ""))
        if user:
            log_in(user)
            return redirect(safe_next(request.form.get("next"), _landing(user)))
        error = "The email or password is wrong."
    return render_template(
        "identity/login.html", error=error, next=request.values.get("next", "")), 401 if error else 200


@bp.route("/register", methods=["GET", "POST"])
def register():
    error = None
    if request.method == "POST":
        rate_limit(f"register:{request.remote_addr}", 10, 3600)
        try:
            user = identity.register(
                g.db, forms.text("name", "your name", limit=100), forms.email(),
                forms.text("phone", "the phone number", required=False, limit=40),
                identity.hash_new_password(request.form.get("password", "")))
        except FormError as problem:
            error = str(problem)
        else:
            log_in(user)
            return redirect(safe_next(request.form.get("next"), url_for("bookings.my_bookings")))
    return render_template(
        "identity/register.html", error=error, next=request.values.get("next", "")), 400 if error else 200


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("catalog.home"))


@bp.route("/account", methods=["GET", "POST"])
@require()
def account():
    error = None
    if request.method == "POST":
        try:
            if request.form.get("action") == "password":
                rate_limit(f"password:{g.user['id']}", 6, 900)
                log_in(identity.change_password(
                    g.db, g.user, request.form.get("current", ""), request.form.get("password", "")))
                flash("Your password is changed. Other devices are logged out.")
            else:
                identity.update_contact(
                    g.db, g.user["id"], forms.text("name", "your name", limit=100),
                    forms.text("phone", "the phone number", required=False, limit=40))
                flash("Your details are saved.")
            return redirect(url_for("identity.account"))
        except FormError as problem:
            error = str(problem)
    return render_template("identity/account.html", error=error), 400 if error else 200
