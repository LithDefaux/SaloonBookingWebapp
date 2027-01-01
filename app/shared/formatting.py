"""Show values in salon time and currency."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import g

from . import clock

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


# salon time
def salon_tz():
    return ZoneInfo(g.settings["timezone"])


def today():
    return clock.now().astimezone(salon_tz()).date()


def local(value):
    return (clock.parse(value) if isinstance(value, str) else value).astimezone(salon_tz())


def day_start(day):
    """Start of a salon day in UTC."""
    return clock.local_to_utc(datetime.combine(day, time.min), salon_tz())


# text
def fmt_time(value):
    moment = local(value)
    shown = f"{moment:%H:%M}"
    # When clocks go back an hour happens twice; say which one is meant.
    if moment.replace(fold=0).utcoffset() != moment.replace(fold=1).utcoffset():
        shown += f" {moment:%Z}"
    return shown


def fmt_day(value, year=False):
    day = value if isinstance(value, date) and not isinstance(value, datetime) else local(value).date()
    shown = f"{DAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}"
    return f"{shown} {day.year}" if year or day.year != today().year else shown


def last_day(end):
    """The last date a period covers. A holiday ends at midnight, which is already the next day."""
    return (local(end) - timedelta(seconds=1)).date()


def fmt_money(cents):
    amount = f"{cents // 100:,}" if cents % 100 == 0 else f"{cents / 100:,.2f}"
    return f"{amount} {g.settings['currency']}"


def fmt_minutes(minutes):
    hours, rest = divmod(minutes, 60)
    return " ".join(filter(None, [f"{hours} h" if hours else "", f"{rest} min" if rest else ""]))


def day_ranges(days):
    """[1,2,3,4,5] -> 'Tuesday to Saturday'; [0,2] -> 'Monday, Wednesday'."""
    runs = []
    for day in sorted(set(days)):
        if runs and day == runs[-1][-1] + 1:
            runs[-1].append(day)
        else:
            runs.append([day])
    parts = []
    for run in runs:
        if len(run) > 2:
            parts.append(f"{DAYS[run[0]]} to {DAYS[run[-1]]}")
        else:
            parts.extend(DAYS[day] for day in run)
    return ", ".join(parts)
