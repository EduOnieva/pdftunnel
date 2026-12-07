"""Every request is checked: the host, the method, the session, forged requests, the headers."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from pdftunnel.panel import create_panel_app
from pdftunnel.panel.address import document_folder
from pdftunnel.panel.guard import HEADERS, MAX_FORM_BYTES
from pdftunnel.panel.session import COOKIE, Sessions
from tests.conftest import HOST
from tests.panel.conftest import KEY, LINE, PANEL, PASSWORD, csrf_of

PAGES = ["/", "/d/catalogue-k3f9", "/log", "/_pdftunnel/panel.js", "/nope"]


def assert_panel_headers(response: httpx.Response) -> None:
    for name, value in HEADERS.items():
        assert response.headers[name] == value, f"{name} on a {response.status_code}"
    assert response.headers.get_list("cache-control") == ["no-store"]


class TestHost:
    @pytest.mark.parametrize(
        "host", [HOST, "evil.example", f"{PANEL}:8443", f"x.{PANEL}", f"{PANEL}.", "", "127.0.0.1"]
    )
    async def test_another_name_is_not_found_and_nothing_else(self, signed, host):
        for path in ("/", "/login", "/_pdftunnel/panel.css", "/d/catalogue-k3f9"):
            response = await signed.get(path, headers={"Host": host})
            assert response.status_code == 404 and response.text == "Not found\n"
            assert "location" not in response.headers and "set-cookie" not in response.headers
            assert_panel_headers(response)

    async def test_the_name_is_compared_in_lower_case(self, signed):
        assert (await signed.get("/", headers={"Host": PANEL.upper()})).status_code == 200

    async def test_a_port_in_panel_host_is_part_of_the_name(self, deps, paths):
        from pdftunnel.config.schema import Config

        deps.source.reconfigure(Config(hosts=[HOST], panel={"host": "localhost:8081"}))
        transport = httpx.ASGITransport(app=create_panel_app(deps))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8081") as c:
            assert (await c.get("/login")).status_code == 200
            assert (await c.get("/login", headers={"Host": "localhost"})).status_code == 404
            assert (await c.get("/login", headers={"Host": "localhost:8082"})).status_code == 404

    @pytest.mark.parametrize("host", [HOST, "127.0.0.1:8080", "anything.example"])
    async def test_healthz_answers_under_any_name(self, client, host):
        response = await client.get("/healthz", headers={"Host": host})
        assert response.status_code == 200 and response.text == "ok\n"
        assert_panel_headers(response)
        assert (await client.head("/healthz", headers={"Host": host})).content == b""
        assert (await client.post("/healthz", headers={"Host": host})).status_code == 405

    async def test_a_panel_host_taken_out_of_the_file_answers_nothing(self, signed, deps):
        from pdftunnel.config.schema import Config

        deps.source.reconfigure(Config(hosts=[HOST]))
        assert (await signed.get("/")).status_code == 404


class TestMethod:
    @pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"])
    async def test_get_head_and_post_only(self, signed, method):
        for path in ("/", "/login", "/d/catalogue-k3f9"):
            response = await signed.request(method, path)
            assert response.status_code == 405
            assert response.headers["allow"] == "GET, HEAD, POST"
            assert_panel_headers(response)

    async def test_head_wherever_get_and_without_a_body(self, signed):
        for path in ("/", "/login", "/log", "/d/catalogue-k3f9", "/_pdftunnel/panel.css"):
            get, head = await signed.get(path), await signed.head(path)
            assert head.status_code == get.status_code == 200 and head.content == b""

    async def test_a_post_where_only_get_answers(self, signed, deps):
        response = await signed.post("/log", data={"csrf": csrf_of(deps, signed)})
        assert response.status_code == 405 and response.text == "Method not allowed\n"
        assert_panel_headers(response)


class TestSession:
    @pytest.mark.parametrize("path", PAGES)
    async def test_a_page_without_a_session_goes_to_the_sign_in(self, client, path):
        response = await client.get(path)
        assert response.status_code == 303
        # A path without scheme and host: nothing about the request can make it lead elsewhere
        assert response.headers["location"] == "/login"
        assert_panel_headers(response)

    async def test_forwarded_headers_change_nothing(self, client):
        response = await client.get(
            "/",
            headers={"X-Forwarded-Proto": "http", "X-Forwarded-Host": "evil.example"},
        )
        assert response.headers["location"] == "/login"

    async def test_a_post_without_a_session_too(self, client):
        response = await client.post("/logout", data={"csrf": "x"})
        assert response.status_code == 303 and response.headers["location"] == "/login"

    async def test_the_sign_in_page_and_its_stylesheet_need_none(self, client):
        page = await client.get("/login")
        assert page.status_code == 200 and "<script" not in page.text  # the script needs one
        css = await client.get("/_pdftunnel/panel.css")
        assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
        assert_panel_headers(css)

    async def test_with_a_session(self, signed):
        for path in PAGES[:-1]:
            assert (await signed.get(path)).status_code == 200
        script = await signed.get("/_pdftunnel/panel.js")
        assert script.headers["content-type"].startswith("text/javascript")

    async def test_an_expired_session(self, signed, clock):
        clock.now += 7 * 86400
        assert (await signed.get("/")).status_code == 303

    async def test_a_tampered_cookie(self, client, deps):
        value, _ = deps.sessions.issue(7)
        client.cookies.set(COOKIE, value[:-2] + "xx", domain=PANEL)
        assert (await client.get("/")).status_code == 303

    async def test_a_new_password_ends_the_session(self, client, clock):
        """The key comes from the secret file and the hash line: a cookie signed under the
        old password is nobody's."""
        old = Sessions(KEY, LINE.replace("MDEy", "MDEz"), clock)
        value, _ = old.issue(7)
        client.cookies.set(COOKIE, value, domain=PANEL)
        assert (await client.get("/")).status_code == 303
        other_key = Sessions(b"o" * 32, LINE, clock)
        client.cookies.set(COOKIE, other_key.issue(7)[0], domain=PANEL)
        assert (await client.get("/")).status_code == 303


