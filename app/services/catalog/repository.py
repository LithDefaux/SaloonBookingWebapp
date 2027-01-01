"""Activities and services sql."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS activities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    specialist_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY,
    activity_id INTEGER NOT NULL REFERENCES activities(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
    buffer_minutes INTEGER NOT NULL DEFAULT 0 CHECK (buffer_minutes >= 0),
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    price_is_placeholder INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1
);
"""
_SERVICE_SQL = (
    "SELECT s.*, a.name AS activity_name, a.specialist_id, u.name AS specialist_name FROM services s"
    " JOIN activities a ON a.id = s.activity_id JOIN users u ON u.id = a.specialist_id"
)
_BOOKABLE = " s.is_active AND a.is_active AND u.is_active"
_ACTIVITY_SQL = "SELECT a.*, u.name AS specialist_name FROM activities a JOIN users u ON u.id = a.specialist_id"


# bookable only
def get_service(con, service_id):
    return con.execute(f"{_SERVICE_SQL} WHERE s.id = ? AND {_BOOKABLE}", (service_id,)).fetchone()


def list_services(con, activity_id):
    return con.execute(
        f"{_SERVICE_SQL} WHERE a.id = ? AND {_BOOKABLE} ORDER BY s.id", (activity_id,)).fetchall()


def list_open_activities(con):
    return con.execute(f"{_ACTIVITY_SQL} WHERE a.is_active AND u.is_active ORDER BY a.id").fetchall()


# all, for admin
def list_activities(con):
    return con.execute(f"{_ACTIVITY_SQL} ORDER BY a.id").fetchall()


def list_all_services(con):
    return con.execute("SELECT * FROM services ORDER BY id").fetchall()


def list_specialists(con):
    return con.execute(
        "SELECT u.id, u.name, a.name AS activity_name FROM activities a JOIN users u ON u.id = a.specialist_id ORDER BY a.id"
    ).fetchall()


def list_possible_specialists(con):
    """Active team + their activity if any."""
    return con.execute(
        "SELECT u.id, u.name, a.id AS activity_id FROM users u LEFT JOIN activities a ON a.specialist_id = u.id"
        " WHERE u.role IN ('staff', 'admin') AND u.is_active ORDER BY u.name").fetchall()


def count_sample_prices(con):
    return con.execute("SELECT COUNT(*) FROM services WHERE is_active AND price_is_placeholder").fetchone()[0]


def get_activity(con, activity_id):
    return con.execute("SELECT * FROM activities WHERE id = ?", (activity_id,)).fetchone()


def get_any_service(con, service_id):
    """Also finds inactive ones."""
    return con.execute("SELECT * FROM services WHERE id = ?", (service_id,)).fetchone()


# write
def add_activity(con, name, specialist_id):
    return con.execute(
        "INSERT INTO activities (name, specialist_id) VALUES (?, ?)", (name, specialist_id)).lastrowid


def update_activity(con, activity_id, name, specialist_id, active):
    con.execute("UPDATE activities SET name = ?, specialist_id = ?, is_active = ? WHERE id = ?",
                (name, specialist_id, active, activity_id))


def add_service(con, activity_id, name, description, duration_minutes, buffer_minutes, price_cents, sample_price=False):
    con.execute(
        "INSERT INTO services (activity_id, name, description, duration_minutes, buffer_minutes,"
        " price_cents, price_is_placeholder) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (activity_id, name, description, duration_minutes, buffer_minutes, price_cents, int(sample_price)))


def update_service(con, service_id, name, description, duration_minutes, buffer_minutes, price_cents, sample_price, active):
    con.execute(
        "UPDATE services SET name = ?, description = ?, duration_minutes = ?, buffer_minutes = ?,"
        " price_cents = ?, price_is_placeholder = ?, is_active = ? WHERE id = ?",
        (name, description, duration_minutes, buffer_minutes, price_cents, int(sample_price), active, service_id))
