"""Bookings sql."""

from ...shared.booking_status import ACTIVE_SQL

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    service_id INTEGER NOT NULL REFERENCES services(id),
    staff_id INTEGER NOT NULL REFERENCES users(id),
    customer_id INTEGER REFERENCES users(id), -- NULL: guest
    customer_name TEXT NOT NULL,
    customer_email TEXT NOT NULL,
    customer_phone TEXT NOT NULL DEFAULT '',
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    blocked_until TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'confirmed', 'cancelled', 'completed', 'no_show')),
    price_cents INTEGER NOT NULL,             -- price at the time of booking
    notes TEXT NOT NULL DEFAULT '',
    manage_token_hash TEXT UNIQUE,
    created_at TEXT NOT NULL,
    CHECK (start_at < end_at AND end_at <= blocked_until)
);
CREATE INDEX IF NOT EXISTS ix_bookings_staff ON bookings (staff_id, start_at);
CREATE INDEX IF NOT EXISTS ix_bookings_customer ON bookings (customer_id, start_at);
"""
_BOOKING_SQL = (
    "SELECT b.*, s.name AS service_name, s.activity_id, u.name AS staff_name FROM bookings b"
    " JOIN services s ON s.id = b.service_id JOIN users u ON u.id = b.staff_id"
)


# find bookings
def get_booking(con, booking_id):
    return con.execute(f"{_BOOKING_SQL} WHERE b.id = ?", (booking_id,)).fetchone()


def get_by_token_hash(con, token_hash, ending_after):
    return con.execute(
        f"{_BOOKING_SQL} WHERE b.manage_token_hash = ? AND b.end_at > ?", (token_hash, ending_after)).fetchone()


def list_for_customer(con, customer_id):
    return con.execute(f"{_BOOKING_SQL} WHERE b.customer_id = ? ORDER BY b.start_at", (customer_id,)).fetchall()


def list_for_staff(con, staff_id, start_at, end_at):
    return con.execute(
        f"{_BOOKING_SQL} WHERE b.staff_id = ? AND b.start_at >= ? AND b.start_at < ? ORDER BY b.start_at",
        (staff_id, start_at, end_at)).fetchall()


def list_between(con, start_at, end_at):
    """Skips cancelled."""
    return con.execute(
        f"{_BOOKING_SQL} WHERE b.start_at >= ? AND b.start_at < ? AND b.status <> 'cancelled'"
        " ORDER BY b.start_at", (start_at, end_at)).fetchall()


def search(con, start_at, *, staff_id=None, status=None, limit):
    where, params = ["b.start_at >= ?"], [start_at]
    if staff_id:
        where.append("b.staff_id = ?")
        params.append(staff_id)
    if status:
        where.append("b.status = ?")
        params.append(status)
    return con.execute(
        f"{_BOOKING_SQL} WHERE {' AND '.join(where)} ORDER BY b.start_at LIMIT ?", (*params, limit)).fetchall()


def list_active_after(con, start_at, *, activity_id=None, service_id=None, staff_id=None):
    where, params = "", [start_at]
    for column, value in (("s.activity_id", activity_id), ("b.service_id", service_id), ("b.staff_id", staff_id)):
        if value is not None:
            where += f" AND {column} = ?"
            params.append(value)
    return con.execute(
        f"{_BOOKING_SQL} WHERE b.status IN {ACTIVE_SQL} AND b.start_at > ?{where} ORDER BY b.start_at",
        params).fetchall()


def count_upcoming(con, start_at, *, pending_only=False):
    statuses = "('pending')" if pending_only else ACTIVE_SQL
    return con.execute(
        f"SELECT COUNT(*) FROM bookings WHERE status IN {statuses} AND start_at > ?", (start_at,)).fetchone()[0]


# overlaps
def staff_is_busy(con, staff_id, start_at, blocked_until, exclude_booking):
    return con.execute(
        f"SELECT 1 FROM bookings WHERE staff_id = ? AND status IN {ACTIVE_SQL}"
        " AND start_at < ? AND blocked_until > ? AND id <> ?",
        (staff_id, blocked_until, start_at, exclude_booking)).fetchone() is not None


def customer_is_busy(con, customer_id, start_at, end_at, exclude_booking):
    return con.execute(
        f"SELECT 1 FROM bookings WHERE customer_id = ? AND status IN {ACTIVE_SQL}"
        " AND start_at < ? AND end_at > ? AND id <> ?",
        (customer_id, end_at, start_at, exclude_booking)).fetchone() is not None


# write
def add_booking(con, **values):
    """Column names must come from code, never from a form."""
    return con.execute(
        f"INSERT INTO bookings ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
        tuple(values.values())).lastrowid


def update_times(con, booking_id, start_at, end_at, blocked_until, status):
    con.execute("UPDATE bookings SET start_at = ?, end_at = ?, blocked_until = ?, status = ? WHERE id = ?",
                (start_at, end_at, blocked_until, status, booking_id))


def update_status(con, booking_id, status):
    con.execute("UPDATE bookings SET status = ? WHERE id = ?", (status, booking_id))


def update_token_hash(con, booking_id, token_hash):
    con.execute("UPDATE bookings SET manage_token_hash = ? WHERE id = ?", (token_hash, booking_id))
