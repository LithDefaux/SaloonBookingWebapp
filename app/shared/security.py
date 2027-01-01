"""CSRF, safe redirects, rate limits."""

import secrets
import time

from flask import abort, current_app, g, request, session

from .db import write_tx

SCHEMA = """
CREATE TABLE IF NOT EXISTS rate_events (
    bucket TEXT NOT NULL,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rate ON rate_events (bucket, at);
"""


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def check_csrf():
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    sent = request.form.get("csrf", "")
    if not secrets.compare_digest(sent.encode(), session.get("csrf", "").encode()) or not sent:
        abort(400, "This form has expired. Go back, reload the page and try again.")


def safe_next(target, fallback):
    """Only follow redirects to a path on this site."""
    if target and target.startswith("/") and not target.startswith(("//", "/\\")) and target.isprintable():
        return target
    return fallback


def rate_limit(bucket, limit, seconds):
    """Count one attempt; refuse with 429 once there are more than `limit` in the period."""
    if not current_app.config["RATE_LIMITS"]:
        return
    now = int(time.time())
    with write_tx(g.db):
        g.db.execute("DELETE FROM rate_events WHERE at < ?", (now - 86400,))
        used = g.db.execute(
            "SELECT COUNT(*) FROM rate_events WHERE bucket = ? AND at > ?", (bucket, now - seconds)
        ).fetchone()[0]
        if used < limit:
            g.db.execute("INSERT INTO rate_events (bucket, at) VALUES (?, ?)", (bucket, now))
    if used >= limit:
        abort(429)
