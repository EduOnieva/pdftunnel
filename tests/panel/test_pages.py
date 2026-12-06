"""The sign-in, the pages that show, the languages, the action log's lines."""

import json
import re
from typing import Any

import pytest

from pdftunnel.panel.session import COOKIE
from tests.conftest import HOST, OTHER, PDF, write_document
from tests.panel.conftest import PANEL, PASSWORD, csrf_of
from tests.panel.test_guard import assert_panel_headers


def log_lines(paths) -> list[dict[str, Any]]:
    if not paths.actions_file.exists():
        return []
    return [json.loads(line) for line in paths.actions_file.read_text().splitlines()]


class TestSignIn:
    async def test_the_right_password(self, client, paths):
        response = await client.post("/login", data={"password": PASSWORD})
        assert response.status_code == 303
        # Always to /: no "next page" value could send a browser somewhere else
        assert response.headers["location"] == "/"
        cookie = response.headers["set-cookie"]
        name, _, rest = cookie.partition("=")
        assert name == "__Host-pdftunnel"
        attributes = [part.strip() for part in rest.split(";")[1:]]
        assert attributes == ["Max-Age=604800", "Path=/", "Secure", "HttpOnly", "SameSite=Strict"]
        assert_panel_headers(response)
        assert (await client.get("/")).status_code == 200
        assert [(e["action"], e["address"]) for e in log_lines(paths)] == [("login", "203.0.113.5")]

    async def test_the_cookie_lives_as_long_as_session_days(self, client, deps):
        from pdftunnel.config.schema import Config

        deps.source.reconfigure(Config(hosts=[HOST], panel={"host": PANEL, "session_days": 2}))
        response = await client.post("/login", data={"password": PASSWORD})
        assert "Max-Age=172800;" in response.headers["set-cookie"]

    async def test_a_next_page_in_the_address_is_ignored(self, client):
        response = await client.post(
            "/login?next=https://evil.example/", data={"password": PASSWORD, "next": "//evil"}
        )
        assert response.headers["location"] == "/"

    async def test_a_wrong_password(self, client, paths):
        response = await client.post("/login", data={"password": "not the password!"})
        assert response.status_code == 403 and "set-cookie" not in response.headers
        assert "Esa no es la contraseña." in response.text  # the panel opens in Spanish
        assert "not the password!" not in response.text
        assert (await client.get("/")).status_code == 303
        lines = log_lines(paths)
        assert [(e["action"], e["address"]) for e in lines] == [("login_failed", "203.0.113.5")]
        assert "not the password!" not in paths.actions_file.read_text()  # never a password

    @pytest.mark.parametrize("data", [{}, {"password": ""}, {"other": "x"}])
    async def test_no_password_is_a_wrong_password(self, client, data):
        assert (await client.post("/login", data=data)).status_code == 403

    async def test_the_limit(self, client, clock, paths, deps):
        for _ in range(5):
            assert (await client.post("/login", data={"password": "wrong"})).status_code == 403
        blocked = await client.post("/login", data={"password": PASSWORD})  # the right one
        assert blocked.status_code == 429 and "set-cookie" not in blocked.headers
        assert blocked.headers["retry-after"] == "901"
        assert "Demasiadas contraseñas incorrectas" in blocked.text
        assert 'type="password"' not in blocked.text  # no form while waiting
        assert_panel_headers(blocked)
        clock.now += 15 * 60 - 1
        assert (await client.post("/login", data={"password": PASSWORD})).status_code == 429
        clock.now += 1
        assert (await client.post("/login", data={"password": PASSWORD})).status_code == 303
        actions = [entry["action"] for entry in log_lines(paths)]
        assert actions == ["login_failed"] * 5 + ["login"]  # a refused try is not checked

    async def test_another_address_is_not_held_up(self, client, deps):
        for _ in range(5):
            await client.post("/login", data={"password": "wrong"})
        deps.limit.failed("198.51.100.9")
        assert deps.limit.wait_seconds("198.51.100.9") == 0
        assert deps.limit.wait_seconds("203.0.113.5") > 0

    async def test_the_panel_never_believes_cf_connecting_ip(self, client, paths):
        """A new value of that header at every try would walk around the limit."""
        for number in range(5):
            response = await client.post(
                "/login",
                data={"password": "wrong"},
                headers={"Cf-Connecting-Ip": f"198.51.100.{number}"},
            )
            assert response.status_code == 403
        blocked = await client.post(
            "/login", data={"password": PASSWORD}, headers={"Cf-Connecting-Ip": "192.0.2.77"}
        )
        assert blocked.status_code == 429
        assert {entry["address"] for entry in log_lines(paths)} == {"203.0.113.5"}

    async def test_a_forwarded_address_only_from_a_trusted_proxy(self, client, deps, paths):
        forwarded = {"X-Forwarded-For": "192.0.2.77"}
        await client.post("/login", data={"password": "wrong"}, headers=forwarded)
        assert log_lines(paths)[-1]["address"] == "203.0.113.5"  # not trusted: the peer

    async def test_sign_out(self, signed, deps, paths):
        response = await signed.post("/logout", data={"csrf": csrf_of(deps, signed)})
        assert response.status_code == 303 and response.headers["location"] == "/login"
        cleared = response.headers["set-cookie"]
        assert cleared.startswith(f"{COOKIE}=; Max-Age=0; Path=/; Secure; HttpOnly")
        assert (await signed.get("/")).status_code == 303
        assert log_lines(paths)[-1]["action"] == "logout"


