"""Test inbox, replaces real email."""

from flask import Blueprint, g, render_template

from ..shared import clock

SCHEMA = """
CREATE TABLE IF NOT EXISTS test_emails (
    id INTEGER PRIMARY KEY,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    sent_at TEXT NOT NULL
)
"""
bp = Blueprint("testsite", __name__, template_folder="templates")


def keep_email(to, subject, body):
    """Used instead of mail.send."""
    g.db.execute("INSERT INTO test_emails (recipient, subject, body, sent_at) VALUES (?, ?, ?, ?)",
                 (to, subject, body, clock.iso(clock.now())))


@bp.get("/test/inbox")
def inbox():
    emails = g.db.execute("SELECT * FROM test_emails ORDER BY id DESC LIMIT 100").fetchall()
    return render_template("testsite/inbox.html", emails=emails)
