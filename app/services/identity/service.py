"""Accounts, passwords, team."""

import sqlite3

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from ...shared import clock
from ...shared.db import write_tx
from ...shared.errors import FormError, NotFoundError
from . import repository
from .repository import (  # noqa: F401
    admin_exists, email_exists, get_active_user, get_member, get_user, is_active_member, list_staff_without_login,
    list_team, list_team_names, update_contact,
)

_hasher = PasswordHasher()  # Argon2id
_DUMMY_HASH = _hasher.hash("no such account")
MIN_PASSWORD = 10


def hash_password(password):
    return _hasher.hash(password)


def hash_new_password(password):
    if len(password) < MIN_PASSWORD:
        raise FormError(f"Use a password with at least {MIN_PASSWORD} characters.")
    if len(password) > 200:
        raise FormError("Use a password with at most 200 characters.")
    return hash_password(password)


def verify_password(stored_hash, password):
    """Takes about the same time whether or not the account exists."""
    try:
        return _hasher.verify(stored_hash or _DUMMY_HASH, password) and bool(stored_hash)
    except (VerificationError, InvalidHashError):
        return False


def authenticate(con, email, password):
    """User or None."""
    user = repository.get_active_by_email(con, email)
    return user if verify_password(user["password_hash"] if user else "", password) else None


def add_user(con, name, email, role, *, phone="", password_hash=""):
    return repository.add_user(con, name, email, role, clock.iso(clock.now()), phone=phone, password_hash=password_hash)


def register(con, name, email, phone, password_hash):
    try:
        user_id = add_user(con, name, email, "customer", phone=phone, password_hash=password_hash)
    except sqlite3.IntegrityError:
        raise FormError("There is already an account with that email. Log in instead.") from None
    return get_user(con, user_id)


def change_password(con, user, current, new):
    """Returns the updated user."""
    if not verify_password(user["password_hash"], current):
        raise FormError("The current password is wrong.")
    repository.update_password(con, user["id"], hash_new_password(new))
    return get_user(con, user["id"])


def add_member(con, name, email, phone, password_hash, role):
    try:
        add_user(con, name, email, role, phone=phone, password_hash=password_hash or "")
    except sqlite3.IntegrityError:
        raise FormError("Another account already uses that email.") from None


def update_member(con, user_id, name, email, phone, password_hash, active, *, acting_user_id, check_unused):
    """password_hash None = keep current. check_unused(con) raises if bookings are in the way."""
    try:
        with write_tx(con):
            current = get_member(con, user_id)
            if not current:
                raise NotFoundError
            if user_id == acting_user_id:
                if not active:
                    raise FormError("You can't deactivate your own account.")
                if password_hash:
                    raise FormError("Change your own password on the Account page.")
            elif current["is_active"] and not active:
                check_unused(con)
            repository.update_member(con, user_id, name, email, phone, password_hash or current["password_hash"], active)
    except sqlite3.IntegrityError:
        raise FormError("Another account already uses that email.") from None
