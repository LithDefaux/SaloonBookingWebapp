"""Home page."""

from flask import Blueprint, g, render_template

from ...shared.formatting import day_ranges
from ..scheduling import service as scheduling
from . import service as catalog

bp = Blueprint("catalog", __name__, template_folder="templates")


@bp.get("/")
def home():
    activities = []
    for row in catalog.list_open_activities(g.db):
        services = catalog.list_services(g.db, row["id"])
        if not services:
            continue
        quickest = min(services, key=lambda s: s["duration_minutes"])
        activities.append({
            "row": row, "services": services, "quickest": quickest,
            "days": day_ranges(scheduling.working_days(g.db, row["specialist_id"])),
            "next": scheduling.next_free(g.db, g.settings, quickest, 3),
        })
    return render_template("catalog/home.html", activities=activities)
