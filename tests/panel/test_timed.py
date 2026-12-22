"""The timed start in the panel: from the form's fields to `route.yaml`, to the page."""

import json
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import yaml

from pdftunnel.serve.routes import FileMatch
from tests.conftest import HOST, OTHER, PDF, write_document
from tests.panel.conftest import PANEL, csrf_of
from tests.panel.test_changes import document_of, ids, new_ids, served

NOW = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
MADRID = "Europe/Madrid"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def timer(deps) -> Clock:
    """The panel and its view of the documents on one timer, at noon UTC on 22 December 2026."""
    timer = Clock()
    deps.now = timer
    deps.source.now = timer
    deps.source.reconfigure()
    return timer


async def upload(signed: httpx.AsyncClient, deps, address: str, **fields: str) -> httpx.Response:
    data = {"csrf": csrf_of(deps, signed), "title": "Price list", "host": HOST, "address": address}
    return await signed.post(
        "/new", data={**data, **fields}, files={"file": ("p.pdf", PDF, "application/pdf")}
    )


def at(day: str, clock_time: str, zone: str = MADRID) -> dict[str, str]:
    return {"start_mode": "timed", "start_day": day, "start_time": clock_time, "zone": zone}


def log_lines(paths) -> list[dict[str, str]]:
    return [json.loads(line) for line in paths.actions_file.read_text().splitlines()]


