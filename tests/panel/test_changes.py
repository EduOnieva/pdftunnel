"""Uploads, settings, switches and the trash, through the panel's own pages."""

import asyncio
import itertools
import json
import os
import re
import stat
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from pdftunnel.config.schema import Config, Document
from pdftunnel.panel.changes import housekeeping
from pdftunnel.serve.responses import media_type_for
from pdftunnel.serve.routes import FileMatch, RouteTable
from pdftunnel.store import DocumentStore, read_document, utc_now
from tests.conftest import HOST, OTHER, PDF, write_document
from tests.panel.conftest import PANEL, csrf_of

BOUNDARY = "----panelboundary"


def served(paths) -> RouteTable:
    """What the public process would serve from the same folder."""
    config = Config(hosts=[HOST, OTHER])
    store = DocumentStore(paths.routes_dir)
    store.scan()
    return RouteTable(paths.routes_dir, config.hosts, store.resolve(config, utc_now()).entries)


def document_of(paths, doc_id: str) -> Document:
    parsed = read_document(paths.routes_dir / doc_id)
    assert isinstance(parsed, Document), parsed
    return parsed


def new_ids(paths, before: set[str]) -> list[str]:
    return sorted(
        {p.name for p in paths.routes_dir.iterdir() if not p.name.startswith(".")} - before
    )


def ids(paths) -> set[str]:
    return {p.name for p in paths.routes_dir.iterdir() if not p.name.startswith(".")}


def actions(paths) -> list[tuple[str, str | None]]:
    if not paths.actions_file.exists():
        return []
    lines = [json.loads(line) for line in paths.actions_file.read_text().splitlines()]
    return [(line["action"], line.get("id")) for line in lines]


_ADDRESSES = itertools.count(1)


async def upload(
    signed: httpx.AsyncClient,
    deps,
    content: bytes = PDF,
    name: str = "Price list.pdf",
    path: str = "/new",
    **fields: str,
) -> httpx.Response:
    # Every upload needs its own address: the form has no other way to one
    data = {
        "csrf": csrf_of(deps, signed),
        "title": "Price list",
        "host": HOST,
        "address": f"/upload-{next(_ADDRESSES)}",
        "enabled": "1",
    }
    data.update(fields)
    if path != "/new":
        data = {"csrf": data["csrf"], **fields}
    return await signed.post(path, data=data, files={"file": (name, content, "application/pdf")})


def raw_body(parts: list[tuple[str, str | None, bytes]]) -> bytes:
    """A multipart body written by hand: (name, file name or None, content) in this order."""
    body = b""
    for name, filename, content in parts:
        body += f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"'.encode()
        if filename is not None:
            body += f'; filename="{filename}"\r\nContent-Type: application/pdf'.encode()
        body += b"\r\n\r\n" + content + b"\r\n"
    return body + f"--{BOUNDARY}--\r\n".encode()


RAW = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
# The start of a file part, written by hand: what follows it is the file's own bytes
FILE_HEAD = (
    f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; filename="b.pdf"\r\n\r\n'
).encode()


class TestUpload:
    async def test_a_good_upload_is_served_from_the_same_folder(self, signed, deps, paths):
        before = ids(paths)
        response = await upload(signed, deps)
        assert response.status_code == 303
        (doc_id,) = new_ids(paths, before)
        assert response.headers["location"] == f"/d/{doc_id}?m=created"
        assert doc_id.startswith("price-list-")
        document = document_of(paths, doc_id)
        # The defaults: the file's own name, not listed, switched on
        assert re.fullmatch(r"/upload-\d+", document.path)
        assert document.file == "Price list.pdf" and document.filename == "Price list.pdf"
        assert document.title == "Price list" and document.enabled and not document.listed
        assert document.disposition.value == "inline" and not document.access
        assert document.created is not None and document.created == document.updated
        match = served(paths).match(HOST, document.path)
        assert isinstance(match, FileMatch) and match.path.read_bytes() == PDF
        assert list(paths.incoming_dir.iterdir()) == []
        assert actions(paths) == [("create", doc_id)]
        page = await signed.get(response.headers["location"] + "&lang=en")
        assert "The document is published. This is its link." in page.text
        assert f'value="https://{HOST}{document.path}"' in page.text

    async def test_every_setting_of_the_form(self, signed, deps, paths):
        before = ids(paths)
        response = await upload(
            signed,
            deps,
            host=OTHER,
            address="price-list/2027.pdf",  # no slash at the start: a person types it so
            disposition="attachment",
            description="Valid until June.",
            video="https://video.example/watch/abc",
            listed="1",
        )
        assert response.status_code == 303
        document = document_of(paths, new_ids(paths, before)[0])
        assert (document.host, document.path) == (OTHER, "/price-list/2027.pdf")
        assert document.filename == "Price list.pdf" and document.disposition.value == "attachment"
        assert document.description == "Valid until June." and document.listed
        assert document.video == "https://video.example/watch/abc"

    async def test_switched_off_when_the_tick_is_not_there(self, signed, deps, paths):
        before = ids(paths)
        data = {"csrf": csrf_of(deps, signed), "title": "Off", "host": HOST, "address": "/quiet"}
        await signed.post("/new", data=data, files={"file": ("a.pdf", PDF, "application/pdf")})
        assert not document_of(paths, new_ids(paths, before)[0]).enabled

    async def test_the_modes_of_what_was_written(self, signed, deps, paths):
        before = ids(paths)
        await upload(signed, deps)
        folder = paths.routes_dir / new_ids(paths, before)[0]
        assert stat.S_IMODE(folder.stat().st_mode) == 0o755
        for file in folder.iterdir():
            assert stat.S_IMODE(file.stat().st_mode) == 0o644, file.name

    async def test_the_route_yaml_is_written_in_order(self, signed, deps, paths):
        before = ids(paths)
        await upload(signed, deps, address="/ordered")
        text = (paths.routes_dir / new_ids(paths, before)[0] / "route.yaml").read_text()
        keys = [line.split(":")[0] for line in text.splitlines()]
        assert keys == [
            "host",
            "path",
            "file",
            "filename",
            "disposition",
            "title",
            "listed",
            "enabled",
            "access",
            "created",
            "updated",
        ]
        assert re.search(r"created: '\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ'", text)

    @pytest.mark.parametrize(
        ("name", "stored"),
        [
            ("../../x.pdf", "x.pdf"),
            ("a\x00b.pdf", "a-b.pdf"),
            ("x" * 300 + ".pdf", "x" * 96 + ".pdf"),
            ("...", "document.pdf"),
            (".htaccess", "htaccess.pdf"),
            ("route.yaml", "route.yaml.pdf"),
        ],
    )
    async def test_a_hostile_file_name(self, signed, deps, paths, name, stored):
        before = ids(paths)
        body = raw_body(
            [
                ("csrf", None, csrf_of(deps, signed).encode()),
                ("title", None, b"Hostile"),
                ("host", None, HOST.encode()),
                ("address", None, b"/by-hand"),
                ("file", name, PDF),
            ]
        )
        response = await signed.post("/new", content=body, headers=RAW)
        assert response.status_code == 303
        (doc_id,) = new_ids(paths, before)
        folder = paths.routes_dir / doc_id
        assert sorted(p.name for p in folder.iterdir()) == sorted([stored, "route.yaml"])
        assert document_of(paths, doc_id).file == stored
        # Nothing was written anywhere else
        assert (
            not (paths.config_dir / "x.pdf").exists() and not (paths.routes_dir / "x.pdf").exists()
        )