class TestForgedRequests:
    async def test_a_post_without_the_token(self, signed):
        response = await signed.post("/logout")
        assert response.status_code == 403 and response.text == "Forbidden\n"
        assert_panel_headers(response)
        assert "set-cookie" not in response.headers  # still signed in

    @pytest.mark.parametrize("token", ["", "wrong", "ñ", "A" * 43])
    async def test_a_wrong_token(self, signed, token):
        assert (await signed.post("/logout", data={"csrf": token})).status_code == 403

    async def test_the_token_of_another_session(self, signed, deps):
        _, other = deps.sessions.issue(7)
        token = deps.sessions.csrf_token(other)
        assert (await signed.post("/logout", data={"csrf": token})).status_code == 403

    async def test_the_right_token(self, signed, deps):
        response = await signed.post("/logout", data={"csrf": csrf_of(deps, signed)})
        assert response.status_code == 303

    async def test_the_sign_in_has_no_token(self, client):
        """It has no session yet. A wrong password is refused as that, not as a forged request."""
        response = await client.post("/login", data={"password": "wrong wrong wrong"})
        assert response.status_code == 403 and "Forbidden" not in response.text

    @pytest.mark.parametrize(
        "origin", ["https://evil.example", "null", f"https://{HOST}", f"https://{PANEL}:8443", ""]
    )
    async def test_a_foreign_origin(self, signed, deps, origin):
        token = csrf_of(deps, signed)
        refused = await signed.post("/logout", data={"csrf": token}, headers={"Origin": origin})
        assert refused.status_code == 403
        login = await signed.post("/login", data={"password": PASSWORD}, headers={"Origin": origin})
        assert login.status_code == 403 and "set-cookie" not in login.headers

    def test_the_referrer_policy_lets_a_browser_send_the_panels_origin(self):
        """With `no-referrer` a browser sends `Origin: null` with every form it posts (the Fetch
        standard, seen with Chrome 158), and the test above shows that `null` is refused: the
        panel could not be used from a browser at all. No test without a browser can show
        that, so the value itself is pinned here."""
        assert HEADERS["referrer-policy"] == "same-origin"

    async def test_a_sign_in_as_a_browser_sends_it(self, client):
        """A form posted from the panel's own sign-in page carries the panel's origin."""
        page = await client.get("/login")
        assert page.headers["referrer-policy"] == "same-origin"
        response = await client.post(
            "/login",
            data={"password": PASSWORD},
            headers={"Origin": f"https://{PANEL}", "Referer": f"https://{PANEL}/login"},
        )
        assert response.status_code == 303 and "set-cookie" in response.headers

    @pytest.mark.parametrize(
        "origin", [f"https://{PANEL}", f"http://{PANEL}", f"https://{PANEL.upper()}"]
    )
    async def test_the_panels_own_origin(self, signed, deps, origin):
        token = csrf_of(deps, signed)
        response = await signed.post("/logout", data={"csrf": token}, headers={"Origin": origin})
        assert response.status_code == 303


