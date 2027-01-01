"""Week timetable for the template."""

from datetime import timedelta

from flask import g, request

from ...shared import clock, forms
from ...shared.formatting import fmt_time, local, today
from . import service as scheduling


def week_view(service, *, exclude_booking=0):
    """Everything the timetable macro needs for the week and day in the query string."""
    first_free = scheduling.next_free(g.db, g.settings, service, exclude_booking=exclude_booking)
    default = local(first_free[0]).date() if first_free else today()
    last = today() + timedelta(days=g.settings["booking_horizon_days"])
    asked = forms.parse_day(request.args.get("day"), default)
    asked = min(max(asked, today()), last)
    monday = asked - timedelta(days=asked.weekday())
    days, hours = [], set()
    for offset in range(7):
        day = monday + timedelta(days=offset)
        shown, free = scheduling.day_slots(g.db, g.settings, service, day, exclude_booking=exclude_booking)
        free = set(free)
        by_hour = {}
        for start in shown:
            by_hour.setdefault(local(start).hour, []).append((clock.iso(start), fmt_time(start), start in free))
        hours.update(by_hour)
        days.append({"date": day, "hours": by_hour, "free": len(free)})
    selected = asked
    if not request.args.get("day") or not days[asked.weekday()]["free"]:
        selected = next((d["date"] for d in days if d["free"] and d["date"] >= asked), asked)
    return {
        "days": days,
        "hours": list(range(min(hours), max(hours) + 1)) if hours else [],
        "selected": selected,
        "previous": monday - timedelta(days=1) if monday > today() else None,
        "next": monday + timedelta(days=7) if monday + timedelta(days=7) <= last else None,
        "first_free": first_free[0] if first_free else None,
    }