class TestRefusedUploads:
    async def test_not_a_pdf(self, signed, deps, paths):
        before = ids(paths)
        response = await upload(signed, deps, content=b"PK\x03\x04 a zip file", lang="en")
        assert response.status_code == 400 and "Esto no es un PDF." in response.text
        assert ids(paths) == before and list(paths.incoming_dir.iterdir()) == []
        assert 'value="Price list"' in response.text  # what was typed is still there

    async def test_too_big_by_what_the_request_says(self, signed, deps, paths):
        """Answered at once: not a byte of the body is read."""
        deps.source.reconfigure(Config(hosts=[HOST], panel={"host": PANEL, "upload_max_mb": 1}))
        read = 0

        async def body() -> AsyncIterator[bytes]:
            nonlocal read
            for _ in range(10):
                read += 1
                yield b"x" * 1024

        headers = {**RAW, "Content-Length": str(3 * 1024 * 1024)}
        response = await signed.post("/new", content=body(), headers=headers)
        assert response.status_code == 413 and read == 0
        assert "El archivo pesa más de 1 MB." in response.text
        assert list(paths.incoming_dir.iterdir()) == []

    async def test_too_big_by_the_bytes_that_arrive(self, signed, deps, paths):
        deps.source.reconfigure(Config(hosts=[HOST], panel={"host": PANEL, "upload_max_mb": 1}))
        before = ids(paths)
        pieces = 0
        head = raw_body(
            [
                ("csrf", None, csrf_of(deps, signed).encode()),
                ("title", None, b"Big"),
                ("host", None, HOST.encode()),
                ("address", None, b"/by-hand"),
            ]
        ).rsplit(f"--{BOUNDARY}--".encode(), 1)[0]
        head += FILE_HEAD + b"%PDF-"

        async def body() -> AsyncIterator[bytes]:
            nonlocal pieces
            yield head
            for _ in range(4000):  # 4 MB would come, with no Content-Length
                pieces += 1
                yield b"x" * 1024

        response = await signed.post("/new", content=body(), headers=RAW)
        assert response.status_code == 413
        assert pieces < 1100  # stopped at the limit, not at the end
        assert ids(paths) == before and list(paths.incoming_dir.iterdir()) == []

    async def test_an_upload_that_was_cut_is_never_stored(self, signed, deps, paths):
        before = ids(paths)
        whole = raw_body(
            [
                ("csrf", None, csrf_of(deps, signed).encode()),
                ("title", None, b"Cut"),
                ("host", None, HOST.encode()),
                ("address", None, b"/by-hand"),
                ("file", "c.pdf", PDF + b"x" * 5000),
            ]
        )
        response = await signed.post("/new", content=whole[:-2000], headers=RAW)
        assert response.status_code == 400
        assert ids(paths) == before and list(paths.incoming_dir.iterdir()) == []

    async def test_a_refused_field_does_not_read_the_file(self, signed, deps, paths):
        """The text fields come first: a mistake in the address is answered at once."""
        pieces = 0
        head = raw_body(
            [
                ("csrf", None, csrf_of(deps, signed).encode()),
                ("title", None, b"Wrong address"),
                ("host", None, HOST.encode()),
                ("address", None, b"/api/status"),
            ]
        ).rsplit(f"--{BOUNDARY}--".encode(), 1)[0]
        head += FILE_HEAD

        async def body() -> AsyncIterator[bytes]:
            nonlocal pieces
            yield head
            for _ in range(500):
                pieces += 1
                yield b"%PDF-" + b"x" * 1024

        response = await signed.post("/new", content=body(), headers=RAW)
        assert response.status_code == 400 and pieces <= 1
        assert "Revisa los campos marcados. El archivo no se ha subido." in response.text
        assert 'id="address-error"' in response.text
        assert list(paths.incoming_dir.iterdir()) == []

    async def test_nothing_is_saved_without_an_address(self, signed, deps, paths):
        before = ids(paths)
        response = await upload(signed, deps, address="")
        assert response.status_code == 400 and 'id="address-error"' in response.text
        assert new_ids(paths, before) == [] and list(paths.incoming_dir.iterdir()) == []

    async def test_a_form_of_an_old_page_is_read_by_its_address(self, signed, deps, paths):
        """A page that was open before the update still sends the choice "secret". Since 2.3
        there is no such address: the field decides, and empty it saves nothing."""
        before = ids(paths)
        refused = await upload(signed, deps, address_mode="secret", address="")
        assert refused.status_code == 400 and 'id="address-error"' in refused.text
        assert "address_mode" not in refused.text and ids(paths) == before
        taken = await upload(signed, deps, address_mode="secret", address="/typed-all-the-same")
        assert taken.status_code == 303
        assert document_of(paths, new_ids(paths, before)[0]).path == "/typed-all-the-same"

    @pytest.mark.parametrize(
        "address", ["/api/x", "/healthz", "/_pdftunnel/x", "/a//b", "/a/../b", "/a?b", "/a#b", ""]
    )
    async def test_a_typed_address_that_is_reserved_or_malformed(
        self, signed, deps, paths, address
    ):
        before = ids(paths)
        response = await upload(signed, deps, address=address)
        assert response.status_code == 400 and 'id="address-error"' in response.text
        assert ids(paths) == before

    @pytest.mark.parametrize(
        "address",
        [
            "/Price-List",  # a capital letter: /price-list would be another address
            "/price list",
            "/price\u00a0list",  # a no-break space
            "/price\u200blist",  # a zero-width space: nobody sees it
            "/price\u202elist",  # a right-to-left mark
            "/price\u2028list",  # a line separator
            "/cat\u00e1logo",
            "/cata\u0301logo",  # the same accent, written as two characters
            "/a\u2215b",  # a division slash, which looks like a slash
            "/a\uff0fb",  # a full-width slash
            "/\uff50\uff52\uff49\uff43\uff45",  # full-width letters
            "/\u0661\u0662\u0663",  # digits of another alphabet
            "/a\\b",
            "/a%20b",
            "/%2e%2e/x",
            "/a\x00b",
            "/a\tb",
            "/.env",
            "/a/.hidden",
            "/a/./b",
            "//",
            '/a"b',
            "/a<b>",
            "https://docs.example.com/price-list",
            "docs.example.com:8080/x",
            "/" + "a" * 200,
        ],
    )
    async def test_a_typed_address_the_panel_does_not_take(self, signed, deps, paths, address):
        """The file's own rule would take most of these. The form does not: what is typed is
        the link as it will be said, printed and typed again."""
        before = ids(paths)
        response = await upload(signed, deps, address=address)
        assert response.status_code == 400 and 'id="address-error"' in response.text
        assert ids(paths) == before and list(paths.incoming_dir.iterdir()) == []

    @pytest.mark.parametrize(
        ("typed", "saved"),
        [
            ("/price-list", "/price-list"),
            ("price-list", "/price-list"),
            ("  /price-list  ", "/price-list"),
            ("/docs-2027/price_list.v2.pdf", "/docs-2027/price_list.v2.pdf"),
            ("/k7f3q9x2m4n8p1r5t6w0ab", "/k7f3q9x2m4n8p1r5t6w0ab"),  # what a secret one was
            ("/price-list/", "/price-list"),
            ("/" + "a" * 199, "/" + "a" * 199),
        ],
    )
    async def test_a_typed_address_the_panel_takes(self, signed, deps, paths, typed, saved):
        before = ids(paths)
        response = await upload(signed, deps, address=typed)
        assert response.status_code == 303
        assert document_of(paths, new_ids(paths, before)[0]).path == saved

    async def test_the_bare_name_of_a_host(self, signed, deps, paths):
        """A document at `/` is a good address: one host name of the fixture has it free."""
        deps.source.reconfigure(
            Config(hosts=[HOST, OTHER, "third.example.net"], panel={"host": PANEL})
        )
        before = ids(paths)
        response = await upload(signed, deps, host="third.example.net", address="/")
        assert response.status_code == 303
        assert document_of(paths, new_ids(paths, before)[0]).path == "/"

    @pytest.mark.parametrize(
        ("address", "holder"),
        [
            ("/download", "catalogue.pdf"),  # switched on
            ("/off", "o.pdf"),  # switched off: since 2.3 it holds its address too
            ("/private", "p.pdf"),  # broken here (it needs a login), and its file can be read
        ],
    )
    async def test_a_typed_address_that_another_document_has(
        self, signed, deps, paths, address, holder
    ):
        """One address, one document, whatever the state of either."""
        deps.source.reconfigure(Config(hosts=[HOST, OTHER], panel={"host": PANEL}))
        before = ids(paths)
        response = await upload(signed, deps, address=address)
        assert response.status_code == 400 and 'id="address-error"' in response.text
        assert holder in response.text  # says which one
        assert ids(paths) == before and list(paths.incoming_dir.iterdir()) == []
        # Switched off itself, the new one may not share it either
        off = {"csrf": csrf_of(deps, signed), "title": "T", "host": HOST, "address": address}
        shared = await signed.post("/new", data=off, files={"file": ("a.pdf", PDF)})
        assert shared.status_code == 400 and ids(paths) == before

    async def test_the_same_address_under_another_host_name_is_another_address(
        self, signed, deps, paths
    ):
        response = await upload(signed, deps, host=OTHER, address="/download")
        assert response.status_code == 303

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("title", ""),
            ("title", "x" * 121),
            ("host", "evil.example"),
            ("host", ""),
            ("video", "http://video.example/x"),
            ("video", "javascript:alert(1)"),
            ("description", "x" * 201),
            ("disposition", "sideways"),
        ],
    )
    async def test_a_setting_that_breaks_a_rule(self, signed, deps, paths, field, value):
        before = ids(paths)
        response = await upload(signed, deps, **{field: value})
        assert response.status_code == 400
        assert ids(paths) == before and list(paths.incoming_dir.iterdir()) == []

    @pytest.mark.parametrize("typed", ["Chosen.pdf", 'a"b.pdf', "a/b.pdf", "../../x", "a\x00b.pdf"])
    async def test_a_name_for_the_reader_that_a_form_sends_is_not_read(
        self, signed, deps, paths, typed
    ):
        """No form of the panel has that field any more: 2.4 was the last with it. One
        written by hand gains nothing: the name is the uploaded file's own, whatever comes
        with it."""
        before = ids(paths)
        response = await upload(signed, deps, filename=typed)
        assert response.status_code == 303
        document = document_of(paths, new_ids(paths, before)[0])
        assert document.file == "Price list.pdf" and document.filename == "Price list.pdf"

    async def test_a_forged_upload(self, signed, deps, paths):
        before = ids(paths)
        data = {"csrf": "wrong", "title": "T", "host": HOST}
        wrong = await signed.post("/new", data=data, files={"file": ("a.pdf", PDF)})
        assert wrong.status_code == 403
        body = raw_body(
            [
                ("title", None, b"T"),
                ("host", None, HOST.encode()),
                ("address", None, b"/by-hand"),
                ("file", "a.pdf", PDF),
            ]
        )
        assert (await signed.post("/new", content=body, headers=RAW)).status_code == 403
        fine = await upload(signed, deps)
        assert fine.status_code == 303  # the same request with the token is fine
        elsewhere = await signed.post(
            "/new",
            data={"csrf": csrf_of(deps, signed), "title": "T", "host": HOST},
            files={"file": ("a.pdf", PDF)},
            headers={"Origin": "https://evil.example"},
        )
        assert elsewhere.status_code == 403
        assert len(new_ids(paths, before)) == 1

    async def test_without_a_session_not_a_byte_is_read(self, client, paths):
        read = 0

        async def body() -> AsyncIterator[bytes]:
            nonlocal read
            read += 1
            yield b"x"

        response = await client.post("/new", content=body(), headers=RAW)
        assert response.status_code == 303 and read == 0

    async def test_a_body_that_is_not_a_form(self, signed):
        response = await signed.post("/new", content=b"{}", headers={"Content-Type": "a/b"})
        assert response.status_code == 400


class TestTheNewForm:
    async def test_the_text_fields_come_before_the_file(self, signed):
        html = (await signed.get("/new")).text
        names = re.findall(r'<(?:input|select)[^>]* name="([^"]+)"', html)
        form = names[names.index("csrf", 1) :] if names.count("csrf") > 1 else names
        assert form[-1] == "file" and form[0] == "csrf"
        assert 'enctype="multipart/form-data"' in html

    async def test_the_tick_starts_as_the_list_page_says(self, signed, deps, paths):
        html = (await signed.get("/new")).text
        assert 'name="listed" value="1">' in html  # no list page: not ticked
        paths.site_dir.mkdir()
        paths.pages_file.write_text(
            f"{HOST}:\n  title: Guides\n{OTHER}:\n  title: O\n  listed_by_default: false\n"
        )
        deps.source.reconfigure()
        html = (await signed.get("/new")).text
        assert 'name="listed" value="1" checked>' in html  # the first host name's page says yes
        assert f'value="{HOST}" data-listed="1" selected' in html
        assert f'value="{OTHER}" data-listed="0"' in html

    async def test_the_limit_is_said(self, signed):
        assert "Hasta 100 MB." in (await signed.get("/new")).text


