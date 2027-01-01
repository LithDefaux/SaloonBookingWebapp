"""Working hours and time off sql."""

from ...shared.booking_status import ACTIVE_SQL

SCHEMA = """
CREATE TABLE IF NOT EXISTS availability_rules (
    id INTEGER PRIMARY KEY,
    staff_id INTEGER NOT NULL REFERENCES users(id),
    day_of_week INTEGER NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    CHECK (start_time < end_time)
);
CREATE INDEX IF NOT EXISTS ix_rules_staff ON availability_rules (staff_id, day_of_week);
CREATE TABLE IF NOT EXISTS time_off (
    id INTEGER PRIMARY KEY,
    staff_id INTEGER REFERENCES users(id),    -- NULL: whole-salon holiday
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    CHECK (start_at < end_at)
);
"""


# working hours
def rules_for_day(con, staff_id, weekday):
    return con.execute(
        "SELECT start_time, end_time FROM availability_rules WHERE staff_id = ? AND day_of_week = ?",
        (staff_id, weekday)).fetchall()


def list_rules(con, staff_id):
    return con.execute(
        "SELECT * FROM availability_rules WHERE staff_id = ? ORDER BY start_time", (staff_id,)).fetchall()


def working_days(con, staff_id):
    """0 = Monday"""
    return [row[0] for row in con.execute(
        "SELECT DISTINCT day_of_week FROM availability_rules WHERE staff_id = ?", (staff_id,))]


def replace_rules(con, staff_id, rules):
    """rules: list of (weekday, start, end)"""
    con.execute("DELETE FROM availability_rules WHERE staff_id = ?", (staff_id,))
    con.executemany(
        "INSERT INTO availability_rules (staff_id, day_of_week, start_time, end_time) VALUES (?, ?, ?, ?)",
        [(staff_id, *rule) for rule in rules])


# time off, staff_id None = salon holiday
def time_off_between(con, staff_id, start_at, end_at):
    """Includes salon holidays."""
    return con.execute(
        "SELECT start_at, end_at FROM time_off WHERE (staff_id = ? OR staff_id IS NULL)"
        " AND start_at < ? AND end_at > ?", (staff_id, end_at, start_at)).fetchall()


def list_time_off(con, staff_id, ending_after):
    return con.execute(
        "SELECT * FROM time_off WHERE staff_id IS ? AND end_at > ? ORDER BY start_at",
        (staff_id, ending_after)).fetchall()


def add_time_off(con, staff_id, start_at, end_at, reason):
    con.execute("INSERT INTO time_off (staff_id, start_at, end_at, reason) VALUES (?, ?, ?, ?)",
                (staff_id, start_at, end_at, reason))


def delete_time_off(con, time_off_id, staff_id):
    con.execute("DELETE FROM time_off WHERE id = ? AND staff_id IS ?", (time_off_id, staff_id))


# taken times
def busy_periods(con, staff_id, start_at, end_at, exclude_booking):
    """Reads bookings table directly, importing bookings would be circular."""
    return con.execute(
        f"SELECT start_at, blocked_until FROM bookings WHERE staff_id = ? AND status IN {ACTIVE_SQL}"
        " AND start_at < ? AND blocked_until > ? AND id <> ?",
        (staff_id, end_at, start_at, exclude_booking)).fetchall()
