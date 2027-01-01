"""Booking states."""

LABELS = {"pending": "Waiting for confirmation", "confirmed": "Confirmed", "cancelled": "Cancelled",
          "completed": "Completed", "no_show": "No-show"}
ACTIVE = ("pending", "confirmed")  # these block time
ACTIVE_SQL = "('pending', 'confirmed')"