class TestSettings:
    async def save(self, signed, deps, doc_id: str, **changes: str) -> httpx.Response:
        form: dict[str, Any] = {
            "csrf": csrf_of(deps, signed),
            "title": "Download",
            "host": HOST,
            "address": "/download",
            "disposition": "attachment",
            "description": "",
            "video": "",
        }
        form.update(changes)
        response: httpx.Response = await signed.post(f"/d/{doc_id}", data=form)
        return response

    @pytest.mark.parametrize("typed", ["Chosen.pdf", 'a"b.pdf', "a/b.pdf", "../../x"])
    async def test_a_name_for_the_reader_that_the_form_sends_is_not_read(
        self, signed, deps, paths, typed
    ):
        before = document_of(paths, "download-a1b2")
        saved = await self.save(signed, deps, "download-a1b2", filename=typed)
        assert saved.status_code == 303
        after = document_of(paths, "download-a1b2")
        assert (after.file, after.filename) == (before.file, before.filename)

    async def test_description_and_video_saved_changed_and_removed(self, signed, deps, paths):
        saved = await self.save(
            signed, deps, "download-a1b2", description="Until June.", video="https://v.example/1"
        )
        assert saved.status_code == 303 and saved.headers["location"] == "/d/download-a1b2?m=saved"
        document = document_of(paths, "download-a1b2")
        assert (document.description, document.video) == ("Until June.", "https://v.example/1")
        assert document.updated is not None and document.created is None  # made by hand
        await self.save(
            signed, deps, "download-a1b2", description="Until July.", video="https://v.example/2"
        )
        assert document_of(paths, "download-a1b2").video == "https://v.example/2"
        await self.save(signed, deps, "download-a1b2")  # empty fields remove the values
        document = document_of(paths, "download-a1b2")
        assert document.description is None and document.video is None
        text = (paths.routes_dir / "download-a1b2" / "route.yaml").read_text()
        assert "description" not in text and "video" not in text

    async def test_a_bad_video_address_is_refused(self, signed, deps, paths):
        before = (paths.routes_dir / "download-a1b2" / "route.yaml").read_text()
        response = await self.save(signed, deps, "download-a1b2", video="http://v.example/1")
        assert response.status_code == 400 and 'id="video-error"' in response.text
        assert 'value="http://v.example/1"' in response.text  # shown again, to be corrected
        assert (paths.routes_dir / "download-a1b2" / "route.yaml").read_text() == before

    async def test_the_address_and_the_host_can_change_and_the_id_stays(self, signed, deps, paths):
        await self.save(signed, deps, "download-a1b2", address="/moved", host=OTHER, listed="1")
        document = document_of(paths, "download-a1b2")
        assert (document.host, document.path, document.listed) == (OTHER, "/moved", True)
        table = served(paths)
        assert table.match(HOST, "/download") is None
        assert isinstance(table.match(OTHER, "/moved"), FileMatch)

    async def test_an_address_another_document_has(self, signed, deps, paths):
        response = await self.save(signed, deps, "download-a1b2", address="/secret-k7f3q9x2")
        assert response.status_code == 400 and "s.pdf" in response.text  # says which document
        assert document_of(paths, "download-a1b2").path == "/download"
        # Since 2.3 the state of neither one matters: a switched-off document cannot take the
        # address either, nor can any document take the address of a switched-off one
        off = await self.save(signed, deps, "off-0ff1", address="/download")
        assert off.status_code == 400 and document_of(paths, "off-0ff1").path == "/off"
        taken = await self.save(signed, deps, "download-a1b2", address="/off")
        assert taken.status_code == 400 and "o.pdf" in taken.text

    async def test_documents_that_share_an_address_keep_their_other_settings(
        self, signed, deps, paths
    ):
        """Two made before 2.3, or by hand: one switched off on the address of another. Its
        title can still be saved; the rule speaks only when an address moves."""
        write_document(
            paths,
            "twin-tw1n",
            {"host": HOST, "path": "/download", "file": "a.pdf", "enabled": False},
            {"a.pdf": PDF},
        )
        deps.source.reconfigure()
        saved = await self.save(signed, deps, "twin-tw1n", address="/download", title="Twin")
        assert saved.status_code == 303 and document_of(paths, "twin-tw1n").title == "Twin"
        assert served(paths).match(HOST, "/download") is not None  # the other one still answers

    async def test_an_address_older_than_the_rule_stays_until_it_is_changed(
        self, signed, deps, paths
    ):
        write_document(
            paths,
            "old-0ld1",
            {"host": HOST, "path": "/Lista de precios", "file": "a.pdf"},
            {"a.pdf": PDF},
        )
        deps.source.reconfigure()
        kept = await self.save(signed, deps, "old-0ld1", address="/Lista de precios", title="Old")
        assert kept.status_code == 303 and document_of(paths, "old-0ld1").title == "Old"
        assert served(paths).match(HOST, "/Lista de precios") is not None
        other = await self.save(signed, deps, "old-0ld1", address="/Otra lista")
        assert other.status_code == 400 and 'id="address-error"' in other.text
        moved = await self.save(signed, deps, "old-0ld1", address="/lista-de-precios")
        assert moved.status_code == 303

    async def test_the_same_address_under_another_host_name(self, signed, deps, paths):
        moved = await self.save(signed, deps, "download-a1b2", host=OTHER, address="/download")
        assert moved.status_code == 303
        # The move of the host name alone is a move of the address: / is taken there
        back = await self.save(signed, deps, "catalogue-k3f9", host=OTHER, address="/")
        assert back.status_code == 400 and "x.pdf" in back.text

    async def test_what_the_form_does_not_hold_stays(self, signed, deps, paths):
        deps.source.reconfigure(
            Config(
                hosts=[HOST, OTHER],
                panel={"host": PANEL},
                access={"team_domain": "t", "audience": "a"},
            )
        )
        await self.save(signed, deps, "private-pr1v", address="/private", title="Private")
        document = document_of(paths, "private-pr1v")
        assert document.access and document.enabled and document.file == "p.pdf"

    async def test_the_action_log_names_what_changed_never_values(self, signed, deps, paths):
        await self.save(
            signed,
            deps,
            "download-a1b2",
            title="New title",
            video="https://v.example/s3cr3t",
            listed="1",
        )
        line = json.loads(paths.actions_file.read_text().splitlines()[-1])
        assert line["action"] == "update" and line["id"] == "download-a1b2"
        assert line["detail"] == "title, video" and "s3cr3t" not in paths.actions_file.read_text()

    async def test_the_address_of_a_secret_one_is_gone(self, signed, deps, paths):
        """Until 2.3 this address gave a document 22 random characters as its address."""
        token = {"csrf": csrf_of(deps, signed)}
        response = await signed.post("/d/download-a1b2/secret", data=token)
        assert response.status_code == 404
        assert document_of(paths, "download-a1b2").path == "/download"

    @pytest.mark.parametrize("doc_id", ["docs-d0c5", "nothing-here-0000", "%2e%2e", ".trash"])
    async def test_what_the_panel_does_not_edit(self, signed, deps, paths, doc_id):
        """A folder document is made by hand; what is not a document is not found."""
        token = {"csrf": csrf_of(deps, signed)}
        saved = await signed.post(f"/d/{doc_id}", data={**token, "title": "T"})
        assert saved.status_code == 404
        response = await signed.post(
            f"/d/{doc_id}/file", data=token, files={"file": ("a.pdf", PDF)}
        )
        assert response.status_code == 404
        assert list(paths.incoming_dir.iterdir()) == []

    async def test_a_folder_document_shows_no_form(self, signed):
        html = (await signed.get("/d/docs-d0c5")).text
        assert 'action="/d/docs-d0c5"' not in html and 'action="/d/docs-d0c5/file"' not in html
        assert 'action="/d/docs-d0c5/disable"' in html and 'action="/d/docs-d0c5/delete"' in html


class TestReplace:
    async def test_the_file_is_replaced_and_the_old_one_is_in_the_trash(self, signed, deps, paths):
        response = await upload(
            signed, deps, b"%PDF-second version", "Price list 2028.pdf", "/d/download-a1b2/file"
        )
        assert response.status_code == 303
        assert response.headers["location"] == "/d/download-a1b2?m=replaced"
        folder = paths.routes_dir / "download-a1b2"
        # The stored name stays, so the swap is one step; the reader's name follows the upload
        assert sorted(p.name for p in folder.iterdir()) == ["catalogue.pdf", "route.yaml"]
        assert (folder / "catalogue.pdf").read_bytes() == b"%PDF-second version"
        document = document_of(paths, "download-a1b2")
        assert document.file == "catalogue.pdf" and document.filename == "Price list 2028.pdf"
        (entry,) = deps.writer.entries()
        assert entry.kind == "file" and entry.label == "catalogue.pdf"
        assert (paths.trash_dir / entry.name / "catalogue.pdf").read_bytes() == PDF
        assert actions(paths) == [("replace", "download-a1b2")]
        page = await signed.get(response.headers["location"] + "&lang=en")
        assert "Cloudflare may still show the old file for up to 5 minutes." in page.text

    @pytest.mark.parametrize("typed", ["Chosen.pdf", 'a"b.pdf', "a/b.pdf", "../../x"])
    async def test_a_name_for_the_reader_that_the_form_sends_is_not_read(
        self, signed, deps, paths, typed
    ):
        response = await upload(signed, deps, PDF, "x.pdf", "/d/download-a1b2/file", filename=typed)
        assert response.status_code == 303
        assert document_of(paths, "download-a1b2").filename == "x.pdf"

    async def test_not_a_pdf_leaves_everything_as_it_was(self, signed, deps, paths):
        response = await upload(signed, deps, b"<html>", "x.pdf", "/d/download-a1b2/file")
        assert response.status_code == 400 and "Esto no es un PDF." in response.text
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").read_bytes() == PDF
        assert deps.writer.entries() == [] and list(paths.incoming_dir.iterdir()) == []

    async def test_with_trash_days_zero_nothing_is_kept(self, signed, deps, paths):
        deps.source.reconfigure(Config(hosts=[HOST], panel={"host": PANEL, "trash_days": 0}))
        await upload(signed, deps, b"%PDF-new", "x.pdf", "/d/download-a1b2/file")
        assert deps.writer.entries() == []
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").read_bytes() == b"%PDF-new"


