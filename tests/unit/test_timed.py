"""A document with `starts_on`: "not found" until that moment, then served, with no file touched.

The moment is kept in UTC and compared in UTC, so neither the process's own time zone nor a
night on which the clocks change can move it. These tests say so with a clock they set."""

import logging
import time
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from pdftunnel.app import LiveState
from pdftunnel.cli import main
from pdftunnel.config.schema import Config, Document
from pdftunnel.serve import FileMatch
from pdftunnel.store import DocumentStore, read_document
from tests.conftest import HOST, OTHER, PDF, get_entry, write_document

CONFIG = Config(hosts=[HOST, OTHER])
START = datetime(2027, 1, 7, 8, 0, 0, tzinfo=UTC)
SECOND = timedelta(seconds=1)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def timed(paths, doc_id: str = "timed-t1m3", path: str = "/timed", **more) -> None:
    route = {"host": HOST, "path": path, "file": "a.pdf", "starts_on": "2027-01-07T08:00:00Z"}
    write_document(paths, doc_id, {**route, **more}, {"a.pdf": PDF})


def resolve(paths, now: datetime):
    store = DocumentStore(paths.routes_dir)
    store.scan()
    return store.resolve(CONFIG, now)


class TestTheKey:
    @pytest.mark.parametrize(
        "value",
        [
            "2027-01-07T08:00:00Z",
            "2027-01-07T09:00:00+01:00",
            "2027-01-07T08:00:00",  # no zone: UTC, as for `created`
            datetime(2027, 1, 7, 8, 0, 0, tzinfo=UTC),  # as YAML reads it without quotes
        ],
    )
    def test_it_is_a_moment_kept_in_utc(self, value):
        document = Document(host=HOST, path="/a", file="a.pdf", starts_on=value)
        assert document.starts_on == START and document.starts_on.utcoffset() == timedelta(0)

    def test_a_day_alone_is_its_first_moment_in_utc(self):
        document = Document(host=HOST, path="/a", file="a.pdf", starts_on="2027-01-07")
        assert document.starts_on == datetime(2027, 1, 7, tzinfo=UTC)

    @pytest.mark.parametrize("value", ["soon", "yes", True, 5, "2027-02-30", "08:00", ["x"]])
    def test_what_is_not_a_time_is_refused(self, value):
        with pytest.raises(ValidationError):
            Document(host=HOST, path="/a", file="a.pdf", starts_on=value)

    def test_a_value_that_is_not_a_time_breaks_that_document_only(self, paths):
        timed(paths, starts_on="soon")
        documents = resolve(paths, START)
        problem = get_entry(documents, "timed-t1m3").problem or ""
        assert problem.startswith("starts_on: must be a time")
        assert get_entry(documents, "download-a1b2").served

    def test_without_the_key_nothing_changes(self, paths):
        """Every document of a 2.2 folder: none waits, at any time."""
        for now in (datetime(1990, 1, 1, tzinfo=UTC), START, datetime(2090, 1, 1, tzinfo=UTC)):
            documents = resolve(paths, now)
            assert not any(entry.waiting for entry in documents.entries)
            assert documents.next_start is None
            assert documents.summary() == "9 served, 1 off, 1 broken"


class TestTheMoment:
    def test_one_second_before_at_the_second_and_after(self, paths):
        timed(paths)
        before = get_entry(resolve(paths, START - SECOND), "timed-t1m3")
        assert before.waiting and before.holds and not before.served and not before.broken
        for now in (START, START + SECOND, START + timedelta(days=4000)):
            entry = get_entry(resolve(paths, now), "timed-t1m3")
            assert entry.served and not entry.waiting

    def test_a_fraction_of_a_second_before_is_before(self, paths):
        timed(paths)
        almost = START - timedelta(microseconds=1)
        assert get_entry(resolve(paths, almost), "timed-t1m3").waiting

    def test_switched_off_means_off_whatever_the_time(self, paths):
        timed(paths, enabled=False)
        for now in (START - SECOND, START + SECOND):
            entry = get_entry(resolve(paths, now), "timed-t1m3")
            assert not entry.served and not entry.waiting and not entry.holds

    def test_it_counts_as_off_until_its_time(self, paths):
        timed(paths)
        assert resolve(paths, START - SECOND).summary() == "9 served, 2 off, 1 broken"
        assert resolve(paths, START).summary() == "10 served, 1 off, 1 broken"

    def test_the_next_start_is_the_earliest_that_is_still_ahead(self, paths):
        timed(paths)
        timed(paths, "later-l4t3", "/later", starts_on="2027-03-01T00:00:00Z")
        timed(paths, "off-t1m3", "/quiet", starts_on="2026-01-01T00:00:00Z", enabled=False)
        assert resolve(paths, START - SECOND).next_start == START
        assert resolve(paths, START).next_start == datetime(2027, 3, 1, tzinfo=UTC)
        assert resolve(paths, datetime(2027, 3, 1, tzinfo=UTC)).next_start is None

    @pytest.mark.parametrize("zone", ["Europe/Madrid", "America/New_York", "UTC", "Asia/Kolkata"])
    def test_the_process_time_zone_plays_no_part(self, paths, monkeypatch, zone):
        """The server runs with TZ set: the moment is the same one everywhere."""
        monkeypatch.setenv("TZ", zone)
        time.tzset()
        try:
            timed(paths)
            assert get_entry(resolve(paths, START - SECOND), "timed-t1m3").waiting
            assert get_entry(resolve(paths, START), "timed-t1m3").served
        finally:
            monkeypatch.delenv("TZ")
            time.tzset()