class TestSmallBodies:
    async def test_over_64_kib_by_what_the_request_says(self, client):
        response = await client.post("/login", data={"password": "x" * (MAX_FORM_BYTES + 1)})
        assert response.status_code == 413
        assert_panel_headers(response)

    async def test_over_64_kib_by_the_bytes_that_arrive(self, client):
        """No Content-Length: the body comes in pieces, and is cut off when it passes the
        limit."""
        pieces = 0

        async def body() -> AsyncIterator[bytes]:
            nonlocal pieces
            yield b"password="
            for _ in range(200):
                pieces += 1
                yield b"x" * 1024

        response = await client.post(
            "/login", content=body(), headers={"Content-Type": "application/x-www-form-urlencoded"}
        )
        assert response.status_code == 413
        assert pieces < 80  # not read to its end

    async def test_just_under_the_limit(self, client):
        response = await client.post("/login", data={"password": "x" * (MAX_FORM_BYTES - 100)})
        assert response.status_code == 403  # read, and it is not the password

    async def test_a_length_that_is_not_a_number(self, client):
        response = await client.post(
            "/login", content=b"password=x", headers={"Content-Length": "abc"}
        )
        assert response.status_code == 413

    @pytest.mark.parametrize(
        ("content", "kind", "status"),
        [
            (b'{"password": "x"}', "application/json", 415),
            (b"--x\r\n\r\n--x--", "multipart/form-data; boundary=x", 415),
            (b"password=%FF%FE", "application/x-www-form-urlencoded", 400),
            ("password=ñ".encode(), "application/x-www-form-urlencoded", 400),
            (b"&".join(b"a%d=1" % n for n in range(60)), "application/x-www-form-urlencoded", 400),
            (b"", "", 403),  # an empty body is an empty form: no password
        ],
    )
    async def test_what_is_not_a_small_form(self, client, content, kind, status):
        response = await client.post("/login", content=content, headers={"Content-Type": kind})
        assert response.status_code == status
        assert_panel_headers(response)