class TestAFileThatIsNotStoredAsAPdf:
    """A document made by hand may name any file. A replacement keeps the stored name, and the
    name decides the content type: a PDF put under `notes.txt` was sent as text. So the panel
    replaces only a file stored under a PDF's name."""

    @staticmethod
    def by_hand(paths, deps, stored: str) -> Path:
        folder = write_document(
            paths,
            "by-hand-h4nd",
            {"host": HOST, "path": "/by-hand", "file": stored, "title": "By hand"},
            {stored: b"made by hand\n"},
        )
        deps.source.reconfigure()
        return folder

    @pytest.mark.parametrize(
        "stored", ["notes.txt", "page.html", "scan.pdf.txt", "scan.pdf.gz", "pdf", "scan-pdf"]
    )
    async def test_it_is_replaced_by_hand(self, signed, deps, paths, stored):
        folder = self.by_hand(paths, deps, stored)
        html = (await signed.get("/d/by-hand-h4nd?lang=en")).text
        assert 'action="/d/by-hand-h4nd/file"' not in html and 'type="file"' not in html
        assert "This file is not a PDF. It was put there by hand" in html
        # Everything else about it stays in the panel
        for action in ("", "/disable", "/delete"):
            assert f'action="/d/by-hand-h4nd{action}"' in html
        response = await upload(signed, deps, b"%PDF-new", "new.pdf", "/d/by-hand-h4nd/file")
        assert response.status_code == 404 and response.text == "Not found\n"
        assert (folder / stored).read_bytes() == b"made by hand\n"
        assert document_of(paths, "by-hand-h4nd").filename is None
        assert deps.writer.entries() == [] and list(paths.incoming_dir.iterdir()) == []
        assert actions(paths) == []
        form = {"csrf": csrf_of(deps, signed), "title": "Still mine", "host": HOST}
        saved = await signed.post("/d/by-hand-h4nd", data={**form, "address": "/by-hand"})
        assert saved.status_code == 303 and document_of(paths, "by-hand-h4nd").file == stored

    @pytest.mark.parametrize("stored", ["scan.pdf", "Scan.PDF", "scan.Pdf", "a.b.pdf"])
    async def test_a_pdfs_name_in_any_case_is_replaced_here(self, signed, deps, paths, stored):
        folder = self.by_hand(paths, deps, stored)
        html = (await signed.get("/d/by-hand-h4nd?lang=en")).text
        assert 'action="/d/by-hand-h4nd/file"' in html and "This file is not a PDF." not in html
        response = await upload(signed, deps, b"%PDF-new", "new.pdf", "/d/by-hand-h4nd/file")
        assert response.status_code == 303
        assert (folder / stored).read_bytes() == b"%PDF-new"
        # What the rule is for: the new file goes out as a PDF
        match = served(paths).match(HOST, "/by-hand")
        assert isinstance(match, FileMatch) and media_type_for(match.path) == "application/pdf"

    async def test_in_spanish(self, signed, deps, paths):
        self.by_hand(paths, deps, "notes.txt")
        html = (await signed.get("/d/by-hand-h4nd")).text
        assert "Este archivo no es un PDF. Se puso a mano, y se sustituye a mano." in html

    async def test_refused_before_a_byte_of_the_body_is_read(self, signed, deps, paths):
        self.by_hand(paths, deps, "notes.txt")
        read: list[bytes] = []

        async def body() -> AsyncIterator[bytes]:
            read.append(b"asked")
            yield b"never"

        response = await signed.post("/d/by-hand-h4nd/file", content=body(), headers=RAW)
        assert response.status_code == 404 and read == []

    async def test_a_name_that_changes_while_the_new_file_arrives(
        self, signed, deps, paths, monkeypatch
    ):
        """Looked at again inside the last step, like everything a write depends on."""
        from pdftunnel.panel import changes

        folder = self.by_hand(paths, deps, "scan.pdf")
        real = changes._receive

        async def and_then_it_names_another_file(*args: Any) -> Any:
            reader = await real(*args)
            (folder / "notes.txt").write_bytes(b"made by hand\n")
            (folder / "route.yaml").write_text(f"host: {HOST}\npath: /by-hand\nfile: notes.txt\n")
            return reader

        monkeypatch.setattr(changes, "_receive", and_then_it_names_another_file)
        response = await upload(signed, deps, b"%PDF-new", "new.pdf", "/d/by-hand-h4nd/file")
        assert response.status_code == 404
        assert (folder / "notes.txt").read_bytes() == b"made by hand\n"
        assert (folder / "scan.pdf").read_bytes() == b"made by hand\n"
        assert deps.writer.entries() == [] and list(paths.incoming_dir.iterdir()) == []


class TestSwitches:
    async def test_switch_off_and_on(self, signed, deps, paths):
        token = {"csrf": csrf_of(deps, signed)}
        off = await signed.post("/d/download-a1b2/disable", data=token)
        assert off.status_code == 303 and not document_of(paths, "download-a1b2").enabled
        assert served(paths).match(HOST, "/download") is None  # "not found", nothing deleted
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").exists()
        on = await signed.post("/d/download-a1b2/enable", data=token)
        assert on.status_code == 303 and document_of(paths, "download-a1b2").enabled
        assert actions(paths) == [("disable", "download-a1b2"), ("enable", "download-a1b2")]

    async def test_switching_on_is_refused_while_the_address_is_taken(self, signed, deps, paths):
        (paths.routes_dir / "off-0ff1" / "route.yaml").write_text(
            f"host: {HOST}\npath: /download\nfile: o.pdf\nenabled: false\n"
        )
        deps.source.reconfigure()
        response = await signed.post("/d/off-0ff1/enable", data={"csrf": csrf_of(deps, signed)})
        assert response.status_code == 409 and "catalogue.pdf" in response.text  # says which one
        assert not document_of(paths, "off-0ff1").enabled
        match = served(paths).match(HOST, "/download")
        assert isinstance(match, FileMatch) and match.entry.id == "download-a1b2"

    async def test_a_folder_document_can_be_switched(self, signed, deps, paths):
        await signed.post("/d/docs-d0c5/disable", data={"csrf": csrf_of(deps, signed)})
        document = document_of(paths, "docs-d0c5")
        assert not document.enabled and document.dir == "files" and document.listing

    async def test_a_broken_document_can_only_go_to_the_trash(self, signed, deps, paths):
        (paths.routes_dir / "broken-b4d1").mkdir()
        (paths.routes_dir / "broken-b4d1" / "route.yaml").write_text("host: [")
        deps.source.reconfigure()
        token = {"csrf": csrf_of(deps, signed)}
        html = (await signed.get("/d/broken-b4d1")).text
        assert 'action="/d/broken-b4d1/delete"' in html and "/enable" not in html
        assert (await signed.post("/d/broken-b4d1/enable", data=token)).status_code == 404
        assert (await signed.post("/d/broken-b4d1/delete", data=token)).status_code == 303
        assert not (paths.routes_dir / "broken-b4d1").exists()