class TestANewDocument:
    @pytest.mark.parametrize(
        ("day", "clock_time", "zone", "stored"),
        [
            ("2027-01-15", "09:00", MADRID, "2027-01-15T08:00:00Z"),  # winter
            ("2027-07-15", "09:00", MADRID, "2027-07-15T07:00:00Z"),  # summer, typed in winter
            ("2027-03-28", "03:00", MADRID, "2027-03-28T01:00:00Z"),  # right after the gap
            ("2027-10-31", "03:00", MADRID, "2027-10-31T02:00:00Z"),  # right after the double hour
            ("2027-07-15", "09:00", "Atlantic/Canary", "2027-07-15T08:00:00Z"),
            ("2027-07-15", "09:00", "America/New_York", "2027-07-15T13:00:00Z"),
            ("2027-07-15", "09:00:30", "UTC", "2027-07-15T09:00:30Z"),
        ],
    )
    async def test_the_fields_become_one_moment_in_the_file(
        self, signed, deps, paths, timer, day, clock_time, zone, stored
    ):
        before = ids(paths)
        response = await upload(signed, deps, "/timed", **at(day, clock_time, zone))
        assert response.status_code == 303
        (doc_id,) = new_ids(paths, before)
        assert response.headers["location"] == f"/d/{doc_id}?m=created_timed"
        route = yaml.safe_load((paths.routes_dir / doc_id / "route.yaml").read_text())
        assert route["enabled"] is True and route["starts_on"] == stored
        assert list(route).index("starts_on") == list(route).index("enabled") + 1
        # Until then nobody is served it
        assert served(paths).match(HOST, "/timed") is None
        line = log_lines(paths)[-1]
        assert line["action"] == "create" and line["detail"] == f"{HOST}, starts_on {stored}"
        page = (await signed.get(response.headers["location"] + "&lang=en")).text
        assert "It switches itself on at the time shown below" in page
        shown = stored.replace("T", " ")[:16] + " UTC"
        assert f'<time datetime="{stored}" data-local>{shown}</time>' in page
        assert '<span class="state timed">Timed</span>' in page

    async def test_at_its_time_it_is_served_and_the_page_says_on(self, signed, deps, paths, timer):
        before = ids(paths)
        await upload(signed, deps, "/timed", **at("2027-01-15", "09:00"))
        (doc_id,) = new_ids(paths, before)
        timer.now = datetime(2027, 1, 15, 7, 59, 59, tzinfo=UTC)
        deps.source.reconfigure()
        assert '<span class="state timed">' in (await signed.get(f"/d/{doc_id}")).text
        timer.now += timedelta(seconds=1)
        deps.source.reconfigure()
        page = (await signed.get(f"/d/{doc_id}?lang=en")).text
        assert '<span class="state on">On</span>' in page and "data-local" not in page
        assert isinstance(deps.source.routes.match(HOST, "/timed"), FileMatch)

    @pytest.mark.parametrize(
        ("fields", "sentence"),
        [
            (at("2027-03-28", "02:30"), "no existe ese día en Europe/Madrid"),
            (at("2027-10-31", "02:30"), "ocurre dos veces ese día en Europe/Madrid"),
            (
                at("2026-12-22", "12:59"),
                "ya ha pasado: ahora son las 2026-12-22 13:00 en Europe/Madrid",
            ),
            (at("2026-12-21", "23:00"), "ya ha pasado"),
            (at("2027-02-30", "09:00"), "Elige el día"),
            (at("", "09:00"), "Elige el día"),
            (at("2027-01-15", ""), "Elige la hora"),
            (at("2027-01-15", "9"), "Elige la hora"),
            (at("2027-01-15", "09:00+05:00"), "Elige la hora"),
            (at("2027-01-15", "09:00", ""), "no ha indicado su zona horaria"),
            (at("2027-01-15", "09:00", "Nowhere/Town"), "Nowhere/Town, no se conoce"),
            (at("2027-01-15", "09:00", "../../etc/passwd"), "no se conoce"),
            (at("2027-01-15", "09:00", "<script>alert(1)</script>"), "no se conoce"),
            ({"start_mode": "whenever"}, "Elige cuándo se activa"),
        ],
    )
    async def test_a_time_that_is_refused_saves_nothing(
        self, signed, deps, paths, timer, fields, sentence
    ):
        before = ids(paths)
        response = await upload(signed, deps, "/timed", **fields)
        assert response.status_code == 400 and ids(paths) == before
        assert list(paths.incoming_dir.iterdir()) == []
        error = re.search(r'<p class="error" id="start-error">([^<]*)</p>', response.text)
        assert error is not None and sentence in error[1]
        assert "<script>alert" not in response.text
        # What was typed is shown again, and the choice stays
        if fields.get("start_day"):
            assert f'name="start_day" type="date" value="{fields["start_day"]}"' in response.text
        if fields.get("start_mode") == "timed":
            assert 'name="start_mode" value="timed" checked' in response.text

    async def test_one_minute_ahead_is_ahead(self, signed, deps, paths, timer):
        response = await upload(signed, deps, "/timed", **at("2026-12-22", "13:01"))
        assert response.status_code == 303

    async def test_now_and_not_yet(self, signed, deps, paths, timer):
        before = ids(paths)
        await upload(signed, deps, "/now", start_mode="now")
        await upload(signed, deps, "/later", start_mode="off")
        both = {document_of(paths, doc_id).path: doc_id for doc_id in new_ids(paths, before)}
        opened, quiet = document_of(paths, both["/now"]), document_of(paths, both["/later"])
        assert opened.enabled and opened.starts_on is None
        assert not quiet.enabled and quiet.starts_on is None

    async def test_now_ignores_a_day_and_a_time_that_were_left_in_the_fields(
        self, signed, deps, paths, timer
    ):
        before = ids(paths)
        fields = {**at("2027-03-28", "02:30"), "start_mode": "now"}
        assert (await upload(signed, deps, "/now", **fields)).status_code == 303
        document = document_of(paths, new_ids(paths, before)[0])
        assert document.enabled and document.starts_on is None

    async def test_a_form_without_the_choice_is_read_by_its_tick(self, signed, deps, paths, timer):
        """A page that was open before 2.3, or a script: `enabled` as 2.2 read it."""
        before = ids(paths)
        await upload(signed, deps, "/ticked", enabled="1")
        await upload(signed, deps, "/unticked")
        both = {document_of(paths, doc_id).path: doc_id for doc_id in new_ids(paths, before)}
        assert document_of(paths, both["/ticked"]).enabled
        assert not document_of(paths, both["/unticked"]).enabled

    async def test_the_form(self, signed, timer):
        html = (await signed.get("/new", params={"lang": "en"})).text
        assert 'name="start_mode" value="now" checked' in html and 'name="enabled"' not in html
        # The timed choice waits for the small script: only it knows the browser's zone
        start = html.index("<div data-needs-zone hidden>")
        block = html[start : html.index("</div>", start)]
        for piece in (
            'name="start_mode" value="timed"',
            'name="start_day" type="date"',
            'name="start_time" type="time"',
            '<input type="hidden" name="zone" value="">',
            "Time zone of this browser: <strong data-zone-name></strong>",
        ):
            assert piece in block
        assert 'name="start_mode" value="off"' in html and 'value="off"' not in block
        # The day and the time have a block of their own, which the script shows only while
        # "at a time" is the choice. The choice itself is outside it
        when = block[block.index("<div data-start-when hidden>") :]
        assert 'name="start_mode"' not in when and 'name="start_day"' in when
        assert html.index('name="start_mode"') < html.index('name="file"')

    async def test_a_timed_document_holds_its_address(self, signed, deps, paths, timer):
        assert (
            await upload(signed, deps, "/timed", **at("2027-01-15", "09:00"))
        ).status_code == 303
        again = await upload(signed, deps, "/timed", start_mode="now")
        assert again.status_code == 400 and 'id="address-error"' in again.text