class TestHeaders:
    async def test_on_every_status(self, signed, client, deps):
        token = csrf_of(deps, signed)
        seen = {
            200: await signed.get("/"),
            403: await signed.post("/logout"),
            404: await signed.get("/d/nothing-here-0000"),
            405: await signed.put("/"),
            413: await signed.post("/logout", data={"csrf": "x" * 70000}),
            415: await signed.post("/logout", content=b"{}", headers={"Content-Type": "a/b"}),
            303: await signed.post("/logout", data={"csrf": token}),  # last: it signs out
        }
        for status, response in seen.items():
            assert response.status_code == status
            assert_panel_headers(response)

    async def test_the_panels_own_headers_win(self, signed):
        """The stylesheet would be cached and a page would carry its own values."""
        css = await signed.get("/_pdftunnel/panel.css")
        assert css.headers.get_list("cache-control") == ["no-store"]

    async def test_an_unexpected_error_has_them_too(self, signed, deps, monkeypatch, caplog):
        def boom(count):
            raise RuntimeError("boom")

        monkeypatch.setattr(deps.actions, "latest", boom)
        with caplog.at_level(logging.ERROR):
            response = await signed.get("/log")
        assert response.status_code == 500 and response.text == "Internal server error\n"
        assert "boom" not in response.text
        assert_panel_headers(response)
        assert f"Unexpected error on GET {PANEL}/log" in caplog.text


class TestNoRedirectForASlash:
    @pytest.mark.parametrize("path", ["/login/", "/log/", "/d/catalogue-k3f9/", "/log//", "/d/"])
    async def test_an_extra_slash_is_not_found(self, signed, path):
        """Starlette's own redirect is an absolute address built from the request as the panel
        sees it: http:// behind an HTTPS proxy."""
        response = await signed.get(path)
        assert response.status_code == 404 and "location" not in response.headers
        assert response.text == "Not found\n"


class TestIdsFromTheAddress:
    @pytest.mark.parametrize(
        "raw",
        [
            "..",
            ".",
            "",
            "a/b",
            "../catalogue-k3f9",
            "catalogue-k3f9/..",
            "catalogue-k3f9\x00",
            "catalogue-k3f9\n",
            "Catalogue-k3f9",
            ".trash",
            ".incoming",
            "catalogue",
            "x" * 60 + "-abcd",
            "catalogue-k3f9.yaml",
            "%2e%2e",
            "catalogue k3f9",
        ],
    )
    def test_only_a_document_id_becomes_a_folder(self, tmp_path, raw):
        assert document_folder(tmp_path, raw) is None

    def test_a_document_id(self, tmp_path):
        assert document_folder(tmp_path, "catalogue-k3f9") == tmp_path / "catalogue-k3f9"

    @pytest.mark.parametrize(
        "path",
        [
            "/d/%2e%2e",
            "/d/%2e%2e%2fconfig.yaml",
            "/d/..%2f..%2fconfig.yaml",
            "/d/a%2Fb",
            "/d/catalogue-k3f9%00",
            "/d/catalogue-k3f9%0A",
            "/d/.trash",
            "/d/" + "x" * 300,
            "/d/CATALOGUE-K3F9",
            "/d/nothing-here-0000",
        ],
    )
    async def test_hostile_ids_are_not_found(self, signed, path):
        response = await signed.get(path)
        assert response.status_code == 404 and response.text == "Not found\n"


async def test_the_access_log_line(signed, caplog):
    with caplog.at_level(logging.INFO, logger="pdftunnel.access"):
        await signed.get("/log")
        await signed.get("/healthz")
    lines = [r.getMessage() for r in caplog.records if r.name == "pdftunnel.access"]
    assert len(lines) == 1 and lines[0].startswith(f"203.0.113.5 GET {PANEL}/log 200 ")


async def test_other_scopes(deps):
    app = create_panel_app(deps)
    sent = []

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        sent.append(message)

    await app({"type": "websocket", "path": "/", "headers": []}, receive, send)
    assert all(message["type"] != "websocket.accept" for message in sent)


