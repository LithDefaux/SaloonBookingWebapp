"""Login sessions, role checks."""

import functools
import hashlib
import secrets

from flask import Blueprint, abort, g, redirect, request, session, url_for

from . import service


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
    user = service.get_active_user(g.db, user_id)
    if user and secrets.compare_digest(session.get("pw", ""), _fingerprint(user)):
        g.user = user
    else:
        session.clear()


def require(*roles):
    """Allow only logged-in users, optionally only those with one of the roles."""

    def wrap(view):
        @functools.wraps(view)
        def guarded(*args, **kwargs):
            if g.user is None:
                target = request.full_path.rstrip("?") if request.method == "GET" else None
                return redirect(url_for("identity.login", next=target))
            if roles and g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)

        return guarded

    return wrap


@require("admin")
def _admins_only():
    """Guards all admin routes."""


def admin_blueprint(name, import_name):
    """Admin only. Name ends in _admin so base.html shows the tabs."""
    assert name.endswith("_admin")
    blueprint = Blueprint(name, import_name, url_prefix="/admin", template_folder="templates")
    blueprint.before_request(_admins_only)
    return blueprint