class TestPins:
    """Pinned cards: at most three per list page, set and taken away with two buttons."""

    @pytest.fixture
    def page(self, deps, paths):
        """A list page for docs.example.com. On it: Catálogo, Download and the folder."""
        paths.site_dir.mkdir()
        paths.pages_file.write_text(f"{HOST}:\n  title: Guides\n")
        deps.source.reconfigure()

    def fourth(self, deps, paths, **more: Any) -> str:
        folder = paths.routes_dir / "fourth-4444"
        folder.mkdir()
        (folder / "a.pdf").write_bytes(PDF)
        data = {"host": HOST, "path": "/fourth", "file": "a.pdf", "title": "Fourth", "listed": True}
        (folder / "route.yaml").write_text(yaml.safe_dump({**data, **more}))
        deps.source.reconfigure()
        return "fourth-4444"

    async def pin(self, signed, deps, doc_id: str, what: str = "pin") -> httpx.Response:
        response: httpx.Response = await signed.post(
            f"/d/{doc_id}/{what}", data={"csrf": csrf_of(deps, signed)}
        )
        return response

    def text_of(self, paths, doc_id: str) -> str:
        return str((paths.routes_dir / doc_id / "route.yaml").read_text())

    async def test_pin_and_unpin(self, signed, deps, paths, page):
        before = datetime.now(UTC) - timedelta(seconds=2)
        html = (await signed.get("/d/download-a1b2")).text
        assert 'action="/d/download-a1b2/pin"' in html and "/unpin" not in html
        assert ">Fijar</button>" in html

        pinned = await self.pin(signed, deps, "download-a1b2")
        assert pinned.status_code == 303
        assert pinned.headers["location"] == "/d/download-a1b2?m=pinned"
        document = document_of(paths, "download-a1b2")
        assert document.pinned is not None and document.pinned >= before
        assert document.updated == document.pinned and document.listed and document.enabled
        # Written like `created`: a UTC time with seconds, in quotes
        assert re.search(
            r"pinned: '\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ'\n", self.text_of(paths, "download-a1b2")
        )

        html = (await signed.get(pinned.headers["location"])).text
        assert "Fijado: ahora es el primero de la página de lista." in html
        assert 'action="/d/download-a1b2/unpin"' in html and ">Desfijar</button>" in html
        assert 'action="/d/download-a1b2/pin"' not in html
        assert '<span class="state">Fijado</span>' in html  # next to its state, not a button
        listed = (await signed.get("/")).text
        assert listed.count('<span class="mark">Fijado</span>') == 1  # the small mark in the list

        unpinned = await self.pin(signed, deps, "download-a1b2", "unpin")
        assert unpinned.headers["location"] == "/d/download-a1b2?m=unpinned"
        assert document_of(paths, "download-a1b2").pinned is None
        assert "pinned" not in self.text_of(paths, "download-a1b2")  # the key is removed
        assert "Fijado" not in (await signed.get("/")).text
        assert actions(paths) == [("pin", "download-a1b2"), ("unpin", "download-a1b2")]

    @pytest.mark.parametrize(
        ("seconds_apart", "named"),
        [
            # The one pinned last first
            (1, "Documents, catalogue.pdf, Catálogo 2026.pdf"),
            # Pinned within one second: by title, as the page shows them
            (0, "catalogue.pdf, Catálogo 2026.pdf, Documents"),
        ],
    )
    async def test_the_fourth_pin_is_refused_with_the_three_titles(
        self, signed, deps, paths, page, monkeypatch, seconds_apart, named
    ):
        """The panel's own clock is set here: with the real one the three pins fell within one
        second on a fast machine and across two on a slow one, and the order changed."""
        from pdftunnel.panel import changes

        start = datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC)
        ticks = iter(range(100))
        monkeypatch.setattr(
            changes, "_now", lambda: start + timedelta(seconds=seconds_apart * next(ticks))
        )
        fourth = self.fourth(deps, paths)
        for doc_id in ("catalogue-k3f9", "download-a1b2", "docs-d0c5"):
            assert (await self.pin(signed, deps, doc_id)).status_code == 303
        refused = await self.pin(signed, deps, fourth)
        assert refused.status_code == 409
        assert "Se pueden fijar 3 documentos como máximo." in refused.text
        # The three, by the names the panel shows, in the order of the page
        assert f"Fijados ahora: {named}." in refused.text
        assert document_of(paths, fourth).pinned is None
        # Nothing is unpinned by itself
        for doc_id in ("catalogue-k3f9", "download-a1b2", "docs-d0c5"):
            assert document_of(paths, doc_id).pinned is not None
        assert [action for action, _ in actions(paths)] == ["pin", "pin", "pin"]
        # One goes, and the fourth can be pinned
        await self.pin(signed, deps, "docs-d0c5", "unpin")
        assert (await self.pin(signed, deps, fourth)).status_code == 303
        assert document_of(paths, fourth).pinned is not None

    async def test_the_button_is_only_where_the_document_is_on_a_list_page(
        self, signed, deps, paths
    ):
        # No list page yet: no button anywhere, and a pin sent anyway is refused
        assert "/pin" not in (await signed.get("/d/download-a1b2")).text
        refused = await self.pin(signed, deps, "download-a1b2")
        assert refused.status_code == 409 and "Solo se puede fijar un documento" in refused.text
        assert document_of(paths, "download-a1b2").pinned is None and actions(paths) == []

        paths.site_dir.mkdir()
        paths.pages_file.write_text(f"{HOST}:\n  title: Guides\n")
        deps.source.reconfigure()
        shown = {
            "download-a1b2": True,  # listed, switched on, its host name has a page
            "docs-d0c5": True,  # a folder document too
            "secret-x9y8": False,  # not listed
            "off-0ff1": False,  # switched off
            "other-0th3": False,  # its host name has no list page
        }
        for doc_id, there in shown.items():
            html = (await signed.get(f"/d/{doc_id}")).text
            assert (f'action="/d/{doc_id}/pin"' in html) is there, doc_id
        for doc_id in ("secret-x9y8", "off-0ff1", "other-0th3"):
            assert (await self.pin(signed, deps, doc_id)).status_code == 409
            assert document_of(paths, doc_id).pinned is None

    async def test_a_broken_document_and_a_hostile_id_have_no_pin(self, signed, deps, paths, page):
        (paths.routes_dir / "broken-b4d1").mkdir()
        (paths.routes_dir / "broken-b4d1" / "route.yaml").write_text("host: [")
        deps.source.reconfigure()
        assert "/pin" not in (await signed.get("/d/broken-b4d1")).text
        for doc_id in ("broken-b4d1", "nothing-0000", "..%2F..%2Fx"):
            for what in ("pin", "unpin"):
                assert (await self.pin(signed, deps, doc_id, what)).status_code == 404
        # Without the hidden field it is a forged request, as for every other button
        assert (await signed.post("/d/download-a1b2/pin")).status_code == 403
        assert document_of(paths, "download-a1b2").pinned is None

    async def test_a_pin_off_the_page_stays_in_the_file_and_does_not_count(
        self, signed, deps, paths, page
    ):
        fourth = self.fourth(deps, paths)
        for doc_id in ("catalogue-k3f9", "download-a1b2", "docs-d0c5"):
            await self.pin(signed, deps, doc_id)
        await signed.post("/d/download-a1b2/disable", data={"csrf": csrf_of(deps, signed)})
        # Switched off: the pin stays in the file, shows nowhere in the list, and is not one
        # of the three any more
        assert document_of(paths, "download-a1b2").pinned is not None
        assert (await signed.get("/")).text.count('<span class="mark">Fijado</span>') == 2
        assert (await self.pin(signed, deps, fourth)).status_code == 303
        # It can still be taken away from there
        html = (await signed.get("/d/download-a1b2")).text
        assert 'action="/d/download-a1b2/unpin"' in html
        assert 'action="/d/download-a1b2/pin"' not in html
        # Switched on again, its pin shows again: a fourth one, which the page shows too
        await signed.post("/d/download-a1b2/enable", data={"csrf": csrf_of(deps, signed)})
        assert (await signed.get("/")).text.count('<span class="mark">Fijado</span>') == 4
        await self.pin(signed, deps, "download-a1b2", "unpin")
        assert document_of(paths, "download-a1b2").pinned is None

    async def test_another_host_names_pins_do_not_count(self, signed, deps, paths):
        paths.site_dir.mkdir()
        paths.pages_file.write_text(f"{HOST}:\n  title: Guides\n{OTHER}:\n  title: Other\n")
        (paths.routes_dir / "other-0th3" / "route.yaml").write_text(
            f"host: {OTHER}\npath: /\nfile: x.pdf\nlisted: true\npinned: '2026-12-01T10:00:00Z'\n"
        )
        deps.source.reconfigure()
        for doc_id in ("catalogue-k3f9", "download-a1b2", "docs-d0c5"):
            assert (await self.pin(signed, deps, doc_id)).status_code == 303

    async def test_a_second_pin_and_an_unpin_of_nothing_change_nothing(
        self, signed, deps, paths, page
    ):
        await self.pin(signed, deps, "download-a1b2")
        text = self.text_of(paths, "download-a1b2")
        again = await self.pin(signed, deps, "download-a1b2")
        assert again.status_code == 303 and self.text_of(paths, "download-a1b2") == text
        nothing = await self.pin(signed, deps, "catalogue-k3f9", "unpin")
        assert nothing.status_code == 303
        assert "updated" not in self.text_of(paths, "catalogue-k3f9")  # the file was not written
        assert actions(paths) == [("pin", "download-a1b2")]

    async def test_saving_the_settings_keeps_the_pin(self, signed, deps, paths, page):
        await self.pin(signed, deps, "download-a1b2")
        pinned = document_of(paths, "download-a1b2").pinned
        form = {
            "csrf": csrf_of(deps, signed),
            "title": "Download",
            "host": HOST,
            "address": "/download",
            "disposition": "attachment",
            "description": "New words.",
            "video": "",
            "listed": "1",
        }
        assert (await signed.post("/d/download-a1b2", data=form)).status_code == 303
        document = document_of(paths, "download-a1b2")
        assert document.description == "New words." and document.pinned == pinned

    async def test_the_words_in_english(self, signed, deps, paths, page):
        """The panel opens in Spanish; the tests above read its Spanish words."""
        html = (await signed.get("/d/download-a1b2?lang=en")).text
        assert ">Pin to the top</button>" in html
        await self.pin(signed, deps, "download-a1b2")
        html = (await signed.get("/d/download-a1b2?m=pinned&lang=en")).text
        assert ">Unpin</button>" in html and '<span class="state">Pinned</span>' in html
        assert "Pinned: it is now the first one on the list page." in html
        await self.pin(signed, deps, "catalogue-k3f9")
        await self.pin(signed, deps, "docs-d0c5")
        self.fourth(deps, paths)
        await signed.get("/?lang=en")  # the choice is kept in a cookie
        refused = await self.pin(signed, deps, "fourth-4444")
        assert refused.status_code == 409
        if "At most 3" in refused.text:  # the cookie travelled with this client
            assert "Pinned now:" in refused.text and "Unpin one first." in refused.text


