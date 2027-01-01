"""Customer emails."""

from flask import current_app, g, url_for

from ...shared.formatting import fmt_day, fmt_money, fmt_time


def notify(booking, headline, token=None):
    """Email the customer about their booking. Links use BASE_URL, never the
    request's Host header, which a visitor controls."""
    base = current_app.config["BASE_URL"]
    lines = [
        f"Hello {booking['customer_name']},", "", headline, "",
        f"{booking['service_name']} with {booking['staff_name']}",
        f"{fmt_day(booking['start_at'], year=True)}, {fmt_time(booking['start_at'])}"
        f" to {fmt_time(booking['end_at'])} ({g.settings['timezone']})",
        f"Price: {fmt_money(booking['price_cents'])}",
    ]
    if token:
        lines += ["", "View, move or cancel this booking:", base + url_for("bookings.manage", token=token),
                  "Anyone with this link can change the booking. It stops working after the appointment."]
    elif booking["customer_id"]:
        lines += ["", "Your bookings: " + base + url_for("bookings.my_bookings")]
    lines += ["", g.settings["salon_name"]]
    # real email or test inbox, set in main.py
    current_app.config["SEND_EMAIL"](
        booking["customer_email"], f"{g.settings['salon_name']}: {booking['service_name']}", "\n".join(lines))
