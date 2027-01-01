"""Settings sql."""

import json

SCHEMA = """
CREATE TABLE IF NOT EXISTS business_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def load(con):
    return {row["key"]: json.loads(row["value"]) for row in con.execute("SELECT key, value FROM business_settings")}


def save(con, values):
    con.executemany(
        "INSERT INTO business_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        [(key, json.dumps(value)) for key, value in values.items()],
    )