class TestTheGuardAlone:
    """The middleware around a tiny application, for what the panel's own pages never do."""

    @staticmethod
    def scope(method: str, path: str, **headers: str) -> dict[str, Any]:
        raw = [(b"host", PANEL.encode())]
        raw += [
            (name.replace("_", "-").encode(), value.encode()) for name, value in headers.items()
        ]
        return {"type": "http", "method": method, "path": path, "headers": raw}

    async def test_a_client_that_goes_away_while_its_form_is_read(self):
        from pdftunnel.panel.guard import RefusedError, read_small_body

        async def gone():
            return {"type": "http.disconnect"}

        with pytest.raises(RefusedError) as info:
            await read_small_body(self.scope("POST", "/login"), gone)
        assert info.value.status == 400

    async def test_a_form_that_arrives_in_pieces(self):
        from pdftunnel.panel.guard import parse_form, read_small_body

        pieces = [
            {"type": "http.request", "body": b"password=a%20b", "more_body": True},
            {"type": "http.request", "body": b"&password=second&x=", "more_body": False},
        ]

        async def receive():
            return pieces.pop(0)

        body = await read_small_body(self.scope("POST", "/login"), receive)
        assert parse_form(body) == {"password": "a b", "x": ""}  # of two, the first

    async def test_an_error_after_the_answer_began_is_raised(self, deps):
        from pdftunnel.panel.guard import Guard

        async def late(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            raise RuntimeError("late")

        guard = Guard(late, panel_host=lambda: PANEL, sessions=deps.sessions, rule=deps.rule)
        sent = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        with pytest.raises(RuntimeError, match="late"):
            await guard(self.scope("GET", "/login"), receive, send)
        assert dict(sent[0]["headers"])[b"cache-control"] == b"no-store"

    async def test_an_upload_is_not_read_here(self, deps):
        """Its handler meets the csrf field in the stream, before the file. The session and the
        Origin are still checked here, before a byte of the body."""
        from pdftunnel.panel.guard import SESSION_KEY, Guard

        seen = {}

        async def upload(scope, receive, send):
            seen["session"] = scope[SESSION_KEY]
            seen["first"] = await receive()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        guard = Guard(
            upload,
            panel_host=lambda: PANEL,
            sessions=deps.sessions,
            rule=deps.rule,
            uploads=lambda path: path == "/new",
        )
        read = 0

        async def receive():
            nonlocal read
            read += 1
            return {"type": "http.request", "body": b"the file", "more_body": False}

        async def run(**headers: str) -> int:
            sent = []

            async def send(message):
                sent.append(message)

            await guard(self.scope("POST", "/new", **headers), receive, send)
            return int(sent[0]["status"])

        value, session = deps.sessions.issue(7)
        cookie = f"{COOKIE}={value}"
        assert await run() == 303 and read == 0  # no session: not a byte is read
        assert await run(cookie=cookie, origin="https://evil.example") == 403 and read == 0
        assert await run(cookie=cookie, content_type="multipart/form-data; boundary=x") == 200
        assert seen["session"] == session and seen["first"]["body"] == b"the file" and read == 1


async def never() -> dict[str, Any]:
    """A body that does not come: the wait that the server below never ends by itself."""
    await asyncio.Event().wait()
    raise AssertionError("nothing sets that event")  # pragma: no cover


def pieces_every(seconds: float, messages: list[dict[str, Any]]) -> Any:
    """A `receive` that hands out one message after each pause, then waits for good."""
    left = list(messages)

    async def receive() -> dict[str, Any]:
        if not left:
            return await never()
        await asyncio.sleep(seconds)
        return left.pop(0)

    return receive


class TestABodyThatStopsArriving:
    """The server below has no time limit for a request's body: a POST whose body never came
    stayed open for good. The panel ends it itself, with 408 and a closed connection."""

    @staticmethod
    async def ask(
        app: Any, scope: dict[str, Any], receive: Any
    ) -> tuple[int, dict[str, str], bytes]:
        sent: list[dict[str, Any]] = []

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)

        await app(scope, receive, send)
        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        headers = {name.decode(): value.decode() for name, value in sent[0]["headers"]}
        return int(sent[0]["status"]), headers, body

    @staticmethod
    def form(path: str = "/login", **headers: str) -> dict[str, Any]:
        return TestTheGuardAlone.scope(
            "POST", path, content_type="application/x-www-form-urlencoded", **headers
        )

    async def test_a_small_form_that_never_comes(self, deps, paths, caplog):
        deps.body_seconds = 0.05
        started = time.monotonic()
        with caplog.at_level(logging.INFO, logger="pdftunnel.access"):
            status, headers, body = await self.ask(
                create_panel_app(deps), self.form(content_length="24"), never
            )
        assert (status, body) == (408, b"Request timeout\n")
        assert time.monotonic() - started < 5
        # What is left of the body cannot be told from a new request: the connection is over
        assert headers["connection"] == "close"
        for name, value in HEADERS.items():
            assert headers[name] == value
        assert "set-cookie" not in headers
        assert not paths.actions_file.exists()  # no password was looked at
        assert f"POST {PANEL}/login 408 " in caplog.text and "Traceback" not in caplog.text

    async def test_a_small_form_that_stops_half_way(self, deps):
        deps.body_seconds = 0.05
        half = pieces_every(0, [{"type": "http.request", "body": b"passw", "more_body": True}])
        status, headers, _ = await self.ask(create_panel_app(deps), self.form(), half)
        assert status == 408 and headers["connection"] == "close"

    async def test_a_small_form_sent_a_byte_at_a_time(self, deps):
        """Every piece comes in time, the whole never does. The sign-in needs no session, so
        a stranger could hold a request open for as long as 64 KiB last."""
        deps.body_seconds = 0.15
        drip = pieces_every(0.02, [{"type": "http.request", "body": b"p", "more_body": True}] * 200)
        started = time.monotonic()
        status, _, _ = await self.ask(create_panel_app(deps), self.form(), drip)
        assert status == 408 and time.monotonic() - started < 2  # not the 4 s of 200 pieces

    async def test_a_form_of_a_signed_in_page_too(self, signed, deps):
        deps.body_seconds = 0.05
        scope = self.form("/d/download-a1b2/disable", cookie=f"{COOKIE}={signed.cookies[COOKIE]}")
        status, headers, _ = await self.ask(create_panel_app(deps), scope, never)
        assert status == 408 and headers["connection"] == "close"

    async def test_a_small_form_in_pieces_within_the_time_is_read(self, deps):
        from pdftunnel.panel.guard import FORM_KEY, Guard

        seen: dict[str, Any] = {}

        async def page(scope: Any, receive: Any, send: Any) -> None:
            seen["form"] = scope[FORM_KEY]
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        guard = Guard(
            page, panel_host=lambda: PANEL, sessions=deps.sessions, rule=deps.rule, body_seconds=2
        )
        slow = pieces_every(
            0.02,
            [
                {"type": "http.request", "body": b"password=", "more_body": True},
                {"type": "http.request", "body": b"a%20b", "more_body": False},
            ],
        )
        status, headers, _ = await self.ask(guard, self.form(), slow)
        assert status == 200 and seen["form"] == {"password": "a b"}
        assert "connection" not in headers  # only a request that was cut closes it

    async def test_no_limit_where_no_body_is_read(self, deps):
        """A GET is handed on with the server's own `receive`: nothing here waits for a body,
        and a page that takes its time is not a body that stalled."""
        from pdftunnel.panel.guard import Guard

        handed: list[Any] = []

        async def page(scope: Any, receive: Any, send: Any) -> None:
            handed.append(receive)
            await asyncio.sleep(0.05)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        guard = Guard(
            page,
            panel_host=lambda: PANEL,
            sessions=deps.sessions,
            rule=deps.rule,
            body_seconds=0.01,
        )
        scope = TestTheGuardAlone.scope("GET", "/login")
        status, headers, _ = await self.ask(guard, scope, never)
        assert status == 200 and handed == [never] and "connection" not in headers

    async def test_the_sixty_seconds(self, deps):
        from pdftunnel.panel.guard import BODY_SECONDS
        from pdftunnel.panel.pages import PanelDeps

        assert BODY_SECONDS == 60.0
        assert PanelDeps.__dataclass_fields__["body_seconds"].default == 60.0