class TestLanguage:
    async def test_it_opens_in_the_panels_language(self, client):
        page = await client.get("/login")
        assert '<html lang="es">' in page.text and "Iniciar sesión" in page.text
        assert 'href="?lang=en"' in page.text and "set-cookie" not in page.headers

    async def test_the_link_switches_and_the_cookie_keeps_it(self, client):
        page = await client.get("/login?lang=en")
        assert '<html lang="en">' in page.text and "Sign in" in page.text
        assert page.headers["set-cookie"] == (
            "lang=en; Max-Age=31536000; Path=/; Secure; HttpOnly; SameSite=Lax"
        )
        assert 'href="?lang=es"' in page.text
        again = await client.get("/login")  # the cookie alone
        assert '<html lang="en">' in again.text and "set-cookie" not in again.headers

    @pytest.mark.parametrize("value", ["fr", "", "EN", "en;evil", "<script>"])
    async def test_another_value_is_ignored(self, client, value):
        page = await client.get("/login", params={"lang": value})
        assert '<html lang="es">' in page.text and "set-cookie" not in page.headers

    async def test_on_every_page_with_a_session(self, signed):
        for path in ("/", "/log", "/d/catalogue-k3f9"):
            page = await signed.get(path, params={"lang": "en"})
            assert '<html lang="en">' in page.text and "lang=en" in page.headers["set-cookie"]

    async def test_the_default_follows_config(self, client, deps):
        from pdftunnel.config.schema import Config

        deps.source.reconfigure(Config(hosts=[HOST], panel={"host": PANEL, "language": "en"}))
        assert '<html lang="en">' in (await client.get("/login")).text

    async def test_a_post_does_not_read_the_address(self, client):
        response = await client.post("/login?lang=en", data={"password": "wrong"})
        assert "Esa no es la contraseña." in response.text


