"""Time helpers. Stored times are always 'YYYY-MM-DDTHH:MM:SSZ' in UTC, so they
sort and compare correctly as text."""

from datetime import datetime, timedelta, timezone

UTC = timezone.utc


def now():
    return datetime.now(UTC).replace(microsecond=0)


def iso(value):
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def local_to_utc(naive, tz, *, end=False):
    """Convert a salon wall-clock time to UTC.

    A time skipped by a daylight saving change becomes the moment of the change.
    A time that happens twice means its first occurrence, or its last when it
    ends a period, so that a period always covers all of its real minutes.
    """
    first = naive.replace(tzinfo=tz, fold=0)
    second = naive.replace(tzinfo=tz, fold=1)
    exists = first.astimezone(UTC).astimezone(tz).replace(tzinfo=None) == naive
    if exists:
        return (second if end else first).astimezone(UTC)
    # In a gap fold=1 lands just before the change and fold=0 just after it.
    moment = second.astimezone(UTC)
    offset = moment.astimezone(tz).utcoffset()
    while moment.astimezone(tz).utcoffset() == offset:
        moment += timedelta(minutes=1)
    return moment