class TestKeptArriving:
    """The limit of an upload: between two pieces, never for the whole of it."""

    @staticmethod
    def piece(body: bytes, more: bool = True) -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": more}

    async def test_a_pause_that_is_too_long(self):
        from pdftunnel.panel.guard import BodyStalledError, kept_arriving

        receive = kept_arriving(pieces_every(0, [self.piece(b"one")]), 0.05)
        assert (await receive())["body"] == b"one"
        with pytest.raises(BodyStalledError):
            await receive()

    async def test_nothing_at_all(self):
        from pdftunnel.panel.guard import BodyStalledError, kept_arriving

        with pytest.raises(BodyStalledError):
            await kept_arriving(never, 0.05)()

    async def test_slow_but_arriving_is_never_cut(self):
        """Eight pieces 30 ms apart take a quarter of a second, with a limit of 150 ms."""
        from pdftunnel.panel.guard import kept_arriving

        messages = [self.piece(b"x")] * 7 + [self.piece(b"end", more=False)]
        receive = kept_arriving(pieces_every(0.03, messages), 0.15)
        started = time.monotonic()
        bodies = [(await receive())["body"] for _ in messages]
        assert bodies == [b"x"] * 7 + [b"end"] and time.monotonic() - started > 0.2

    async def test_after_the_last_piece_a_long_wait_is_fine(self):
        from pdftunnel.panel.guard import kept_arriving

        gone = {"type": "http.disconnect"}
        receive = kept_arriving(pieces_every(0.1, [self.piece(b"all", more=False), gone]), 0.5)
        assert (await receive())["body"] == b"all"
        # The same wrapper, asked again after the body ended: 100 ms pass against no limit
        assert await receive() == gone

    async def test_a_client_that_goes_away_ends_the_limit_too(self):
        from pdftunnel.panel.guard import kept_arriving

        gone = {"type": "http.disconnect"}
        receive = kept_arriving(pieces_every(0.05, [gone, gone]), 0.2)
        assert await receive() == gone and await receive() == gone

    async def test_a_stop_from_outside_stays_a_stop(self):
        """The server's cancel at a stop is not a body that stalled."""
        from pdftunnel.panel.guard import kept_arriving

        task = asyncio.ensure_future(kept_arriving(never, 60)())
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