class TestTheSameAddress:
    def test_one_that_is_served_keeps_it_against_one_that_starts_later(self, paths):
        """Its id sorts first, and without the rule it would take the address at its time."""
        timed(paths, "aaa-t1m3", "/download")
        for now in (START - SECOND, START + SECOND):
            documents = resolve(paths, now)
            assert get_entry(documents, "download-a1b2").served
            late = get_entry(documents, "aaa-t1m3")
            assert late.problem == "address already used by download-a1b2" and not late.served

    def test_the_clash_shows_before_the_time(self, paths):
        timed(paths, "zzz-t1m3", "/download")
        late = get_entry(resolve(paths, START - timedelta(days=30)), "zzz-t1m3")
        assert late.broken and late.waiting

    def test_of_two_timed_ones_the_earlier_keeps_it(self, paths):
        timed(paths, "aaa-t1m3", "/both", starts_on="2027-02-01T00:00:00Z")
        timed(paths, "zzz-t1m3", "/both", starts_on="2027-01-07T08:00:00Z")
        for now in (START - SECOND, datetime(2027, 2, 2, tzinfo=UTC)):
            documents = resolve(paths, now)
            assert not get_entry(documents, "zzz-t1m3").broken
            assert get_entry(documents, "aaa-t1m3").problem == "address already used by zzz-t1m3"

    def test_the_same_time_falls_back_on_the_id(self, paths):
        timed(paths, "aaa-t1m3", "/both")
        timed(paths, "zzz-t1m3", "/both")
        documents = resolve(paths, START)
        assert get_entry(documents, "aaa-t1m3").served and get_entry(documents, "zzz-t1m3").broken

    def test_a_switched_off_one_takes_no_address(self, paths):
        timed(paths, "aaa-t1m3", "/download", enabled=False)
        documents = resolve(paths, START)
        assert get_entry(documents, "download-a1b2").served
        assert not get_entry(documents, "aaa-t1m3").broken


