"""From a day, a time and a time zone, as a form sends them, to one moment in UTC.

The person at the browser types the time their own clock will show. The browser says which
time zone that is (the small script sends its name), and the rest is done here, with the time
zone data of the image, so that every rule has a test. Nothing is guessed: a time that does not
exist on that day, one that comes twice, one that has passed, and a zone that is not known are
refused, each with its own sentence.
"""

import re
from datetime import UTC, date, datetime
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

# What a day field and a time field of a browser send, and nothing else. Python alone would
# also take "20270328", "2027-W12-7", "0900" and "09:00+02:00". The digits are written out:
# `\d` takes the digits of every alphabet
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CLOCK = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])(?::([0-5][0-9]))?")
_ZONE = re.compile(r"[A-Za-z0-9_+-]{1,40}(?:/[A-Za-z0-9_+-]{1,40}){0,2}")
# Names that some systems list and no browser sends: this machine's own zone, and a stand-in
_NOT_A_PLACE = frozenset({"localtime", "Factory"})
SHOWN_ZONE_LONGEST = 60


class StartRefusedError(Exception):
    """A start time the panel does not take. `key` names the sentence that says why, and
    `values` holds what that sentence names."""

    def __init__(self, key: str, **values: str) -> None:
        super().__init__(key)
        self.key = f"panel.error.start.{key}"
        self.values = values


@cache
def _zones() -> frozenset[str]:
    """Every zone name the image knows, read once: the image does not change while it runs.
    The list leaves out the folders `posix/` and `right/`, whose clocks count another way."""
    return frozenset(available_timezones()) - _NOT_A_PLACE


def known_zone(name: str) -> ZoneInfo | None:
    """The zone of a name a browser sent, or None. The name is checked against its shape and
    against the list before anything is opened: it comes from a form."""
    if _ZONE.fullmatch(name) is None or name not in _zones():
        return None
    return ZoneInfo(name)


def start_moment(day: str, clock: str, zone: str, now: datetime) -> datetime:
    """The moment in UTC at which the clocks of `zone` show `day` and `clock`.

    Raises `StartRefusedError` unless that is exactly one moment, and one that is still ahead
    of `now`."""
    if not zone:
        raise StartRefusedError("script")
    place = known_zone(zone)
    if place is None:
        raise StartRefusedError("zone", zone=zone[:SHOWN_ZONE_LONGEST])
    if _DAY.fullmatch(day) is None:
        raise StartRefusedError("day")
    try:
        on = date.fromisoformat(day)
    except ValueError as exc:  # 30 February
        raise StartRefusedError("day") from exc
    at = _CLOCK.fullmatch(clock)
    if at is None:
        raise StartRefusedError("time")
    typed = datetime(on.year, on.month, on.day, int(at[1]), int(at[2]), int(at[3] or 0))
    try:
        # On a night when the clocks change, one reading of a time is not enough: Python
        # answers for a time that does not exist, and picks one of two for a time that comes
        # twice. Both readings are taken, and each is carried back to see whether it is real
        moments = [typed.replace(tzinfo=place, fold=fold).astimezone(UTC) for fold in (0, 1)]
        real = [m for m in moments if m.astimezone(place).replace(tzinfo=None) == typed]
    except OverflowError as exc:  # the first or the last day of the calendar
        raise StartRefusedError("day") from exc
    if not real:
        raise StartRefusedError("gap", zone=zone)
    if real[0] != real[-1]:
        raise StartRefusedError("twice", zone=zone)
    if real[0] <= now:
        raise StartRefusedError("past", zone=zone, now=f"{now.astimezone(place):%Y-%m-%d %H:%M}")
    return real[0]