class TestWhatTheThirdReviewFound:
    @pytest.mark.parametrize("origin", ["http://[", "http://[::1", "https://[files.example.com"])
    async def test_an_origin_that_cannot_be_read_is_a_foreign_one(self, client, origin, caplog):
        """It answered 500 with a traceback, and the sign-in needs no session."""
        with caplog.at_level(logging.ERROR):
            response = await client.post(
                "/login", data={"password": PASSWORD}, headers={"Origin": origin}
            )
        assert response.status_code == 403 and "set-cookie" not in response.headers
        assert "Unexpected error" not in caplog.text

    async def test_a_request_the_stop_cuts_is_answered_and_ends_quietly(self, deps):
        import asyncio

        from pdftunnel.panel.guard import Guard

        started = asyncio.Event()

        async def slow(scope, receive, send):
            started.set()
            await asyncio.sleep(60)

        guard = Guard(slow, panel_host=lambda: PANEL, sessions=deps.sessions, rule=deps.rule)
        sent = []

        async def send(message):
            sent.append(message)

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        scope = TestTheGuardAlone.scope("GET", "/login")
        task = asyncio.create_task(guard(scope, receive, send))
        await started.wait()
        task.cancel()
        await task  # no CancelledError leaves the guard
        assert sent[0]["status"] == 503
        assert dict(sent[0]["headers"])[b"cache-control"] == b"no-store"