class TestOnADocumentsPage:
    async def post(self, signed, deps, doc_id: str, action: str, **fields: str) -> httpx.Response:
        data = {"csrf": csrf_of(deps, signed), **fields}
        response: httpx.Response = await signed.post(f"/d/{doc_id}/{action}", data=data)
        return response

    async def test_a_time_for_a_document_that_is_off(self, signed, deps, paths, timer):
        page = (await signed.get("/d/off-0ff1?lang=en")).text
        form = page[page.index('action="/d/off-0ff1/start"') :]
        assert 'class="card" data-needs-zone hidden>' in form[:120]
        assert "Switch on at a time" in form and ">Set the time</button>" in form
        response = await self.post(signed, deps, "off-0ff1", "start", **at("2027-07-15", "09:00"))
        assert response.headers["location"] == "/d/off-0ff1?m=timed"
        document = document_of(paths, "off-0ff1")
        assert document.enabled and document.starts_on == datetime(2027, 7, 15, 7, 0, tzinfo=UTC)
        assert served(paths).match(HOST, "/off") is None
        line = log_lines(paths)[-1]
        assert (line["action"], line["id"], line["detail"]) == (
            "schedule",
            "off-0ff1",
            "2027-07-15T07:00:00Z",
        )
        page = (await signed.get("/d/off-0ff1?m=timed&lang=en")).text
        assert "The time is set." in page and '<span class="state timed">Timed</span>' in page
        assert (
            'Switches itself on: <strong><time datetime="2027-07-15T07:00:00Z" data-local>'
            "2027-07-15 07:00 UTC</time></strong>" in page
        )
        buttons = re.findall(r'action="/d/off-0ff1/(enable|disable|start|pin)"', page)
        assert buttons == ["enable", "disable", "start"]
        assert ">Switch on now</button>" in page and ">Change the time</button>" in page
        listed = (await signed.get("/?lang=en")).text
        assert '<span class="state timed">Timed</span>' in listed
        assert (
            '<time datetime="2027-07-15T07:00:00Z" data-local>2027-07-15 07:00 UTC</time>' in listed
        )
        assert "Start time set" in (await signed.get("/log?lang=en")).text

    async def test_the_time_is_changed_and_taken_away(self, signed, deps, paths, timer):
        await self.post(signed, deps, "off-0ff1", "start", **at("2027-07-15", "09:00"))
        await self.post(signed, deps, "off-0ff1", "start", **at("2027-08-01", "10:30"))
        assert document_of(paths, "off-0ff1").starts_on == datetime(2027, 8, 1, 8, 30, tzinfo=UTC)
        off = await self.post(signed, deps, "off-0ff1", "disable")
        assert off.headers["location"] == "/d/off-0ff1?m=disabled"
        document = document_of(paths, "off-0ff1")
        assert not document.enabled and document.starts_on is None
        assert "starts_on" not in (paths.routes_dir / "off-0ff1" / "route.yaml").read_text()

    async def test_switch_on_now_opens_it_at_once(self, signed, deps, paths, timer):
        await self.post(signed, deps, "off-0ff1", "start", **at("2027-07-15", "09:00"))
        on = await self.post(signed, deps, "off-0ff1", "enable")
        assert on.headers["location"] == "/d/off-0ff1?m=enabled"
        document = document_of(paths, "off-0ff1")
        assert document.enabled and document.starts_on is None
        assert isinstance(served(paths).match(HOST, "/off"), FileMatch)

    async def test_a_document_that_is_on_has_no_time_form(self, signed, deps, paths, timer):
        page = (await signed.get("/d/download-a1b2")).text
        assert "/start" not in page and "data-local" not in page

    @pytest.mark.parametrize(
        ("fields", "sentence"),
        [
            (at("2027-03-28", "02:30"), "does not exist on that day in Europe/Madrid"),
            (at("2027-10-31", "02:30"), "comes twice on that day in Europe/Madrid"),
            (at("2026-12-22", "13:00"), "has passed: it is now 2026-12-22 13:00 in Europe/Madrid"),
            (at("2027-01-15", "09:00", ""), "did not say its time zone"),
            (at("2027-01-15", "09:00", "right/Europe/Madrid"), "is not known here"),
            ({}, "did not say its time zone"),
        ],
    )
    async def test_a_time_that_is_refused_changes_nothing(
        self, signed, deps, paths, timer, fields, sentence
    ):
        before = (paths.routes_dir / "off-0ff1" / "route.yaml").read_text()
        data = {"csrf": csrf_of(deps, signed), **fields}
        signed.cookies.set("lang", "en", domain=PANEL)
        response = await signed.post("/d/off-0ff1/start", data=data)
        assert response.status_code == 400 and sentence in response.text
        assert (paths.routes_dir / "off-0ff1" / "route.yaml").read_text() == before
        if fields.get("start_day"):
            assert f'value="{fields["start_day"]}"' in response.text

    async def test_a_time_on_an_address_another_document_has(self, signed, deps, paths, timer):
        write_document(
            paths,
            "twin-tw1n",
            {"host": HOST, "path": "/download", "file": "a.pdf", "enabled": False},
            {"a.pdf": PDF},
        )
        deps.source.reconfigure()
        refused = await self.post(signed, deps, "twin-tw1n", "start", **at("2027-07-15", "09:00"))
        assert refused.status_code == 409 and "catalogue.pdf" in refused.text
        document = document_of(paths, "twin-tw1n")
        assert not document.enabled and document.starts_on is None

    async def test_a_folder_document_can_be_timed_too(self, signed, deps, paths, timer):
        await self.post(signed, deps, "docs-d0c5", "disable")
        timed = await self.post(signed, deps, "docs-d0c5", "start", **at("2027-07-15", "09:00"))
        assert timed.status_code == 303
        assert document_of(paths, "docs-d0c5").starts_on is not None

    @pytest.mark.parametrize("doc_id", ["nothing-here-0000", "%2e%2e", ".trash", "broken-b4d1"])
    async def test_what_is_not_a_whole_document(self, signed, deps, paths, timer, doc_id):
        write_document(paths, "broken-b4d1", "host: [")
        deps.source.reconfigure()
        response = await self.post(signed, deps, doc_id, "start", **at("2027-07-15", "09:00"))
        assert response.status_code == 404

    async def test_it_needs_the_session_and_the_form_token(
        self, client, signed, deps, paths, timer
    ):
        forged = await signed.post("/d/off-0ff1/start", data=at("2027-07-15", "09:00"))
        assert forged.status_code == 403
        foreign = await signed.post(
            "/d/off-0ff1/start",
            data={"csrf": csrf_of(deps, signed), **at("2027-07-15", "09:00")},
            headers={"Origin": "https://evil.example"},
        )
        assert foreign.status_code == 403
        assert document_of(paths, "off-0ff1").starts_on is None

    async def test_under_another_host_name(self, signed, deps, paths, timer):
        await self.post(signed, deps, "other-0th3", "disable")
        timed = await self.post(signed, deps, "other-0th3", "start", **at("2027-07-15", "09:00"))
        assert timed.status_code == 303 and served(paths).match(OTHER, "/") is None
