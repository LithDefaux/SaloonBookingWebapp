"""Application factory. Run with: gunicorn 'app.main:create_app()'"""

import os
import secrets
from datetime import timedelta

from flask import Flask, g, render_template, request
from markupsafe import Markup
from werkzeug.exceptions import HTTPException, NotFound
from werkzeug.middleware.proxy_fix import ProxyFix

from . import bootstrap
from .services.bookings import admin_routes as bookings_admin
from .services.bookings import routes as bookings
from .services.bookings.service import BookingError
from .services.catalog import admin_routes as catalog_admin
from .services.catalog import routes as catalog
from .services.identity import access
from .services.identity import admin_routes as identity_admin
from .services.identity import routes as identity
from .services.notifications import mail
from .services.scheduling import routes as scheduling
from .services.settings import routes as settings
from .services.settings.service import get_settings, is_new_site
from .shared import booking_status, clock, db, formatting, security
from .shared.errors import NotFoundError
from .testsite import data as testsite
from .testsite import inbox

BLUEPRINTS = (
    catalog.bp, bookings.bp, identity.bp, scheduling.bp,
    bookings_admin.admin_bp, catalog_admin.admin_bp, identity_admin.admin_bp, settings.admin_bp,
)


def _secret_key(data_dir):
    """SECRET_KEY, or a random key kept next to the database."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = os.path.join(data_dir, "secret_key")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        with open(path) as file:
            return file.read()
    key = secrets.token_hex(32)
    with os.fdopen(descriptor, "w") as file:
        file.write(key)
    return key


def create_app(**overrides):
    app = Flask(__name__)
    database = overrides.get("DATABASE") or os.environ.get("DATABASE_PATH", "/data/salon.db")
    base_url = (os.environ.get("BASE_URL") or "http://localhost:8000").rstrip("/")
    test_mode = os.environ.get("TEST_MODE") == "1"
    if test_mode:
        testsite.check_address(base_url)
    bootstrap.initialise(database, testsite.fill if test_mode else None)
    app.config.update(
        DATABASE=database,
        BASE_URL=base_url,
        SECRET_KEY=_secret_key(os.path.dirname(os.path.abspath(database))),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=base_url.startswith("https://"),
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
        MAX_CONTENT_LENGTH=256 * 1024,
        RATE_LIMITS=not test_mode,
        TEST_MODE=test_mode,
        SEND_EMAIL=inbox.keep_email if test_mode else mail.send,
    )
    app.config.update(overrides)
    if os.environ.get("TRUST_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    @app.before_request
    def open_request():
        if request.endpoint in ("static", "healthz"):
            return
        g.db = db.connect(app.config["DATABASE"])
        g.settings = get_settings(g.db)
        access.load_user()
        security.check_csrf()

    @app.teardown_request
    def close_request(_error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.after_request
    def headers(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'none'; object-src 'none';"
            " base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/healthz")
    def healthz():
        connection = db.connect(app.config["DATABASE"])
        try:
            is_new_site(connection)
        finally:
            connection.close()
        return "ok"

    messages = {
        403: ("You can't open this page", "Your account doesn't have access to it."),
        404: ("Page not found", "The link may be old or mistyped."),
        405: ("That didn't work", "Go back and try again."),
        413: ("That was too much text", "Go back and shorten it."),
        429: ("Too many attempts", "Wait a while, then try again."),
        500: ("Something went wrong", "It wasn't you. Try again in a moment."),
    }

    @app.errorhandler(HTTPException)
    def http_error(error):
        title, detail = messages.get(error.code, ("That didn't work", error.description))
        ready = "db" in g and "settings" in g and "user" in g
        template = "error.html" if ready else "error_plain.html"
        return render_template(template, title=title, detail=detail), error.code

    @app.errorhandler(NotFoundError)
    def not_found(_error):
        return http_error(NotFound())

    @app.errorhandler(BookingError)
    def booking_error(error):
        return render_template("error.html", title="That didn't work", detail=error.message), error.status

    def csrf_field():
        return Markup('<input type="hidden" name="csrf" value="{}">').format(security.csrf_token())

    app.jinja_env.globals.update(csrf=csrf_field, iso=clock.iso, DAYS=formatting.DAYS,
                                 STATUS_LABELS=booking_status.LABELS)
    app.jinja_env.filters.update(
        day=formatting.fmt_day, time=formatting.fmt_time, money=formatting.fmt_money, minutes=formatting.fmt_minutes, local=formatting.local,
        last_day=formatting.last_day,
    )
    for blueprint in BLUEPRINTS:
        app.register_blueprint(blueprint)
    if test_mode:
        app.register_blueprint(inbox.bp)
        app.jinja_env.globals.update(TEST_ACCOUNTS=testsite.ACCOUNTS, TEST_PASSWORD=testsite.PASSWORD)
    return app