class TestTrash:
    async def delete(self, signed, deps, doc_id: str) -> httpx.Response:
        token = {"csrf": csrf_of(deps, signed)}
        response: httpx.Response = await signed.post(f"/d/{doc_id}/delete", data=token)
        return response

    async def test_delete_and_restore(self, signed, deps, paths):
        response = await self.delete(signed, deps, "download-a1b2")
        assert response.status_code == 303 and response.headers["location"] == "/trash?m=deleted"
        assert served(paths).match(HOST, "/download") is None
        (entry,) = deps.writer.entries()
        page = (await signed.get("/trash", params={"lang": "en"})).text
        assert "catalogue.pdf" in page and f'action="/trash/{entry.name}/restore"' in page
        assert "Removed for good on:" in page
        back = await signed.post(
            f"/trash/{entry.name}/restore", data={"csrf": csrf_of(deps, signed)}
        )
        assert back.status_code == 303 and back.headers["location"] == "/d/download-a1b2?m=restored"
        assert isinstance(served(paths).match(HOST, "/download"), FileMatch)
        assert deps.writer.entries() == []
        assert actions(paths) == [("delete", "download-a1b2"), ("restore", "download-a1b2")]

    async def test_restore_with_an_address_clash(self, signed, deps, paths):
        """It comes back switched off, and the live document keeps working."""
        await self.delete(signed, deps, "download-a1b2")
        (entry,) = deps.writer.entries()
        await upload(signed, deps, b"%PDF-the new owner", address="/download")
        back = await signed.post(
            f"/trash/{entry.name}/restore", data={"csrf": csrf_of(deps, signed)}
        )
        assert back.headers["location"] == "/d/download-a1b2?m=restored_off"
        assert not document_of(paths, "download-a1b2").enabled
        match = served(paths).match(HOST, "/download")
        assert isinstance(match, FileMatch) and match.path.read_bytes() == b"%PDF-the new owner"
        page = await signed.get(back.headers["location"] + "&lang=en")
        assert "another document has its address now" in page.text

    async def test_restore_a_replaced_file(self, signed, deps, paths, clock):
        await upload(signed, deps, b"%PDF-v2", "v2.pdf", "/d/download-a1b2/file")
        (old,) = deps.writer.entries()
        back = await signed.post(f"/trash/{old.name}/restore", data={"csrf": csrf_of(deps, signed)})
        assert back.status_code == 303
        folder = paths.routes_dir / "download-a1b2"
        assert (folder / "catalogue.pdf").read_bytes() == PDF
        document = document_of(paths, "download-a1b2")
        assert document.filename is None or document.filename == "catalogue.pdf"
        entries = deps.writer.entries()
        assert len(entries) == 1  # the file that left took its place
        assert (paths.trash_dir / entries[0].name / "catalogue.pdf").read_bytes() == b"%PDF-v2"

    async def test_a_file_whose_document_is_gone_can_only_be_removed(self, signed, deps, paths):
        await upload(signed, deps, b"%PDF-v2", "v2.pdf", "/d/download-a1b2/file")
        await self.delete(signed, deps, "download-a1b2")
        file_entry = next(e for e in deps.writer.entries() if e.kind == "file")
        page = (await signed.get("/trash", params={"lang": "en"})).text
        assert f'action="/trash/{file_entry.name}/restore"' not in page
        assert "bring the document back first" in page
        token = {"csrf": csrf_of(deps, signed)}
        refused = await signed.post(f"/trash/{file_entry.name}/restore", data=token)
        assert refused.status_code == 409
        # After its document it can come back
        document_entry = next(e for e in deps.writer.entries() if e.kind == "document")
        await signed.post(f"/trash/{document_entry.name}/restore", data=token)
        assert (
            await signed.post(f"/trash/{file_entry.name}/restore", data=token)
        ).status_code == 303
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").read_bytes() == PDF

    async def test_remove_now(self, signed, deps, paths):
        await self.delete(signed, deps, "download-a1b2")
        (entry,) = deps.writer.entries()
        gone = await signed.post(
            f"/trash/{entry.name}/delete", data={"csrf": csrf_of(deps, signed)}
        )
        assert gone.status_code == 303 and gone.headers["location"] == "/trash?m=purged"
        assert deps.writer.entries() == [] and actions(paths)[-1] == ("purge", "download-a1b2")

    async def test_with_trash_days_zero_it_is_gone_at_once(self, signed, deps, paths):
        deps.source.reconfigure(Config(hosts=[HOST], panel={"host": PANEL, "trash_days": 0}))
        response = await self.delete(signed, deps, "download-a1b2")
        assert response.headers["location"] == "/?m=deleted"
        assert deps.writer.entries() == [] and not (paths.routes_dir / "download-a1b2").exists()

    @pytest.mark.parametrize(
        "entry",
        [
            "..",
            "%2e%2e",
            "download-a1b2",
            "20261203T101200Z-..",
            "20261203T101200Z-download-a1b2%2F..",
            "20261203T101200Z-Download-A1B2",
            "20261203T101200Z-nothing-here-0000",
            "20261203T101200Z-download-a1b2%00",
            "x" * 300,
            ".incoming",
        ],
    )
    async def test_hostile_entry_values(self, signed, deps, paths, entry):
        token = {"csrf": csrf_of(deps, signed)}
        before = sorted(str(p) for p in paths.routes_dir.rglob("*"))
        for action in ("restore", "delete"):
            response = await signed.post(f"/trash/{entry}/{action}", data=token)
            assert response.status_code == 404
        assert sorted(str(p) for p in paths.routes_dir.rglob("*")) == before

    async def test_the_daily_clean_up(self, signed, deps, paths, monkeypatch):
        await self.delete(signed, deps, "download-a1b2")
        (entry,) = deps.writer.entries()
        leftover = paths.incoming_dir / "old.part"
        leftover.write_bytes(b"cut")
        long_ago = datetime.now(UTC).timestamp() - 7200
        os.utime(leftover, (long_ago, long_ago))
        await housekeeping(deps)
        assert deps.writer.entries() == [entry] and not leftover.exists()  # 30 days: kept
        later = datetime.now(UTC) + timedelta(days=31)
        monkeypatch.setattr(deps.writer, "_now", lambda: later)
        await housekeeping(deps)
        assert deps.writer.entries() == []
        line = json.loads(paths.actions_file.read_text().splitlines()[-1])
        assert (
            line["action"] == "purge" and line["id"] == "download-a1b2" and line["address"] == "-"
        )


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
async def test_nothing_is_written_outside_routes_and_panel(signed, deps, paths):
    """The whole round of changes with every other folder read-only."""
    paths.state_dir.mkdir()
    paths.counters_file.write_text("{}")
    paths.site_dir.mkdir()
    paths.config_file.write_text(f"hosts: [{HOST}]\n")
    locked = [paths.state_dir, paths.site_dir, paths.config_dir]
    for folder in locked:
        folder.chmod(0o555)
    try:
        before = ids(paths)
        token = {"csrf": csrf_of(deps, signed)}
        assert (await upload(signed, deps)).status_code == 303
        (doc_id,) = new_ids(paths, before)
        assert (
            await upload(signed, deps, b"%PDF-2", "b.pdf", f"/d/{doc_id}/file")
        ).status_code == 303
        form = {**token, "title": "Changed", "host": HOST, "address": "/changed"}
        assert (await signed.post(f"/d/{doc_id}", data=form)).status_code == 303
        assert (await signed.post(f"/d/{doc_id}/disable", data=token)).status_code == 303
        assert (await signed.post(f"/d/{doc_id}/delete", data=token)).status_code == 303
        entry = next(e for e in deps.writer.entries() if e.kind == "document")
        assert (await signed.post(f"/trash/{entry.name}/restore", data=token)).status_code == 303
        for item in deps.writer.entries():
            assert (await signed.post(f"/trash/{item.name}/delete", data=token)).status_code == 303
        await housekeeping(deps)
        assert len(actions(paths)) == 7
    finally:
        for folder in locked:
            folder.chmod(0o755)
    top = sorted(p.name for p in paths.config_dir.iterdir())
    assert top == ["config.yaml", "panel", "routes", "site", "state"]
    assert sorted(p.name for p in paths.state_dir.iterdir()) == ["counters.json"]
    assert sorted(p.name for p in paths.panel_dir.iterdir()) == ["actions.log"]
    assert yaml.safe_load(paths.config_file.read_text()) == {"hosts": [HOST]}


class TestWhatHappensMeanwhile:
    """The panel's last look at `routes/` is not trusted for a write: things change while an
    upload arrives, and the last step looks again."""

    async def test_the_address_is_taken_while_the_file_arrives(
        self, signed, deps, paths, monkeypatch
    ):
        from pdftunnel.panel import changes

        before = ids(paths)
        real = changes._receive

        async def and_then_another_takes_it(*args: Any) -> Any:
            reader = await real(*args)
            (paths.routes_dir / "off-0ff1" / "route.yaml").write_text(
                f"host: {HOST}\npath: /wanted\nfile: o.pdf\n"
            )
            return reader

        monkeypatch.setattr(changes, "_receive", and_then_another_takes_it)
        response = await upload(signed, deps, address="/wanted")
        assert response.status_code == 400 and 'id="address-error"' in response.text
        assert ids(paths) == before and list(paths.incoming_dir.iterdir()) == []

    async def test_the_document_goes_away_while_its_new_file_arrives(
        self, signed, deps, paths, monkeypatch
    ):
        import shutil

        from pdftunnel.panel import changes

        real = changes._receive

        async def and_then_it_is_gone(*args: Any) -> Any:
            reader = await real(*args)
            shutil.rmtree(paths.routes_dir / "download-a1b2")
            return reader

        monkeypatch.setattr(changes, "_receive", and_then_it_is_gone)
        response = await upload(signed, deps, b"%PDF-2", "b.pdf", "/d/download-a1b2/file")
        assert response.status_code == 404
        assert list(paths.incoming_dir.iterdir()) == [] and deps.writer.entries() == []

    async def test_a_client_that_goes_away_in_the_middle(self, deps, paths):
        """The upload is cut by the connection: nothing of it stays."""
        from pdftunnel.panel import create_panel_app
        from pdftunnel.panel.session import COOKIE

        value, session = deps.sessions.issue(7)
        token = deps.sessions.csrf_token(session).encode()
        head = raw_body(
            [
                ("csrf", None, token),
                ("title", None, b"T"),
                ("host", None, HOST.encode()),
                ("address", None, b"/by-hand"),
            ]
        )
        head = head.rsplit(f"--{BOUNDARY}--".encode(), 1)[0] + FILE_HEAD + b"%PDF-half of a file"
        messages: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return messages.pop(0)

        sent: list[Any] = []

        async def send(message: Any) -> None:
            sent.append(message)

        for path in ("/new", "/d/download-a1b2/file"):
            messages[:] = [
                {"type": "http.request", "body": head, "more_body": True},
                {"type": "http.disconnect"},
            ]
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "https",
                "path": path,
                "raw_path": path.encode(),
                "query_string": b"",
                "root_path": "",
                "headers": [
                    (b"host", PANEL.encode()),
                    (b"cookie", f"{COOKIE}={value}".encode()),
                    (b"content-type", RAW["Content-Type"].encode()),
                ],
                "client": ("203.0.113.5", 4000),
                "server": ("127.0.0.1", 8080),
            }
            await create_panel_app(deps)(scope, receive, send)
            assert list(paths.incoming_dir.iterdir()) == []
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").read_bytes() == PDF

    async def test_a_restore_onto_an_id_that_is_taken(self, signed, deps, paths):
        token = {"csrf": csrf_of(deps, signed)}
        await signed.post("/d/download-a1b2/delete", data=token)
        (entry,) = deps.writer.entries()
        (paths.routes_dir / "download-a1b2").mkdir()
        response = await signed.post(f"/trash/{entry.name}/restore", data=token)
        assert response.status_code == 409 and "Ya hay un documento con este identificador." in (
            response.text
        )
        assert deps.writer.entries() == [entry]

    async def test_an_entry_the_panel_did_not_make_can_only_be_removed(self, signed, deps, paths):
        odd = paths.trash_dir / "20261203T101200Z-odd-0dd1"
        odd.mkdir(parents=True)
        token = {"csrf": csrf_of(deps, signed)}
        page = (await signed.get("/trash", params={"lang": "en"})).text
        assert "Not an entry the panel made" in page and f"/trash/{odd.name}/restore" not in page
        assert (await signed.post(f"/trash/{odd.name}/restore", data=token)).status_code == 404
        assert (await signed.post(f"/trash/{odd.name}/delete", data=token)).status_code == 303
        assert not odd.exists()

    @pytest.mark.parametrize("action", ["disable", "enable", "delete"])
    async def test_a_document_that_is_no_longer_there(self, signed, deps, paths, action):
        import shutil

        shutil.rmtree(paths.routes_dir / "download-a1b2")  # the panel has not looked yet
        token = {"csrf": csrf_of(deps, signed)}
        response = await signed.post(f"/d/download-a1b2/{action}", data=token)
        assert response.status_code == 404


