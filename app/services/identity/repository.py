"""Users sql."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    phone TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL DEFAULT '',   -- empty: cannot log in until an admin sets a password
    role TEXT NOT NULL CHECK (role IN ('customer', 'staff', 'admin')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
"""
_TEAM = "role IN ('staff', 'admin')"


def get_user(con, user_id):
    return con.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_active_user(con, user_id):
    return con.execute("SELECT * FROM users WHERE id = ? AND is_active", (user_id,)).fetchone()


def get_active_by_email(con, email):
    return con.execute("SELECT * FROM users WHERE email = ? AND is_active", (email,)).fetchone()


def get_member(con, user_id):
    return con.execute(f"SELECT * FROM users WHERE id = ? AND {_TEAM}", (user_id,)).fetchone()


def is_active_member(con, user_id):
    return con.execute(f"SELECT 1 FROM users WHERE id = ? AND {_TEAM} AND is_active", (user_id,)).fetchone() is not None


def email_exists(con, email):
    return con.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone() is not None


def admin_exists(con):
    return con.execute("SELECT 1 FROM users WHERE role = 'admin'").fetchone() is not None


def list_team(con):
    """Team + activity, inactive last."""
    return con.execute(
        "SELECT u.*, a.name AS activity_name FROM users u LEFT JOIN activities a ON a.specialist_id = u.id"
        " WHERE u.role IN ('staff', 'admin') ORDER BY u.is_active DESC, u.role DESC, u.id").fetchall()


def list_team_names(con):
    return con.execute(f"SELECT id, name FROM users WHERE {_TEAM} ORDER BY name").fetchall()


def list_staff_without_login(con):
    return con.execute(
        "SELECT name FROM users WHERE role = 'staff' AND is_active AND password_hash = ''").fetchall()


def add_user(con, name, email, role, created_at, *, phone="", password_hash=""):
    return con.execute(
        "INSERT INTO users (name, email, phone, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (name, email, phone, password_hash, role, created_at),
    ).lastrowid


def update_contact(con, user_id, name, phone):
    con.execute("UPDATE users SET name = ?, phone = ? WHERE id = ?", (name, phone, user_id))


def update_password(con, user_id, password_hash):
    con.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))


def update_member(con, user_id, name, email, phone, password_hash, active):
    con.execute(
        "UPDATE users SET name = ?, email = ?, phone = ?, password_hash = ?, is_active = ? WHERE id = ?",
        (name, email, phone, password_hash, active, user_id))
