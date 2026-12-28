"""Passwords, sessions, CSRF protection, role checks and rate limits."""

import functools
import hashlib
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from flask import abort, current_app, g, redirect, request, session, url_for

from .db import write_tx

_hasher = PasswordHasher()  # Argon2id
_DUMMY_HASH = _hasher.hash("no such account")
MIN_PASSWORD = 10


def hash_password(password):
    return _hasher.hash(password)


def verify_password(stored_hash, password):
    """Takes about the same time whether or not the account exists."""
    try:
        return _hasher.verify(stored_hash or _DUMMY_HASH, password) and bool(stored_hash)
    except (VerificationError, InvalidHashError):
        return False


def _fingerprint(user):
    # Ties a session to the current password, so changing it logs others out.
    return hashlib.sha256(user["password_hash"].encode()).hexdigest()[:16]


def log_in(user):
    session.clear()
    session["user_id"] = user["id"]
    session["pw"] = _fingerprint(user)
    session.permanent = True


def load_user():
    g.user = None
    user_id = session.get("user_id")
    if user_id is None:
        return
    user = g.db.execute("SELECT * FROM users WHERE id = ? AND is_active", (user_id,)).fetchone()
    if user and secrets.compare_digest(session.get("pw", ""), _fingerprint(user)):
        g.user = user
    else:
        session.clear()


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


def require(*roles):
    """Allow only logged-in users, optionally only those with one of the roles."""

    def wrap(view):
        @functools.wraps(view)
        def guarded(*args, **kwargs):
            if g.user is None:
                target = request.full_path.rstrip("?") if request.method == "GET" else None
                return redirect(url_for("public.login", next=target))
            if roles and g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)

        return guarded

    return wrap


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