class TestTheWatcher:
    def live(self, paths, clock) -> LiveState:
        return LiveState(paths, CONFIG, DocumentStore(paths.routes_dir), now=clock)

    def test_it_opens_at_the_first_check_after_its_time_with_no_file_touched(self, paths, caplog):
        timed(paths)
        route = paths.routes_dir / "timed-t1m3" / "route.yaml"
        signature = (route.stat().st_mtime_ns, route.stat().st_ctime_ns, route.read_bytes())
        clock = Clock(START - SECOND)
        state = self.live(paths, clock)
        assert state.routes.match(HOST, "/timed") is None
        assert not state.poll_documents()  # nothing changed, and it is not time
        assert state.routes.match(HOST, "/timed") is None
        clock.now = START
        with caplog.at_level(logging.INFO):
            assert state.poll_documents()
        assert isinstance(state.routes.match(HOST, "/timed"), FileMatch)
        assert (
            "routes/timed-t1m3 is switched on: its time has come (starts_on 2027-01-07T08:00:00Z)"
            in caplog.text
        )
        assert "Documents reloaded: 10 served, 1 off, 1 broken" in caplog.text
        assert signature == (route.stat().st_mtime_ns, route.stat().st_ctime_ns, route.read_bytes())
        # And the watcher is quiet again: the time that has come is not asked for again
        clock.now = START + timedelta(hours=1)
        assert not state.poll_documents()

    def test_switched_on_by_hand_before_its_time(self, paths, caplog):
        """The panel takes the time away and the document opens: there is no time to name.
        The first code of this line failed here, and with it the panel's request."""
        timed(paths)
        state = self.live(paths, Clock(START - SECOND))
        route = paths.routes_dir / "timed-t1m3" / "route.yaml"
        route.write_text(f"host: {HOST}\npath: /timed\nfile: a.pdf\nenabled: true\n")
        with caplog.at_level(logging.INFO):
            assert state.poll_documents()
        assert state.routes.match(HOST, "/timed") is not None
        assert "its time has come" not in caplog.text and "Documents reloaded" in caplog.text

    def test_two_times_one_after_the_other(self, paths):
        timed(paths)
        timed(paths, "later-l4t3", "/later", starts_on="2027-01-07T08:00:05Z")
        clock = Clock(START)
        state = self.live(paths, clock)
        assert state.routes.match(HOST, "/timed") and state.routes.match(HOST, "/later") is None
        clock.now = START + 4 * SECOND
        assert not state.poll_documents()
        clock.now = START + 5 * SECOND
        assert state.poll_documents() and state.routes.match(HOST, "/later") is not None

    def test_a_start_before_and_a_start_after_the_time(self, paths):
        """A restart changes nothing: the file and the clock say it all."""
        timed(paths)
        assert self.live(paths, Clock(START - SECOND)).routes.match(HOST, "/timed") is None
        assert self.live(paths, Clock(START + SECOND)).routes.match(HOST, "/timed") is not None

    def test_a_clock_that_was_set_back_closes_it_again(self, paths):
        timed(paths)
        clock = Clock(START)
        state = self.live(paths, clock)
        assert state.routes.match(HOST, "/timed") is not None
        clock.now = START - timedelta(hours=1)
        write_document(paths, "other-n3w1", {"host": HOST, "path": "/n", "file": "a.pdf"})
        assert state.poll_documents()
        assert state.routes.match(HOST, "/timed") is None

    def test_a_new_configuration_asks_the_clock_too(self, paths):
        timed(paths)
        clock = Clock(START - SECOND)
        state = self.live(paths, clock)
        clock.now = START
        state.update(Config(hosts=[HOST]))
        assert state.routes.match(HOST, "/timed") is not None

    @pytest.mark.parametrize(
        ("starts_on", "ticks"),
        [
            # Madrid, 28 March 2027: 02:00 becomes 03:00. 03:30 there is 01:30 UTC
            ("2027-03-28T01:30:00Z", ["2027-03-28T00:59:59Z", "2027-03-28T01:00:00Z"]),
            # Madrid, 31 October 2027: 03:00 becomes 02:00, so 02:30 comes twice (00:30 and
            # 01:30 UTC). 03:30 there is 02:30 UTC: the whole double hour passes before it
            ("2027-10-31T02:30:00Z", ["2027-10-31T00:30:00Z", "2027-10-31T01:30:00Z"]),
        ],
    )
    @pytest.mark.parametrize("zone", ["Europe/Madrid", "UTC"])
    def test_through_a_night_on_which_the_clocks_change(
        self, paths, monkeypatch, starts_on, ticks, zone
    ):
        monkeypatch.setenv("TZ", zone)
        time.tzset()
        try:
            timed(paths, starts_on=starts_on)
            moment = datetime.fromisoformat(starts_on)
            clock = Clock(datetime.fromisoformat(ticks[0]))
            state = self.live(paths, clock)
            for tick in (*ticks, (moment - SECOND).isoformat()):
                clock.now = datetime.fromisoformat(tick)
                assert not state.poll_documents()
                assert state.routes.match(HOST, "/timed") is None, tick
            clock.now = moment
            assert state.poll_documents() and state.routes.match(HOST, "/timed") is not None
        finally:
            monkeypatch.delenv("TZ")
            time.tzset()


class TestTheCommandLine:
    @pytest.fixture(autouse=True)
    def environment(self, clean_env, monkeypatch, paths):
        monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
        monkeypatch.setenv("TUNNEL_MODE", "external")
        paths.config_file.write_text(f"hosts: [{HOST}, {OTHER}]\n")

    def test_list_and_check_config_say_it(self, paths, capsys):
        timed(paths, "ahead-t1m3", "/ahead", starts_on="2999-01-01T00:00:00Z")
        timed(paths, "gone-t1m3", "/gone", starts_on="2000-01-01T00:00:00Z")
        assert main(["list"]) == 0
        table = capsys.readouterr().out
        assert "ahead-t1m3      docs.example.com/ahead" in table
        rows = {line.split()[0]: line.split()[2] for line in table.splitlines()[1:]}
        assert rows["ahead-t1m3"] == "timed" and rows["gone-t1m3"] == "on"
        assert main(["check-config"]) == 0
        out = capsys.readouterr().out
        assert (
            "  ahead-t1m3  docs.example.com/ahead  ->  a.pdf  "
            "[unlisted, starts on 2999-01-01T00:00:00Z]\n" in out
        )
        assert "  gone-t1m3  docs.example.com/gone  ->  a.pdf  [unlisted]\n" in out


def test_the_file_reads_back_as_it_was_written(paths):
    timed(paths)
    parsed = read_document(paths.routes_dir / "timed-t1m3")
    assert isinstance(parsed, Document) and parsed.starts_on == START and parsed.enabled