def upload_scope(path: str, cookie: str) -> dict[str, Any]:
    """A POST of a form with a file, as the server hands it to the panel."""
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", PANEL.encode()),
            (b"cookie", cookie.encode()),
            (b"content-type", RAW["Content-Type"].encode()),
        ],
        "client": ("203.0.113.5", 4000),
        "server": ("127.0.0.1", 8080),
    }


async def answer_of(
    app: Any, scope: dict[str, Any], receive: Any
) -> tuple[int, dict[str, str], str]:
    sent: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    headers = {name.decode(): value.decode() for name, value in sent[0]["headers"]}
    return int(sent[0]["status"]), headers, body.decode()


async def never() -> dict[str, Any]:
    """The wait for a piece that does not come."""
    await asyncio.Event().wait()
    raise AssertionError("nothing sets that event")  # pragma: no cover


class TestAnUploadThatStopsArriving:
    """The phone leaves the network in the middle of an upload and no byte comes any more. The
    server below would wait for good, with the part file on the disk. After the time without
    a piece the panel ends the request: 408, the connection closed, nothing left behind."""

    @staticmethod
    def session_of(deps) -> tuple[str, bytes]:
        from pdftunnel.panel.session import COOKIE

        value, session = deps.sessions.issue(7)
        return f"{COOKIE}={value}", deps.sessions.csrf_token(session).encode()

    @staticmethod
    def fields(token: bytes, path: str) -> list[tuple[str, str | None, bytes]]:
        if path != "/new":
            return [("csrf", None, token)]
        return [
            ("csrf", None, token),
            ("title", None, b"Typed before"),
            ("host", None, HOST.encode()),
            ("address", None, b"/by-hand"),
            ("enabled", None, b"1"),
        ]

    @pytest.mark.parametrize("path", ["/new", "/d/download-a1b2/file"])
    async def test_in_the_middle_of_the_file(self, deps, paths, path, caplog):
        from pdftunnel.panel import create_panel_app

        deps.body_seconds = 0.05
        cookie, token = self.session_of(deps)
        start = raw_body(self.fields(token, path)).rsplit(f"--{BOUNDARY}--".encode(), 1)[0]
        messages = [
            {"type": "http.request", "body": start + FILE_HEAD + b"%PDF-half", "more_body": True}
        ]
        while_waiting: list[str] = []

        async def receive() -> dict[str, Any]:
            if messages:
                return messages.pop(0)
            while_waiting.extend(p.name for p in paths.incoming_dir.iterdir())
            return await never()

        before = ids(paths)
        started = time.monotonic()
        with caplog.at_level("INFO"):
            status, headers, page = await answer_of(
                create_panel_app(deps), upload_scope(path, cookie), receive
            )
        assert status == 408 and time.monotonic() - started < 5
        # What is left of the body cannot be told from a new request
        assert headers["connection"] == "close" and headers["cache-control"] == "no-store"
        assert "La subida se ha quedado a medias y no se ha guardado." in page
        if path == "/new":
            assert 'value="Typed before"' in page  # nothing has to be typed twice
        # Its part file was there while the panel waited, and is gone with the answer
        assert len(while_waiting) == 1 and while_waiting[0].endswith(".part")
        assert list(paths.incoming_dir.iterdir()) == []
        assert ids(paths) == before and actions(paths) == [] and deps.writer.entries() == []
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").read_bytes() == PDF
        assert f"POST {PANEL}{path} 408 " in caplog.text
        assert "Traceback" not in caplog.text and "Unexpected error" not in caplog.text

    @pytest.mark.parametrize("path", ["/new", "/d/download-a1b2/file"])
    async def test_before_its_first_byte(self, deps, paths, path):
        from pdftunnel.panel import create_panel_app

        deps.body_seconds = 0.05
        cookie, _ = self.session_of(deps)
        status, headers, _ = await answer_of(
            create_panel_app(deps), upload_scope(path, cookie), never
        )
        assert status == 408 and headers["connection"] == "close"
        assert list(paths.incoming_dir.iterdir()) == []

    async def test_in_english(self, deps, paths):
        from pdftunnel.panel import create_panel_app

        deps.body_seconds = 0.05
        cookie, _ = self.session_of(deps)
        scope = upload_scope("/new", f"{cookie}; lang=en")
        _, _, page = await answer_of(create_panel_app(deps), scope, never)
        assert "The upload stopped arriving and was not stored. Try again." in page

    async def test_slow_but_arriving_is_stored(self, deps, paths):
        """A phone on a weak network: every piece late, none too late. The time is counted
        between two pieces, so the whole upload may take as long as it takes."""
        from pdftunnel.panel import create_panel_app

        deps.body_seconds = 0.15
        cookie, token = self.session_of(deps)
        content = b"%PDF-" + b"slow " * 60
        body = raw_body([*self.fields(token, "/new"), ("file", "slow.pdf", content)])
        size = len(body) // 8 + 1
        messages = [
            {"type": "http.request", "body": body[at : at + size], "more_body": True}
            for at in range(0, len(body), size)
        ]
        messages.append({"type": "http.request", "body": b"", "more_body": False})
        pieces = len(messages)

        async def receive() -> dict[str, Any]:
            if not messages:
                return await never()
            await asyncio.sleep(0.03)
            return messages.pop(0)

        before = ids(paths)
        started = time.monotonic()
        status, headers, _ = await answer_of(
            create_panel_app(deps), upload_scope("/new", cookie), receive
        )
        # Longer as a whole than the time allowed between two pieces
        assert pieces >= 8 and time.monotonic() - started > 0.2
        assert status == 303 and "connection" not in headers
        (doc_id,) = new_ids(paths, before)
        assert (paths.routes_dir / doc_id / "slow.pdf").read_bytes() == content
        assert list(paths.incoming_dir.iterdir()) == []