class TestDocuments:
    async def test_grouped_by_host_name(self, signed, paths):
        paths.state_dir.mkdir()
        paths.counters_file.write_text(json.dumps({"catalogue-k3f9": 17}))
        html = (await signed.get("/", params={"lang": "en"})).text
        groups = re.findall(r"<h2>([^<]+)", html)
        assert [group.strip() for group in groups] == [HOST, OTHER]  # the order of hosts:
        assert 'href="/d/catalogue-k3f9">Catálogo 2026.pdf</a>' in html
        assert f"https://{HOST}/secret-k7f3q9x2" in html  # the full link
        assert "Opens: 17" in html and "Opens: 0" in html
        assert "Made by hand" in html  # the folder documents
        assert "Needs a Cloudflare login" in html
        assert "The file is missing" in html
        assert html.count('class="state off"') == 1

    async def test_the_link_is_percent_encoded(self, signed, deps, paths):
        write_document(
            paths, "spaced-sp4c", {"host": HOST, "path": "/price list/año", "file": "a.pdf"}
        )
        deps.source.reconfigure()
        html = (await signed.get("/")).text
        assert f"https://{HOST}/price%20list/a%C3%B1o" in html

    async def test_broken_documents_show_their_problem(self, signed, deps, paths):
        write_document(paths, "broken-b4d1", "host: [")
        write_document(paths, "away-a4a4", {"host": "away.example.net", "path": "/", "file": "a"})
        deps.source.reconfigure()
        html = (await signed.get("/", params={"lang": "en"})).text
        assert "With problems" in html and "route.yaml: not valid YAML" in html
        assert "away.example.net is not one of hosts:" in html
        # The two above, and the fixture's Access document: this file has no access: settings
        assert html.count('class="state broken"') == 3
        page = await signed.get("/d/broken-b4d1")
        assert page.status_code == 200 and "not valid YAML" in page.text
        assert 'id="link"' not in page.text  # a broken document has no link to copy

    async def test_a_host_name_with_a_list_page_links_to_it(self, signed, deps, paths):
        paths.site_dir.mkdir()
        paths.pages_file.write_text(f"{OTHER}:\n  title: Guides\n")
        deps.source.reconfigure()
        html = (await signed.get("/", params={"lang": "en"})).text
        assert (
            f'href="https://{OTHER}/" target="_blank" rel="noopener noreferrer">List page' in html
        )
        assert html.count("List page</a>") == 1

    async def test_no_documents(self, signed, deps, paths):
        import shutil

        shutil.rmtree(paths.routes_dir)
        deps.source.reconfigure()
        assert "Aún no hay documentos." in (await signed.get("/")).text

    async def test_every_text_is_escaped(self, signed, deps, paths):
        write_document(
            paths,
            "script-scr1",
            {"host": HOST, "path": "/x", "file": "a.pdf", "title": "<script>alert(1)</script>"},
            {"a.pdf": PDF},
        )
        deps.source.reconfigure()
        for path in ("/", "/d/script-scr1"):
            html = (await signed.get(path)).text
            assert "<script>alert(1)" not in html and "&lt;script&gt;alert(1)" in html

    async def test_nothing_is_loaded_from_another_origin(self, signed):
        html = (await signed.get("/")).text
        assert re.findall(r'<script[^>]*src="([^"]+)"', html) == ["/_pdftunnel/panel.js"]
        assert re.findall(r'<link[^>]*href="([^"]+)"', html) == ["/_pdftunnel/panel.css"]
        assert "style=" not in html and "onclick" not in html  # the CSP allows neither


