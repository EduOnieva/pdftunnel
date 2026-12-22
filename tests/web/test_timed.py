"""What a visitor gets from a document with `starts_on`, before its time and from it on."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.conftest import HOST, PDF, write_document
from tests.web.test_list_page import set_route, write_pages

START = datetime(2027, 1, 7, 8, 0, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock(deps, paths) -> Clock:
    """A timed document, listed, under a host name with a list page; a second before."""
    clock = Clock(START - timedelta(seconds=1))
    deps.source.now = clock
    set_route(paths, "catalogue-k3f9", path="/catalogue", created="2026-12-01T10:00:00Z")
    set_route(paths, "download-a1b2", title="Download", created="2027-01-05T10:00:00Z")
    write_pages(paths, {HOST: {"title": "Free guides"}})
    write_document(
        paths,
        "timed-t1m3",
        {
            "host": HOST,
            "path": "/timed",
            "file": "a.pdf",
            "title": "The timed one",
            "listed": True,
            "created": "2026-12-20T10:00:00Z",
            "starts_on": "2027-01-07T08:00:00Z",
        },
        {"a.pdf": PDF},
    )
    deps.source.reconfigure()
    return clock


async def test_before_its_time_it_is_a_switched_off_document(client, deps, clock):
    """The same answer, byte for byte and header for header: nothing a cache may keep."""
    timed = await client.get("/timed")
    off = await client.get("/off")
    assert timed.status_code == off.status_code == 404
    assert timed.content == off.content == b"Not found\n"
    assert dict(timed.headers) == dict(off.headers)
    assert timed.headers["cache-control"] == "no-store"
    assert "etag" not in timed.headers and "last-modified" not in timed.headers
    head = await client.head("/timed")
    assert head.status_code == 404 and head.headers["cache-control"] == "no-store"
    assert (await client.get("/timed", headers={"Range": "bytes=0-3"})).status_code == 404
    assert deps.counters.get("timed-t1m3") == 0
    page = await client.get("/")
    assert "The timed one" not in page.text and 'href="/timed"' not in page.text


async def test_from_its_time_on_it_is_served_and_on_the_list_page(client, deps, clock):
    clock.now = START
    deps.source.reconfigure()
    served = await client.get("/timed")
    assert served.status_code == 200 and served.content == PDF
    assert served.headers["cache-control"] == "public, max-age=300"
    page = await client.get("/")
    assert page.headers["cache-control"] == "no-cache" and "etag" not in page.headers
    assert 'href="/timed"' in page.text


async def test_on_the_list_page_it_is_new_from_its_start(client, deps, paths, clock):
    """Uploaded before the other one, opened after it: with `newest` it is on top, and with
    `oldest` it is last. Its upload day would put it the other way round."""
    clock.now = START
    for order, first in (("newest", "/timed"), ("oldest", "/catalogue")):
        write_pages(paths, {HOST: {"title": "Free guides", "order": order}})
        deps.source.reconfigure()
        html = (await client.get("/")).text
        places = {name: html.index(f'href="{name}"') for name in ("/timed", "/download")}
        assert html.index(f'href="{first}"') == min(
            html.index(f'href="{name}"') for name in ("/timed", "/download", "/catalogue")
        )
        assert (places["/timed"] < places["/download"]) is (order == "newest")


async def test_the_status_says_when(client, deps, clock):
    deps.api_token = "s3cret"
    status = await client.get("/api/status", headers={"Authorization": "Bearer s3cret"})
    documents = {d["id"]: d for d in status.json()["documents"]}
    assert documents["timed-t1m3"]["starts_on"] == "2027-01-07T08:00:00+00:00"
    assert documents["timed-t1m3"]["enabled"] is True
    assert documents["download-a1b2"]["starts_on"] is None