class TestWhatTheThirdReviewFound:
    async def test_an_odd_folder_in_the_trash_breaks_nothing(self, signed, deps, paths, caplog):
        """A folder made by hand whose name has a date that does not exist: the page answered
        500 and the daily clean-up ended for good."""
        for name in ("20261399T101200Z-odd-0dd1", "99991231T235959Z-edge-3dg3"):
            (paths.trash_dir / name).mkdir(parents=True)
        await signed.post("/d/download-a1b2/delete", data={"csrf": csrf_of(deps, signed)})
        page = await signed.get("/trash")
        assert page.status_code == 200 and "catalogue.pdf" in page.text
        assert "20261399T101200Z" not in page.text and "edge-3dg3" in page.text
        await housekeeping(deps)  # no error leaves it
        assert (paths.trash_dir / "20261399T101200Z-odd-0dd1").is_dir()

    async def test_the_disk_fills_up_while_the_file_arrives(
        self, signed, deps, paths, monkeypatch, caplog
    ):
        """The answer was a 500 with a traceback, and the part file stayed: on a full disk the
        leftovers keep it full."""
        import errno
        from pathlib import Path

        real_open = Path.open

        class Full:
            def __init__(self, inner: Any) -> None:
                self.inner = inner

            def write(self, data: bytes) -> int:
                raise OSError(errno.ENOSPC, "No space left on device")

            def close(self) -> None:
                self.inner.close()

        def full_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            handle = real_open(self, mode, *args, **kwargs)
            return Full(handle) if self.suffix == ".part" and "w" in mode else handle

        monkeypatch.setattr(Path, "open", full_open)
        before = ids(paths)
        for path in ("/new", "/d/download-a1b2/file"):
            with caplog.at_level("ERROR"):
                response = await upload(signed, deps, PDF, "a.pdf", path)
            assert response.status_code == 500
            assert "No se ha podido guardar el archivo en el servidor." in response.text
            assert list(paths.incoming_dir.iterdir()) == []
        assert ids(paths) == before
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").read_bytes() == PDF
        assert caplog.text.count("Cannot store an upload: No space left on device") == 2
        assert "Traceback" not in caplog.text

    async def test_incoming_is_gone(self, signed, deps, paths, caplog):
        paths.incoming_dir.rmdir()
        with caplog.at_level("ERROR"):
            response = await upload(signed, deps)
        assert response.status_code == 500 and "Cannot store an upload" in caplog.text
        assert "Unexpected error" not in caplog.text

    async def test_the_last_step_fails(self, signed, deps, paths, monkeypatch, caplog):
        def refused(*args: Any) -> None:
            raise OSError(28, "No space left on device")

        before = ids(paths)
        monkeypatch.setattr(deps.writer, "create", refused)
        with caplog.at_level("ERROR"):
            response = await upload(signed, deps)
        assert response.status_code == 500 and 'value="Price list"' in response.text
        assert ids(paths) == before and list(paths.incoming_dir.iterdir()) == []
        monkeypatch.setattr(deps.writer, "replace_file", refused)
        response = await upload(signed, deps, b"%PDF-2", "b.pdf", "/d/download-a1b2/file")
        assert response.status_code == 500 and list(paths.incoming_dir.iterdir()) == []
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").read_bytes() == PDF

    async def test_a_long_name_in_chinese_letters(self, signed, deps, paths):
        """120 letters of three bytes each: 96 were kept, 292 bytes, and the rename failed."""
        before = ids(paths)
        response = await upload(signed, deps, name="漢" * 120 + ".pdf")
        assert response.status_code == 303
        stored = document_of(paths, new_ids(paths, before)[0]).file
        assert stored is not None and len(stored.encode()) <= 240 and stored.startswith("漢" * 50)

    async def test_a_stop_that_cuts_an_upload_removes_its_part(self, deps, paths):
        """The server cancels what is still running after its short wait."""
        import asyncio

        from pdftunnel.panel import create_panel_app
        from pdftunnel.panel.session import COOKIE

        value, session = deps.sessions.issue(7)
        token = deps.sessions.csrf_token(session).encode()
        head = raw_body(
            [
                ("csrf", None, token),
                ("title", None, b"T"),
                ("host", None, HOST.encode()),
                ("address", None, b"/by-hand"),
            ]
        )
        head = head.rsplit(f"--{BOUNDARY}--".encode(), 1)[0] + FILE_HEAD + b"%PDF-half of a file"
        arriving = asyncio.Event()

        async def receive() -> dict[str, Any]:
            if not arriving.is_set():
                arriving.set()
                return {"type": "http.request", "body": head, "more_body": True}
            await asyncio.sleep(60)  # the rest never comes
            return {"type": "http.disconnect"}

        sent: list[Any] = []

        async def send(message: Any) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": "/new",
            "raw_path": b"/new",
            "query_string": b"",
            "root_path": "",
            "headers": [
                (b"host", PANEL.encode()),
                (b"cookie", f"{COOKIE}={value}".encode()),
                (b"content-type", RAW["Content-Type"].encode()),
            ],
            "client": ("203.0.113.5", 4000),
            "server": ("127.0.0.1", 8080),
        }
        task = asyncio.create_task(create_panel_app(deps)(scope, receive, send))
        await arriving.wait()
        await asyncio.sleep(0.05)
        assert len(list(paths.incoming_dir.iterdir())) == 1  # the part is being written
        task.cancel()
        await task  # it ends by itself: no CancelledError leaves it, so no traceback in the log
        assert list(paths.incoming_dir.iterdir()) == []
        assert sent[0]["status"] == 503

    async def test_every_byte_counts_towards_the_limit(self, signed, deps, paths):
        """What follows the form's end, or one field sent again and again, was read without
        an end: 187 MiB with a limit of 100 MB."""
        deps.source.reconfigure(Config(hosts=[HOST], panel={"host": PANEL, "upload_max_mb": 1}))
        token = csrf_of(deps, signed).encode()

        async def after_the_end(read: list[int]) -> AsyncIterator[bytes]:
            yield f"--{BOUNDARY}--\r\n".encode()
            for _ in range(400):
                read[0] += 1
                yield b"y" * 65536

        async def one_field_again_and_again(read: list[int]) -> AsyncIterator[bytes]:
            yield raw_body([("csrf", None, token)]).rsplit(f"--{BOUNDARY}--".encode(), 1)[0]
            part = raw_body([("title", None, b"t" * 8000)]).rsplit(f"--{BOUNDARY}--".encode(), 1)[0]
            for _ in range(4000):
                read[0] += 1
                yield part

        for body, each in ((after_the_end, 65536), (one_field_again_and_again, 8000)):
            read = [0]
            response = await signed.post("/new", content=body(read), headers=RAW)
            assert response.status_code == 413
            assert read[0] * each < 2.2 * 1024 * 1024  # the limit plus 1 MiB, not 25 MiB

    @pytest.mark.parametrize(
        "route",
        [
            "host: gone.example.net\npath: /x\nfile: a.pdf\ntitle: Away\n",  # host left hosts:
            f"host: {HOST}\npath: /download\nfile: a.pdf\ntitle: Clash\n",  # address is taken
            f"host: {HOST}\npath: /y\nfile: a.pdf\naccess: true\n",  # access without settings
        ],
    )
    async def test_a_broken_document_has_one_button(self, signed, deps, paths, route):
        """8.6. Its form offered only the valid host names, and a plain Save moved a document
        whose host name had left hosts: to the first of them."""
        folder = paths.routes_dir / "zz-broken-b4d1"
        folder.mkdir()
        (folder / "route.yaml").write_text(route)
        (folder / "a.pdf").write_bytes(PDF)
        deps.source.reconfigure()
        token = {"csrf": csrf_of(deps, signed)}
        html = (await signed.get("/d/zz-broken-b4d1")).text
        forms = re.findall(r'<form method="post" action="([^"]+)"', html)
        assert forms == ["/logout", "/d/zz-broken-b4d1/delete"]
        form = {**token, "title": "T", "host": HOST, "address": "/x"}
        assert (await signed.post("/d/zz-broken-b4d1", data=form)).status_code == 404
        for action in ("enable", "disable"):
            assert (await signed.post(f"/d/zz-broken-b4d1/{action}", data=token)).status_code == 404
        response = await upload(signed, deps, PDF, "b.pdf", "/d/zz-broken-b4d1/file")
        assert response.status_code == 404
        assert (folder / "route.yaml").read_text() == route  # nothing was changed
        assert (await signed.post("/d/zz-broken-b4d1/delete", data=token)).status_code == 303
        assert not folder.exists()

    async def test_a_refused_restore_still_lists_the_trash(self, signed, deps, paths):
        token = {"csrf": csrf_of(deps, signed)}
        await signed.post("/d/download-a1b2/delete", data=token)
        (entry,) = deps.writer.entries()
        (paths.routes_dir / "download-a1b2").mkdir()
        response = await signed.post(f"/trash/{entry.name}/restore", data=token)
        assert response.status_code == 409
        assert "La papelera está vacía." not in response.text
        assert f'action="/trash/{entry.name}/restore"' in response.text

    async def test_the_start_empties_incoming_and_a_daily_run_does_not(self, deps, paths):
        (paths.incoming_dir / "cut-by-a-stop.part").write_bytes(b"x")
        await housekeeping(deps)
        assert len(list(paths.incoming_dir.iterdir())) == 1
        await housekeeping(deps, start=True)
        assert list(paths.incoming_dir.iterdir()) == []


AHEAD = "2999-01-01T00:00:00Z"


class TestATimedDocumentIsKept:
    """`starts_on` is not in the settings form. Whatever the panel does to a document that
    waits for its time, the time stays, or the document would open at once."""

    @pytest.fixture
    def timed(self, paths, deps) -> str:
        write_pages = {HOST: {"title": "Guides"}}
        paths.site_dir.mkdir(exist_ok=True)
        paths.pages_file.write_text(yaml.safe_dump(write_pages))
        write_document(
            paths,
            "timed-t1m3",
            {
                "host": HOST,
                "path": "/timed",
                "file": "a.pdf",
                "title": "Timed",
                "listed": True,
                "starts_on": AHEAD,
            },
            {"a.pdf": PDF},
        )
        deps.source.reconfigure()
        return "timed-t1m3"

    def still_waits(self, paths, doc_id: str) -> bool:
        document = document_of(paths, doc_id)
        text = (paths.routes_dir / doc_id / "route.yaml").read_text()
        return (
            document.enabled
            and document.starts_on == datetime(2999, 1, 1, tzinfo=UTC)
            and f"starts_on: '{AHEAD}'" in text
            and served(paths).match(HOST, document.path) is None
        )

    async def test_a_save_of_its_settings(self, signed, deps, paths, timed):
        form = {"csrf": csrf_of(deps, signed), "title": "New title", "host": HOST}
        saved = await signed.post(f"/d/{timed}", data={**form, "address": "/timed"})
        assert saved.status_code == 303 and document_of(paths, timed).title == "New title"
        assert self.still_waits(paths, timed)
        moved = await signed.post(f"/d/{timed}", data={**form, "address": "/moved"})
        assert moved.status_code == 303 and document_of(paths, timed).path == "/moved"
        assert self.still_waits(paths, timed)

    async def test_a_new_file(self, signed, deps, paths, timed):
        response = await upload(signed, deps, b"%PDF-v2", "v2.pdf", f"/d/{timed}/file")
        assert response.status_code == 303 and self.still_waits(paths, timed)

    async def test_the_trash_and_back(self, signed, deps, paths, timed):
        token = {"csrf": csrf_of(deps, signed)}
        assert (await signed.post(f"/d/{timed}/delete", data=token)).status_code == 303
        (entry,) = deps.writer.entries()
        back = await signed.post(f"/trash/{entry.name}/restore", data=token)
        assert back.headers["location"] == f"/d/{timed}?m=restored"
        assert self.still_waits(paths, timed)

    async def test_it_cannot_be_pinned_before_it_is_on_the_page(self, signed, deps, paths, timed):
        token = {"csrf": csrf_of(deps, signed)}
        refused = await signed.post(f"/d/{timed}/pin", data=token)
        assert refused.status_code == 409 and document_of(paths, timed).pinned is None
        html = (await signed.get(f"/d/{timed}")).text
        assert f'action="/d/{timed}/pin"' not in html
        assert self.still_waits(paths, timed)

    async def test_it_holds_its_address_against_a_switch(self, signed, deps, paths, timed):
        """Another document on its address, made by hand and switched off: it cannot be
        switched on while this one waits there."""
        write_document(
            paths,
            "rival-r1v4",
            {"host": HOST, "path": "/timed", "file": "a.pdf", "enabled": False},
            {"a.pdf": PDF},
        )
        deps.source.reconfigure()
        token = {"csrf": csrf_of(deps, signed)}
        refused = await signed.post("/d/rival-r1v4/enable", data=token)
        assert refused.status_code == 409 and "Timed" in refused.text
        assert not document_of(paths, "rival-r1v4").enabled

    async def test_a_restore_onto_its_address_comes_back_switched_off(
        self, signed, deps, paths, timed
    ):
        write_document(
            paths, "rival-r1v4", {"host": HOST, "path": "/rival", "file": "a.pdf"}, {"a.pdf": PDF}
        )
        deps.source.reconfigure()
        token = {"csrf": csrf_of(deps, signed)}
        await signed.post("/d/rival-r1v4/delete", data=token)
        form = {**token, "title": "Timed", "host": HOST, "address": "/rival"}
        assert (await signed.post(f"/d/{timed}", data=form)).status_code == 303
        (entry,) = deps.writer.entries()
        back = await signed.post(f"/trash/{entry.name}/restore", data=token)
        assert back.headers["location"] == "/d/rival-r1v4?m=restored_off"
        assert not document_of(paths, "rival-r1v4").enabled
        assert self.still_waits(paths, timed)

    async def test_a_timed_one_that_comes_back_switched_off_loses_its_time(
        self, signed, deps, paths, timed
    ):
        token = {"csrf": csrf_of(deps, signed)}
        await signed.post(f"/d/{timed}/delete", data=token)
        write_document(
            paths, "taker-t4k3", {"host": HOST, "path": "/timed", "file": "a.pdf"}, {"a.pdf": PDF}
        )
        deps.source.reconfigure()
        (entry,) = deps.writer.entries()
        back = await signed.post(f"/trash/{entry.name}/restore", data=token)
        assert back.headers["location"] == f"/d/{timed}?m=restored_off"
        document = document_of(paths, timed)
        assert not document.enabled and document.starts_on is None