class TestOneDocument:
    async def test_its_link_its_settings_and_its_opens(self, signed, paths):
        paths.state_dir.mkdir()
        paths.counters_file.write_text(json.dumps({"download-a1b2": 3}))
        page = await signed.get("/d/download-a1b2", params={"lang": "en"})
        html = page.text
        assert page.status_code == 200
        assert f'<input id="link" type="text" readonly value="https://{HOST}/download">' in html
        assert 'data-copy="link"' in html and "Copy the link" in html
        assert "As a download" in html and "catalogue.pdf" in html
        assert "<strong>3</strong>" in html
        assert "Requests for the whole file that reached pdftunnel" in html
        assert "(300 s)" in html  # cache.max_age
        assert 'action="/d/download-a1b2"' in html and 'action="/d/download-a1b2/file"' in html

    async def test_a_folder_document_is_made_by_hand(self, signed):
        html = (await signed.get("/d/docs-d0c5", params={"lang": "en"})).text
        assert "files/ · Made by hand" in html

    async def test_a_document_that_is_switched_off_or_missing_its_file(self, signed):
        off = (await signed.get("/d/off-0ff1", params={"lang": "en"})).text
        assert "Switched on</dt>\n    <dd>No</dd>" in off
        missing = (await signed.get("/d/missing-m1ss", params={"lang": "en"})).text
        assert "The file is missing" in missing

    async def test_description_video_and_the_access_mark(self, signed, deps, paths):
        write_document(
            paths,
            "full-fu11",
            {
                "host": HOST,
                "path": "/full",
                "file": "a.pdf",
                "description": "Valid until June.",
                "video": "https://video.example/watch/abc",
                "access": True,
            },
            {"a.pdf": PDF},
        )
        from pdftunnel.config.schema import Config

        deps.source.reconfigure(
            Config(
                hosts=[HOST], panel={"host": PANEL}, access={"team_domain": "t", "audience": "a"}
            )
        )
        html = (await signed.get("/d/full-fu11", params={"lang": "en"})).text
        assert "Valid until June." in html and "https://video.example/watch/abc" in html
        assert "Needs a Cloudflare login" in html

    async def test_a_file_that_goes_away_while_the_page_is_built(
        self, signed, deps, paths, monkeypatch
    ):
        monkeypatch.setattr(
            deps.source.routes, "file_for", lambda entry: paths.routes_dir / "vanished.pdf"
        )
        html = (await signed.get("/d/download-a1b2", params={"lang": "en"})).text
        assert "The file is missing" in html

    async def test_times_written_by_the_panel_are_shown(self, signed, deps, paths):
        write_document(
            paths,
            "timed-t1m3",
            f'host: {HOST}\npath: /t\nfile: a.pdf\ncreated: "2026-12-03T10:12:00Z"\n',
            {"a.pdf": PDF},
        )
        deps.source.reconfigure()
        assert "2026-12-03 10:12 UTC" in (await signed.get("/d/timed-t1m3")).text


class TestTheLogPage:
    async def test_newest_first(self, signed, deps):
        deps.actions.record("login", "203.0.113.5")
        deps.actions.record("update", "203.0.113.5", "catalogue-k3f9", "title")
        deps.actions.record("delete", "203.0.113.5", "../../etc", "<b>bold</b>")
        html = (await signed.get("/log", params={"lang": "en"})).text
        assert html.index("delete") < html.index("update") < html.index(">login")
        assert '<a href="/d/catalogue-k3f9">catalogue-k3f9</a>' in html
        assert "/d/../../etc" not in html  # a link only for what can be a document
        assert "&lt;b&gt;bold&lt;/b&gt;" in html

    async def test_two_hundred_lines(self, signed, deps):
        for number in range(205):
            deps.actions.record("login", f"address-{number}")
        html = (await signed.get("/log")).text
        assert html.count("<tr>") == 201  # the heading and 200 lines
        assert "address-204<" in html and "address-4<" not in html

    async def test_empty(self, signed):
        assert "Nada todavía." in (await signed.get("/log")).text


async def test_a_full_line_of_sign_ins_answers_at_once(client, deps, monkeypatch, paths):
    """One is being checked and ten wait: one more is told to come back, and is not counted
    as a wrong password."""
    import asyncio
    import threading

    from pdftunnel.panel import password as module

    gate = threading.Event()

    def held(self, password):
        gate.wait(5)
        return password == PASSWORD

    monkeypatch.setattr(module.PasswordHash, "matches", held)
    waiting = [
        asyncio.create_task(client.post("/login", data={"password": "wrong"})) for _ in range(11)
    ]
    await asyncio.sleep(0.2)
    busy = await client.post("/login", data={"password": PASSWORD})
    assert busy.status_code == 503 and busy.headers["retry-after"] == "5"
    assert "Demasiados intentos de entrada a la vez." in busy.text
    assert 'type="password"' in busy.text  # the form is there, to try again
    assert_panel_headers(busy)
    gate.set()
    # They all came from one address: five are checked, then that address has to wait
    assert [r.status_code for r in await asyncio.gather(*waiting)] == [403] * 5 + [429] * 6
    assert len(log_lines(paths)) == 5  # the one that was sent away was never checked
