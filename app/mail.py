"""Outgoing email. Without SMTP_HOST, messages are printed to stdout instead.
A test site never sends anything: its messages go to the test inbox page."""

import os
import smtplib
import threading
from email.message import EmailMessage

from flask import current_app

from . import testsite


def send(to, subject, body):
    if current_app.config["TEST_MODE"]:
        testsite.keep_email(to, subject, body)
        return
    host = os.environ.get("SMTP_HOST")
    if not host:
        print(f"--- EMAIL (SMTP is not configured, nothing was sent)\nTo: {to}\nSubject: {subject}\n\n{body}\n---", flush=True)
        return
    message = EmailMessage()
    message["From"] = os.environ.get("MAIL_FROM") or os.environ.get("SMTP_USER", "")
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    threading.Thread(target=_deliver, args=(host, message)).start()


def _deliver(host, message):
    try:
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=15) as smtp:
            if os.environ.get("SMTP_STARTTLS", "1") == "1":
                smtp.starttls()
            if os.environ.get("SMTP_USER"):
                smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as error:
        print(f"Email could not be sent: {error!r}", flush=True)
