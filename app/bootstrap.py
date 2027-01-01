"""Db setup on start: tables, seed data, first admin."""

import os

from .services.bookings import repository as bookings_table
from .services.catalog import repository as catalog_tables
from .services.catalog import service as catalog
from .services.identity import repository as identity_table
from .services.identity import service as identity
from .services.scheduling import repository as scheduling_tables
from .services.scheduling import service as scheduling
from .services.settings import repository as settings_table
from .services.settings import service as settings
from .shared import db, security

SCHEMAS = [module.SCHEMA for module in (
    identity_table, catalog_tables, scheduling_tables, bookings_table, settings_table, security)]

# Everything below is starting data. After the first start it lives in the
# database and is edited in the admin area.
SEED = [
    {
        "activity": "Hair styling", "specialist": "Hair stylist", "email": "hair@salon.example",
        "days": [1, 2, 3, 4, 5], "hours": [("09:00", "13:00"), ("14:00", "18:00")],
        "services": [
            ("Haircut and styling", "Wash, cut and blow-dry.", 45, 10, 12000),
            ("Hair coloring", "Full color, rinse and finish.", 120, 15, 35000),
        ],
    },
    {
        "activity": "Massage", "specialist": "Massage therapist", "email": "massage@salon.example",
        "days": [0, 1, 2, 3, 4], "hours": [("12:00", "16:00"), ("16:30", "20:00")],
        "services": [
            ("Relaxation massage", "Slow, full-body massage.", 60, 15, 18000),
            ("Back and neck massage", "Focused work on back, neck and shoulders.", 30, 15, 10000),
        ],
    },
    {
        "activity": "Nail care", "specialist": "Nail technician", "email": "nails@salon.example",
        "days": [0, 2, 4, 5], "hours": [("10:00", "14:00"), ("14:30", "18:00")],
        "services": [
            ("Manicure", "Shape, cuticle care and polish.", 45, 10, 9000),
            ("Pedicure", "Soak, shape, foot care and polish.", 60, 10, 13000),
        ],
    },
]


def initialise(path, fill_test_site=None):
    """Create the schema, seed an empty database and make sure an admin exists.
    Safe to run on every start. A test site has its own database, filled by
    fill_test_site; real and test sites refuse to open each other's."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    con = db.connect(path)
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript("".join(SCHEMAS))
    with db.write_tx(con):
        if settings.is_new_site(con):
            settings.save_settings(con, settings.DEFAULT_SETTINGS)
            _seed(con)
        elif bool(settings.get_settings(con).get("test_site")) != bool(fill_test_site):
            raise SystemExit(f"{path} belongs to a {'real' if fill_test_site else 'test'} site. Use another DATABASE_PATH.")
        if not fill_test_site:
            _bootstrap_admin(con)
    if fill_test_site:
        fill_test_site(con, identity.hash_password)
    con.close()


def _seed(con):
    for item in SEED:
        staff_id = identity.add_user(con, item["specialist"], item["email"], "staff")
        activity_id = catalog.add_activity(con, item["activity"], staff_id)
        for values in item["services"]:
            catalog.add_service(con, activity_id, *values, sample_price=True)
        scheduling.replace_rules(
            con, staff_id, [(day, start, end) for day in item["days"] for start, end in item["hours"]])


def _bootstrap_admin(con):
    if identity.admin_exists(con):
        return
    email = os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "").strip().lower()
    password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD", "")
    if not email or not password:
        print("No admin exists. Set BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD, then restart.", flush=True)
        return
    if len(password) < identity.MIN_PASSWORD:
        raise SystemExit(f"BOOTSTRAP_ADMIN_PASSWORD must have at least {identity.MIN_PASSWORD} characters.")
    if identity.email_exists(con, email):
        raise SystemExit("BOOTSTRAP_ADMIN_EMAIL already belongs to a customer or staff account. Use another address.")
    identity.add_user(con, "Admin", email, "admin", password_hash=identity.hash_password(password))
