"""The sign-in, the pages that show, the languages, the action log's lines."""

import ipaddress
import json
import re
from typing import Any

import httpx
import pytest

from pdftunnel.panel import create_panel_app
from pdftunnel.panel.session import COOKIE
from pdftunnel.web.middleware import AddressRule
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

    async def test_a_trusted_proxy_is_believed_its_last_value(self, deps, paths):
        deps.rule = AddressRule(trusted_proxies=(ipaddress.ip_network("203.0.113.5/32"),))
        transport = httpx.ASGITransport(app=create_panel_app(deps), client=("203.0.113.5", 4000))
        async with httpx.AsyncClient(transport=transport, base_url=f"https://{PANEL}") as proxied:
            forwarded = {"X-Forwarded-For": "198.51.100.1, 192.0.2.77"}
            for _ in range(5):
                await proxied.post("/login", data={"password": "wrong"}, headers=forwarded)
            held = await proxied.post("/login", data={"password": PASSWORD}, headers=forwarded)
            other = {"X-Forwarded-For": "192.0.2.78"}
            free = await proxied.post("/login", data={"password": PASSWORD}, headers=other)
        assert held.status_code == 429 and free.status_code == 303
        assert {entry["address"] for entry in log_lines(paths)} == {"192.0.2.77", "192.0.2.78"}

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


class TestTheMenu:
    """Two rows on every width: the name with a quiet sign-out, and four tabs. In its first
    shape it was links and a button mixed, in three lines on a phone."""

    @pytest.mark.parametrize(
        ("path", "tab"),
        [
            ("/", "Documents"),
            ("/d/download-a1b2", "Documents"),
            ("/new", "New"),
            ("/trash", "Trash"),
            ("/log", "Log"),
        ],
    )
    async def test_the_open_page_is_marked(self, signed, path, tab):
        html = (await signed.get(path, params={"lang": "en"})).text
        html = html[html.index('<nav class="tabs">') : html.index("</nav>")]
        tabs = re.findall(r'<a href="(/[a-z]*)"( aria-current="page")?>([^<]+)</a>', html)
        assert [(address, words) for address, _, words in tabs] == [
            ("/", "Documents"),
            ("/new", "New"),
            ("/trash", "Trash"),
            ("/log", "Log"),
        ]
        assert [words for _, current, words in tabs if current] == [tab]

    async def test_sign_out_is_a_form_and_not_a_tab(self, signed):
        html = (await signed.get("/")).text
        menu = html[html.index('<nav class="tabs">') : html.index("</nav>")]
        assert "<form" not in menu and "<button" not in menu
        assert '<form method="post" action="/logout">' in html
        assert '<button type="submit" class="quiet">Cerrar sesión</button>' in html
        assert ">Nuevo</a>" in menu and "Nuevo documento" not in menu

    async def test_no_menu_without_a_session(self, client):
        html = (await client.get("/login")).text
        assert '<nav class="tabs">' not in html and "/logout" not in html


class TestTheListOfDocuments:
    async def test_newest_first_then_by_title(self, signed, deps, paths):
        """What was just uploaded is on top; what has no time of its own follows, by title."""
        for doc_id, title, created in (
            ("old-0ld1", "Zeta", "2026-01-01T00:00:00Z"),
            ("new-n3w1", "Alfa", "2026-12-07T08:00:00Z"),
            ("mid-m1d1", "Eme", "2026-06-01T00:00:00Z"),
        ):
            write_document(
                paths,
                doc_id,
                {
                    "host": OTHER,
                    "path": f"/{doc_id}",
                    "file": "a.pdf",
                    "title": title,
                    "created": created,
                },
            )
        deps.source.reconfigure()
        html = (await signed.get("/")).text
        other = html[html.index(f"<h2>{OTHER}") :]
        names = re.findall(r'<a class="name" href="/d/[^"]+">([^<]+)</a>', other)
        assert names == ["Alfa", "Eme", "Zeta", "x.pdf"]  # the last one was made by hand

    async def test_each_card_copies_its_own_link(self, signed, deps, paths):
        write_document(
            paths, "zz-broken-b4d1", {"host": "gone.example", "path": "/b", "file": "a.pdf"}
        )
        deps.source.reconfigure()
        html = (await signed.get("/", params={"lang": "en"})).text
        button = (
            f'<button type="button" class="copy" data-copy-value="https://{HOST}/download" '
            'data-copied="Copied" hidden>Copy the link</button>'
        )
        assert button in html  # hidden until the small script shows it
        assert "gone.example/b" in html and 'data-copy-value="https://gone.example/b"' not in html
        # One per document that has its address: not the two broken ones (the other one needs a
        # login that this configuration does not have)
        assert html.count('class="state broken"') == 2
        assert html.count("data-copy-value=") == html.count('class="card row"') - 2

    async def test_the_state_sits_next_to_the_title(self, signed):
        html = (await signed.get("/", params={"lang": "en"})).text
        assert re.search(
            r'<span class="head">\s*<a class="name" href="/d/off-0ff1">o.pdf</a>\s*'
            r'<span class="state off">Off</span>\s*</span>',
            html,
        )


