"""From what a person types to one moment in UTC, and the nights on which the clocks change.

The dates are those of 2027: in Madrid the clocks go from 02:00 to 03:00 on 28 March and from
03:00 back to 02:00 on 31 October. The Canaries change at the same moment, one hour earlier
on their own clocks. Only today's zone names are used: a laptop and CI do not know the old
ones (`Asia/Calcutta`), the image does, and the smoke test asks it.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from pdftunnel.panel.timing import StartRefusedError, known_zone, start_moment

NOW = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
MADRID = "Europe/Madrid"
CANARY = "Atlantic/Canary"


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def refusal(day: str, clock: str, zone: str, now: datetime = NOW) -> str:
    with pytest.raises(StartRefusedError) as refused:
        start_moment(day, clock, zone, now)
    return refused.value.key.removeprefix("panel.error.start.")


@pytest.mark.parametrize(
    ("day", "clock", "zone", "moment"),
    [
        # A winter day and a summer day: one hour and two hours ahead of UTC
        ("2027-01-15", "09:00", MADRID, "2027-01-15T08:00:00"),
        ("2027-07-15", "09:00", MADRID, "2027-07-15T07:00:00"),
        ("2027-01-15", "09:00", CANARY, "2027-01-15T09:00:00"),
        ("2027-07-15", "09:00", CANARY, "2027-07-15T08:00:00"),
        # The night of March: the minute before the missing hour, and the first one after
        ("2027-03-28", "01:59", MADRID, "2027-03-28T00:59:00"),
        ("2027-03-28", "03:00", MADRID, "2027-03-28T01:00:00"),
        ("2027-03-28", "00:59", CANARY, "2027-03-28T00:59:00"),
        ("2027-03-28", "02:00", CANARY, "2027-03-28T01:00:00"),
        # The day before and the day after it
        ("2027-03-27", "02:30", MADRID, "2027-03-27T01:30:00"),
        ("2027-03-29", "02:30", MADRID, "2027-03-29T00:30:00"),
        # The night of October: the minute before the double hour, and the first one after
        ("2027-10-31", "01:59", MADRID, "2027-10-30T23:59:00"),
        ("2027-10-31", "03:00", MADRID, "2027-10-31T02:00:00"),
        ("2027-10-31", "00:59", CANARY, "2027-10-30T23:59:00"),
        ("2027-10-31", "02:00", CANARY, "2027-10-31T02:00:00"),
        ("2027-10-30", "02:30", MADRID, "2027-10-30T00:30:00"),
        ("2027-11-01", "02:30", MADRID, "2027-11-01T01:30:00"),
        # Other places: another day for the change, half an hour, the southern half, no
        # change at all, and a day that is not UTC's
        ("2027-03-14", "03:00", "America/New_York", "2027-03-14T07:00:00"),
        ("2027-11-07", "02:00", "America/New_York", "2027-11-07T07:00:00"),
        ("2027-10-03", "02:30", "Australia/Lord_Howe", "2027-10-02T15:30:00"),
        ("2027-09-05", "01:00", "America/Santiago", "2027-09-05T04:00:00"),
        ("2027-06-01", "12:00", "Asia/Kolkata", "2027-06-01T06:30:00"),
        ("2027-06-01", "12:00", "Asia/Tokyo", "2027-06-01T03:00:00"),
        ("2027-06-01", "00:30", "Pacific/Kiritimati", "2027-05-31T10:30:00"),
        ("2027-06-01", "23:30", "Pacific/Pago_Pago", "2027-06-02T10:30:00"),
        ("2027-06-01", "12:00", "UTC", "2027-06-01T12:00:00"),
        ("2027-06-01", "12:00", "Etc/GMT-2", "2027-06-01T10:00:00"),
        # With seconds, as a time field can send them; and the last day of February
        ("2027-01-15", "09:00:30", MADRID, "2027-01-15T08:00:30"),
        ("2028-02-29", "23:59", MADRID, "2028-02-29T22:59:00"),
    ],
)
def test_a_time_is_one_moment(day, clock, zone, moment):
    found = start_moment(day, clock, zone, NOW)
    assert found == utc(moment) and found.tzinfo is UTC
    # And back: the clocks of that place show what was typed at that moment
    assert f"{found.astimezone(ZoneInfo(zone)):%Y-%m-%d %H:%M:%S}".startswith(f"{day} {clock}")


@pytest.mark.parametrize(
    ("typed_in", "day", "moment"),
    [
        # Typed in winter for a summer day, and in summer for a winter day: the day that was
        # chosen decides how far the clocks are from UTC, not the day of the typing
        ("2027-01-10T12:00:00", "2027-07-15", "2027-07-15T07:00:00"),
        ("2027-07-10T12:00:00", "2027-12-15", "2027-12-15T08:00:00"),
        # Typed the evening before each change, for the morning after it
        ("2027-03-27T20:00:00", "2027-03-28", "2027-03-28T07:00:00"),
        ("2027-10-30T20:00:00", "2027-10-31", "2027-10-31T08:00:00"),
    ],
)
def test_the_chosen_day_decides_not_the_day_of_the_typing(typed_in, day, moment):
    assert start_moment(day, "09:00", MADRID, utc(typed_in)) == utc(moment)


@pytest.mark.parametrize(
    ("day", "clock", "zone"),
    [
        ("2027-03-28", "02:00", MADRID),
        ("2027-03-28", "02:30", MADRID),
        ("2027-03-28", "02:59", MADRID),
        ("2027-03-28", "02:59:59", MADRID),
        ("2027-03-28", "01:30", CANARY),
        ("2027-03-14", "02:30", "America/New_York"),
        ("2027-10-03", "02:15", "Australia/Lord_Howe"),  # half an hour is missing there
        ("2027-09-05", "00:30", "America/Santiago"),
    ],
)
def test_a_time_that_does_not_exist_is_refused(day, clock, zone):
    assert refusal(day, clock, zone) == "gap"


@pytest.mark.parametrize(
    ("day", "clock", "zone"),
    [
        ("2027-10-31", "02:00", MADRID),
        ("2027-10-31", "02:30", MADRID),
        ("2027-10-31", "02:59", MADRID),
        ("2027-10-31", "02:59:59", MADRID),
        ("2027-10-31", "01:30", CANARY),
        ("2027-11-07", "01:30", "America/New_York"),
        ("2027-04-04", "01:45", "Australia/Lord_Howe"),
    ],
)
def test_a_time_that_comes_twice_is_refused(day, clock, zone):
    assert refusal(day, clock, zone) == "twice"


def test_a_time_that_has_passed_is_refused_and_the_sentence_says_what_time_it_is():
    now = utc("2027-07-15T07:00:00")  # 09:00 in Madrid
    assert start_moment("2027-07-15", "09:01", MADRID, now) == utc("2027-07-15T07:01:00")
    for clock in ("09:00", "08:59", "00:00"):
        with pytest.raises(StartRefusedError) as refused:
            start_moment("2027-07-15", clock, MADRID, now)
        assert refused.value.key == "panel.error.start.past"
        assert refused.value.values == {"zone": MADRID, "now": "2027-07-15 09:00"}
    # The same clock time is ahead in a place further west
    assert start_moment("2027-07-15", "09:00", "America/New_York", now) > now


@pytest.mark.parametrize(
    "day",
    [
        "",
        "2027-02-30",
        "2027-13-01",
        "2027-3-28",
        "20270328",  # Python alone would take these three
        "2027-W12-7",
        "2027-087",
        "28/03/2027",
        " 2027-03-28",
        "2027-03-28\n",
        "2027-03-28T09:00",
        "\u0662\u0660\u0662\u0667-\u0660\u0663-\u0662\u0668",  # the digits of another alphabet
        "\uff12\uff10\uff12\uff17-\uff10\uff13-\uff12\uff18",
        "2027-03-28\x00",
        "0000-01-01",
        "9" * 300,
    ],
)
def test_a_day_that_cannot_be_read(day):
    assert refusal(day, "09:00", MADRID) == "day"


@pytest.mark.parametrize(
    "clock",
    [
        "",
        "9:00",
        "0900",  # Python alone would take these four
        "09",
        "T09:00",
        "09:00Z",
        "09:00+02:00",  # a zone of its own would walk around the browser's
        "09:00:00.123",
        "24:00",
        "09:60",
        "09:00:60",
        "09.00",
        "9 am",
        "\u0660\u0669:\u0660\u0660",
        "09:00\n",
        "09:00\x00",
        "1" * 300,
    ],
)
def test_a_clock_time_that_cannot_be_read(clock):
    assert refusal("2027-03-27", clock, MADRID) == "time"


@pytest.mark.parametrize(
    "zone",
    [
        "Nowhere/Town",
        "europe/madrid",
        "Europe/Madrid ",
        " Europe/Madrid",
        "Europe",
        "Europe/",
        "/etc/passwd",
        "../../etc/passwd",
        "Europe/../../etc/passwd",
        "Europe/Madrid\x00",
        "Europe\\Madrid",
        "right/Europe/Madrid",  # clocks that count leap seconds: half a minute off
        "posix/Europe/Madrid",
        "localtime",  # this machine's own zone: no browser sends it
        "Factory",
        "posixrules",
        "tzdata.zi",
        "zone.tab",
        "GMT+2",
        "+02:00",
        "Europe/Madrid/Centro/Sol",
        "É" * 10,
        "a" * 300,
    ],
)
def test_a_zone_that_is_not_one(zone):
    assert known_zone(zone) is None
    with pytest.raises(StartRefusedError) as refused:
        start_moment("2027-03-27", "09:00", zone, NOW)
    assert refused.value.key == "panel.error.start.zone"
    assert len(refused.value.values["zone"]) <= 60  # it is shown on the page


def test_without_a_zone_nothing_is_guessed():
    """The small script did not run: the time is not read in some other zone."""
    assert refusal("2027-03-27", "09:00", "") == "script"


def test_the_edges_of_the_calendar():
    assert refusal("9999-12-31", "23:59", "Pacific/Pago_Pago") == "day"
    assert refusal("0001-01-01", "00:00", "Pacific/Kiritimati") in ("day", "past")
    assert start_moment("9999-12-30", "00:00", MADRID, NOW).year == 9999


@pytest.mark.parametrize(
    "name", ["Europe/Madrid", "Atlantic/Canary", "UTC", "Etc/UTC", "Asia/Kolkata"]
)
def test_the_names_a_browser_sends(name):
    assert known_zone(name) is not None