class TestTheForms:
    async def test_the_address_is_one_plain_field(self, signed):
        """Until 2.3 it was a choice: typed, or a secret one made by the panel."""
        for page in ("/new", "/d/download-a1b2"):
            html = (await signed.get(page, params={"lang": "en"})).text
            assert "address_mode" not in html and "secret" not in html.lower()
            field = re.search(r'<input id="address"[^>]*>', html)
            assert field is not None and " required " in field[0]
            # A phone must not change what is typed
            for attribute in ('autocapitalize="none"', 'autocorrect="off"', 'spellcheck="false"'):
                assert attribute in field[0]

    async def test_every_setting_is_a_plain_field(self, signed, deps, paths):
        """Until 2.3 three of them sat in a fold, "More options", and were easy to miss."""
        html = (await signed.get("/new", params={"lang": "en"})).text
        assert "<details" not in html and "<summary" not in html and "More options" not in html
        names = ("title", "address", "description", "listed", "disposition", "video")
        places = [html.index(f'name="{name}"') for name in names]
        assert places == sorted(places)
        # The file is still the last field: the server needs the text fields first
        assert places[-1] < html.index('name="file"')
        # The name the reader saves is the uploaded file's own: no field asks for it
        assert 'name="filename"' not in html

    @pytest.mark.parametrize(
        "route",
        [{}, {"video": "https://video.example/watch/abc"}, {"disposition": "attachment"}],
    )
    async def test_a_documents_page_shows_them_too(self, signed, deps, paths, route):
        write_document(
            paths,
            "more-m0r3",
            {"host": HOST, "path": "/more", "file": "a.pdf", **route},
            {"a.pdf": PDF},
        )
        deps.source.reconfigure()
        html = (await signed.get("/d/more-m0r3")).text
        assert "<details" not in html
        for name in ("disposition", "video"):
            assert f'name="{name}"' in html
        # Neither the settings nor the replacement ask for the name the reader saves
        assert 'name="filename"' not in html
        if "video" in route:
            assert 'value="https://video.example/watch/abc"' in html
        chosen = route.get("disposition", "inline")
        assert f'<option value="{chosen}" selected>' in html

    async def test_a_mistake_in_one_of_them_is_said_at_its_field(self, signed, deps):
        form = {
            "csrf": csrf_of(deps, signed),
            "title": "T",
            "host": HOST,
            "address": "/download",
            "video": "http://not-https.example/x",
        }
        response = await signed.post("/d/download-a1b2", data=form)
        assert response.status_code == 400
        html = response.text
        assert html.index('id="video"') < html.index('id="video-error"')

    async def test_one_public_name_is_not_asked_for(self, signed, deps, paths):
        from pdftunnel.config.schema import Config

        several = (await signed.get("/new")).text
        assert '<select id="host" name="host">' in several
        deps.source.reconfigure(Config(hosts=[HOST], panel={"host": PANEL}))
        for path in ("/new", "/d/download-a1b2"):
            html = (await signed.get(path)).text
            assert '<select id="host"' not in html and 'for="host"' not in html
            assert f'<input type="hidden" name="host" value="{HOST}">' in html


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
        assert '<span class="state off">Off</span>' in off and ">Switch on</button>" in off
        missing = (await signed.get("/d/missing-m1ss", params={"lang": "en"})).text
        # Said on the file's own line, not as a second "Problem"
        assert "<dt>File</dt>\n    <dd>gone.pdf · The file is missing</dd>" in missing
        assert "<dt>Problem</dt>" not in missing

    async def test_the_order_of_the_page(self, signed, paths):
        """What is used most comes first: the link, then on or off and the pin with the
        opens, then the settings, the new file, the facts, and last what is used least."""
        html = (await signed.get("/d/download-a1b2", params={"lang": "en"})).text
        marks = [
            'id="link"',
            '<span class="state on">On</span>',
            "Opens: <strong>0</strong>",
            'action="/d/download-a1b2/disable"',
            'action="/d/download-a1b2" class="card"',
            'id="video"',
            'action="/d/download-a1b2/file"',
            "<dt>File</dt>",
            'action="/d/download-a1b2/delete"',
        ]
        places = [html.index(mark) for mark in marks]
        assert places == sorted(places)

    async def test_with_a_form_the_facts_say_only_what_it_does_not(self, signed):
        html = (await signed.get("/d/download-a1b2", params={"lang": "en"})).text
        terms = re.findall(r"<dt>([^<]+)</dt>", html)
        assert terms == ["File", "Size", "Date"]  # made by hand: no times of its own
        folder = (await signed.get("/d/docs-d0c5", params={"lang": "en"})).text
        assert re.findall(r"<dt>([^<]+)</dt>", folder) == [
            "Public name",
            "Address",
            "Switched on",
            "On the list page",
            "Folder",
        ]

    async def test_without_a_form_the_facts_say_everything(self, signed, deps, paths):
        write_document(
            paths,
            "folder-f0ld",
            {
                "host": HOST,
                "path": "/folder/",
                "dir": "files",
                "description": "Every manual.",
                "video": "https://video.example/watch/abc",
            },
            {"files/a.pdf": PDF},
        )
        deps.source.reconfigure()
        html = (await signed.get("/d/folder-f0ld", params={"lang": "en"})).text
        assert "<dt>Short description</dt>\n    <dd>Every manual.</dd>" in html
        assert "<dt>Video link</dt>\n    <dd>https://video.example/watch/abc</dd>" in html

    async def test_a_broken_document_does_not_say_switched_on(self, signed, deps, paths):
        write_document(
            paths, "zz-broken-b4d1", {"host": "gone.example", "path": "/b", "file": "a.pdf"}
        )
        deps.source.reconfigure()
        html = (await signed.get("/d/zz-broken-b4d1", params={"lang": "en"})).text
        assert '<span class="state broken">Broken</span>' in html
        terms = re.findall(r"<dt>([^<]+)</dt>", html)
        assert terms.count("Problem") == 1 and "Switched on" not in terms
        assert "<dd>a.pdf · The file is missing</dd>" in html
        assert "/disable" not in html and "/enable" not in html and "/pin" not in html
        assert 'action="/d/zz-broken-b4d1/delete"' in html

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
        places = [
            html.index("Moved to the trash</strong>"),
            html.index("Settings changed</strong>"),
            html.index("Signed in</strong>"),
        ]
        assert places == sorted(places)
        # The document by its title, as a link while it is there
        assert '<a href="/d/catalogue-k3f9">Catálogo 2026.pdf</a>' in html
        assert "/d/../../etc" not in html and "etc" not in html  # only what can be a document
        assert "&lt;b&gt;bold&lt;/b&gt;" in html
        assert "<table" not in html  # a table was cut off at a phone's edge

    async def test_two_hundred_lines(self, signed, deps):
        for number in range(205):
            deps.actions.record("login", f"address-{number}")
        html = (await signed.get("/log")).text
        assert html.count('<li class="card">') == 200
        assert "address-204<" in html and "address-4<" not in html

    async def test_in_the_panels_language_with_a_time_that_reads(self, signed, deps, paths):
        for action in ("login", "login_failed", "logout", "create", "update", "replace"):
            deps.actions.record(action, "203.0.113.5")
        for action in ("enable", "disable", "delete", "restore", "purge", "pin", "unpin"):
            deps.actions.record(action, "203.0.113.5", "download-a1b2")
        spanish = (await signed.get("/log")).text
        for words in ("Sesión iniciada", "Contraseña incorrecta", "Subido", "Desfijado"):
            assert f"<strong>{words}</strong>" in spanish
        english = (await signed.get("/log", params={"lang": "en"})).text
        for words in ("Signed in", "Wrong password", "Signed out", "Uploaded", "Unpinned"):
            assert f"<strong>{words}</strong>" in english
        assert "login_failed" not in english and "unpin<" not in english
        assert re.search(r"<span>\d{4}-\d\d-\d\d \d\d:\d\d UTC</span>", english)
        assert not re.search(r"\d{4}-\d\d-\d\dT", english)  # not the log's own raw time

    async def test_a_document_that_is_gone_and_a_line_nobody_wrote(self, signed, deps, paths):
        deps.actions.record("delete", "203.0.113.5", "gone-g0n3")
        with paths.actions_file.open("a", encoding="utf-8") as file:
            file.write('{"time": "yesterday", "action": "<i>odd</i>", "id": "catalogue-k3f9"}\n')
            file.write('{"time": "2026-12-07T08:06:43", "action": 7}\n')
        html = (await signed.get("/log", params={"lang": "en"})).text
        assert " · gone-g0n3</span>" in html and 'href="/d/gone-g0n3"' not in html
        # A word the panel does not know, and a time that is not one: as they are, escaped
        assert (
            "<strong>&lt;i&gt;odd&lt;/i&gt;</strong>" in html and "<span>yesterday</span>" in html
        )
        assert "<span>2026-12-07T08:06:43</span>" in html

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
