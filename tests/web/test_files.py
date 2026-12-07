import logging
from collections.abc import MutableMapping
from typing import Any
from urllib.parse import quote

import pytest

from pdftunnel.web import create_app
from tests.conftest import HOST, OTHER, PDF, write_document
from tests.fakes.access import FakeKeys


async def test_inline_pdf_with_encoded_name(client):
    response = await client.get("/")
    assert response.status_code == 200
    assert response.content == PDF
    headers = response.headers
    assert headers["content-type"] == "application/pdf"
    assert headers["content-disposition"] == "inline; filename*=utf-8''Cat%C3%A1logo%202026.pdf"
    assert headers["cache-control"] == "public, max-age=300"
    assert headers["accept-ranges"] == "bytes"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "etag" in headers and "last-modified" in headers
    assert "server" not in headers
    assert "x-robots-tag" not in headers  # listed


async def test_attachment(client):
    response = await client.get("/download")
    assert response.headers["content-disposition"] == 'attachment; filename="catalogue.pdf"'


async def test_head(client):
    response = await client.head("/")
    assert response.status_code == 200 and response.content == b""
    assert int(response.headers["content-length"]) == len(PDF)


async def test_range(client):
    response = await client.get("/", headers={"Range": "bytes=0-7"})
    assert response.status_code == 206
    assert response.content == PDF[:8]
    assert response.headers["content-range"] == f"bytes 0-7/{len(PDF)}"
    assert response.headers["cache-control"] == "public, max-age=300"


async def test_range_not_satisfiable(client):
    response = await client.get("/", headers={"Range": "bytes=99999-"})
    assert response.status_code == 416
    assert response.headers["cache-control"] == "no-store"
    unlisted = await client.get("/secret-k7f3q9x2", headers={"Range": "bytes=99999-"})
    assert unlisted.status_code == 416 and unlisted.headers["x-robots-tag"] == "noindex"
    malformed = await client.get("/secret-k7f3q9x2", headers={"Range": "bytes=9-1"})
    assert malformed.status_code == 400 and malformed.headers["x-robots-tag"] == "noindex"
    assert malformed.headers["cache-control"] == "no-store"


async def test_conditional(client):
    first = await client.get("/")
    etag, modified = first.headers["etag"], first.headers["last-modified"]
    again = await client.get("/", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert again.headers["etag"] == etag and again.headers["cache-control"].startswith("public")
    weak = await client.get("/", headers={"If-None-Match": f'W/{etag}, "other"'})
    assert weak.status_code == 304
    assert (await client.get("/", headers={"If-None-Match": '"other"'})).status_code == 200
    assert (await client.get("/", headers={"If-Modified-Since": modified})).status_code == 304
    old = "Mon, 01 Jan 2001 00:00:00 GMT"
    assert (await client.get("/", headers={"If-Modified-Since": old})).status_code == 200
    assert (await client.get("/", headers={"If-Modified-Since": "garbage"})).status_code == 200
    ranged = await client.get("/", headers={"If-None-Match": etag, "Range": "bytes=0-1"})
    assert ranged.status_code == 206


async def test_folder_file_and_text(client):
    pdf = await client.get("/docs/a.pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"] == 'inline; filename="a.pdf"'
    # Behind a link made by hand the reader saves the name that was asked
    alias = await client.get("/docs/alias.pdf")
    assert alias.headers["content-disposition"] == 'inline; filename="alias.pdf"'
    assert alias.content == pdf.content
    txt = await client.get("/docs/b.txt")
    assert txt.status_code == 200 and txt.headers["content-type"].startswith("text/plain")
    assert txt.text == "hello\n"


async def test_secret_address_works_without_login(client):
    assert (await client.get("/secret-k7f3q9x2")).status_code == 200


class TestRobots:
    async def test_unlisted_document_asks_search_engines_to_stay_away(self, client):
        response = await client.get("/secret-k7f3q9x2")
        assert response.headers["x-robots-tag"] == "noindex"
        etag = response.headers["etag"]
        revalidated = await client.get("/secret-k7f3q9x2", headers={"If-None-Match": etag})
        assert revalidated.status_code == 304 and revalidated.headers["x-robots-tag"] == "noindex"
        ranged = await client.get("/secret-k7f3q9x2", headers={"Range": "bytes=0-1"})
        assert ranged.status_code == 206 and ranged.headers["x-robots-tag"] == "noindex"
        head = await client.head("/secret-k7f3q9x2")
        assert head.headers["x-robots-tag"] == "noindex"

    async def test_listed_documents_say_nothing(self, client):
        for path in ("/", "/download", "/docs/a.pdf", "/docs/"):
            assert "x-robots-tag" not in (await client.get(path)).headers

    async def test_unlisted_folder_and_access_refusal(self, client, paths, deps):
        (paths.routes_dir / "plain-p1a2" / "route.yaml").write_text(
            "host: docs.example.com\npath: /plain/\ndir: files\nlisting: true\n"
        )
        deps.source.reconfigure()
        listing = await client.get("/plain/")
        assert listing.status_code == 200 and listing.headers["x-robots-tag"] == "noindex"
        (paths.routes_dir / "plain-p1a2" / "files" / "sub").mkdir()
        inside = await client.get("/plain/sub/")  # a folder inside it: as its document
        assert inside.status_code == 200 and inside.headers["x-robots-tag"] == "noindex"
        forbidden = await client.get("/private")
        assert forbidden.status_code == 403 and forbidden.headers["x-robots-tag"] == "noindex"

    async def test_not_found_says_nothing(self, client):
        assert "x-robots-tag" not in (await client.get("/nope")).headers


@pytest.mark.parametrize(
    "path",
    [
        "/old.pdf",
        "/catalogue.pdf",
        "/route.yaml",
        "/catalogue-k3f9/catalogue.pdf",
        "/routes/catalogue-k3f9/catalogue.pdf",
        "/files/catalogue.pdf",
        "/missing",
        "/off",
        "/escape",
        "/sibling",
        "/docs/.hidden",
        "/docs/sub",
        "/docs/nope.pdf",
        "/docs/up.txt",
        "/docs/sibling.pdf",
        "/docs/escape.txt",
        "/plain/",
        "/%2e%2e/outside.txt",
        "/docs/%2e%2e/notes.txt",
        "/docs/../notes.txt",
        "/docs/a.pdf%00",
        "/.trash/",
        "/nope",
        "/_pdftunnel/nope.css",
        "/api/nope",
    ],
)
async def test_not_found(client, path):
    response = await client.get(path)
    assert response.status_code == 404
    assert response.text == "Not found\n"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "path",
    [
        "/docs/a%09.pdf",  # Starlette's rebuilt path drops a tab,
        "/docs/a.pdf%0A",  # a line break
        "/docs/a%0D.pdf",  # and a carriage return
        "/do%09cs/a.pdf",
        "/down%0Aload",
        "/secret-k7f3%09q9x2",
        "/%0A",
        "/docs/%0D",
    ],
)
async def test_an_address_has_one_spelling(client, deps, path):
    """The address is matched as the server decoded it, once. Matched in Starlette's rebuilt
    form, a tab, a carriage return or a line break at the end answered with the document. (A
    line break in the middle never reaches the matching: the router refuses it first, and the
    answer is the same.)"""
    response = await client.get(path)
    assert response.status_code == 404 and response.text == "Not found\n"
    assert response.headers["cache-control"] == "no-store"
    assert deps.counters.snapshot() == {}


@pytest.mark.parametrize("path", ["http://other.example/x", "*", "", "/a\nb", "/docs/a\n.pdf"])
async def test_what_no_route_takes_is_the_same_not_found(deps, path):
    """A request target that is not a path, or a path with a line break in the middle: the
    router has no route for them. FastAPI's own answer is JSON, which a visitor would get
    nowhere else."""
    sent: list[MutableMapping[str, Any]] = []

    async def receive() -> MutableMapping[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    scope: MutableMapping[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"docs.example.com")],
        "client": ("127.0.0.1", 5000),
        "server": ("127.0.0.1", 8080),
    }
    await create_app(deps)(scope, receive, send)
    headers = dict(sent[0]["headers"])
    assert sent[0]["status"] == 404
    assert b"".join(message.get("body", b"") for message in sent[1:]) == b"Not found\n"
    assert headers[b"content-type"] == b"text/plain; charset=utf-8"
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"x-content-type-options"] == b"nosniff"


@pytest.mark.parametrize(
    "name", ["q?x.pdf", "h#x.pdf", "back\\slash.pdf", "p%41.pdf", "a b.pdf", "tab\there.pdf"]
)
async def test_a_file_with_an_odd_name_answers_under_its_own_address(client, paths, name):
    """In the rebuilt form ? and # came back encoded, so these two were never found."""
    files = paths.routes_dir / "docs-d0c5" / "files"
    (files / name).write_bytes(b"this one")
    (files / "pA.pdf").write_bytes(b"another file")
    response = await client.get("/docs/" + quote(name, safe=""))
    assert response.status_code == 200 and response.content == b"this one"


async def test_a_file_that_goes_away_between_the_match_and_the_answer(client, deps, monkeypatch):
    """The panel deletes and replaces files: this is a normal event, not an error."""
    real = deps.source.routes.match

    def match_then_remove(host, url_path):
        found = real(host, url_path)
        if found is not None:
            found.path.unlink()
        return found

    monkeypatch.setattr(deps.source.routes, "match", match_then_remove)
    response = await client.get("/download")
    assert response.status_code == 404 and response.text == "Not found\n"
    assert response.headers["cache-control"] == "no-store"
    assert deps.counters.snapshot() == {}  # not an open


@pytest.mark.parametrize(
    "host",
    [
        "nope.example.com",
        "example.com",
        "docs.example.com.evil.example",
        "docs.example.com..",
        "127.0.0.1",
    ],
)
async def test_wrong_host(client, host):
    response = await client.get("/", headers={"Host": host})
    assert response.status_code == 404 and response.headers["cache-control"] == "no-store"


async def test_the_host_chooses_the_document(client):
    other = await client.get("/", headers={"Host": OTHER})
    assert other.status_code == 200 and "x.pdf" in other.headers["content-disposition"]
    assert (await client.get("/download", headers={"Host": OTHER})).status_code == 404
    with_port = await client.get("/download", headers={"Host": "docs.example.com:8080"})
    assert with_port.status_code == 200
    # The name written in full, with its dot: the same name, for a document and for a listing
    in_full = await client.get("/download", headers={"Host": "docs.example.com."})
    assert in_full.status_code == 200 and in_full.content == with_port.content
    assert (
        await client.get("/docs/", headers={"Host": "Docs.Example.com.:8080"})
    ).status_code == 200
    assert (await client.get("/download", headers={"Host": f"{OTHER}."})).status_code == 404


async def test_a_backslash_in_an_address_answers_under_its_encoded_link(client, deps, paths):
    """A browser turns a backslash that is typed into a slash, so the address works there
    through its link only: the encoded one, which is what the panel shows and copies."""
    from pdftunnel.web.pages import encoded_address

    write_document(
        paths, "back-b4ck", {"host": HOST, "path": "/a\\b", "file": "a.pdf"}, {"a.pdf": PDF}
    )
    deps.source.reconfigure()
    assert encoded_address("/a\\b") == "/a%5Cb"
    assert (await client.get("/a%5Cb")).status_code == 200
    assert (await client.get("/a/b")).status_code == 404  # what a typed backslash becomes


async def test_without_any_forwarded_header(client):
    response = await client.get("/download")
    assert response.status_code == 200
    assert "location" not in response.headers


async def test_forwarded_headers_change_nothing(client):
    response = await client.get(
        "/download",
        headers={
            "X-Forwarded-Proto": "http",
            "X-Forwarded-Host": OTHER,
            "X-Forwarded-For": "203.0.113.9",
        },
    )
    assert response.status_code == 200 and "location" not in response.headers


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"])
@pytest.mark.parametrize("path", ["/", "/docs/a.pdf", "/healthz", "/api/status", "/nope"])
async def test_only_get_and_head(client, deps, method, path):
    response = await client.request(method, path)
    assert response.status_code == 405
    assert response.headers["allow"] == "GET, HEAD"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert deps.counters.snapshot() == {}


@pytest.mark.parametrize(
    "path", ["/", "/docs/a.pdf", "/docs/", "/healthz", "/_pdftunnel/app.css", "/api/status"]
)
async def test_head_wherever_get(client, deps, path):
    deps.api_token = "t"
    get = await client.get(path, headers={"Authorization": "Bearer t"})
    head = await client.head(path, headers={"Authorization": "Bearer t"})
    assert head.status_code == get.status_code == 200
    assert head.content == b""
    assert head.headers["content-type"] == get.headers["content-type"]
    assert head.headers["cache-control"] == get.headers["cache-control"]


async def test_access_document_without_token(client, caplog):
    response = await client.get("/private")
    assert response.status_code == 403
    assert response.headers["cache-control"] == "private, no-store"
    assert "no Access token" in caplog.text


async def test_access_document_with_bad_token(client, caplog):
    response = await client.get("/private", headers={"Cf-Access-Jwt-Assertion": FakeKeys().token()})
    assert response.status_code == 403
    assert "refused" in caplog.text


async def test_access_log_lines_name_the_request_as_the_access_log_does(
    client, paths, deps, keys, caplog
):
    """`<host><path>` escaped, the host in lower case: an address cannot write a false line
    into the log. A file's name on disk may hold a carriage return and end in a line break;
    the request's path, decoded, then holds them too."""
    write_document(
        paths,
        "lines-l1n3",
        "host: docs.example.com\npath: /locked/\ndir: files\naccess: true\n",
        {"files/p\r.pdf\n": PDF},
    )
    deps.source.reconfigure()
    address = "/locked/p%0D.pdf%0A"
    upper = {"Host": "Docs.Example.COM"}
    with caplog.at_level(logging.DEBUG, logger="pdftunnel.web.app"):
        refused = await client.get(address, headers=upper)
        opened = await client.get(
            address, headers={**upper, "Cf-Access-Jwt-Assertion": keys.token()}
        )
        deps.source.verifier = None
        unconfigured = await client.get(address, headers=upper)
    assert (refused.status_code, opened.status_code, unconfigured.status_code) == (403, 200, 403)
    lines = [r.getMessage() for r in caplog.records if r.name == "pdftunnel.web.app"]
    assert len(lines) == 3
    assert all("\n" not in line and "\r" not in line for line in lines)
    named = "docs.example.com/locked/p%0D.pdf%0A"
    assert lines[0].startswith(f"{named} refused: ")
    assert lines[1].startswith(f"{named} opened by ")
    assert lines[2] == f"{named} needs Cloudflare Access but access: is not configured"


async def test_access_document_with_valid_token(client, keys):
    response = await client.get("/private", headers={"Cf-Access-Jwt-Assertion": keys.token()})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"


async def test_access_folder_listing_is_private(client, keys, paths, deps):
    (paths.routes_dir / "docs-d0c5" / "route.yaml").write_text(
        "host: docs.example.com\npath: /docs/\ndir: files\nlisting: true\nlisted: true\n"
        "access: true\n"
    )
    deps.source.reconfigure()
    token = {"Cf-Access-Jwt-Assertion": keys.token()}
    listing = await client.get("/docs/", headers=token)
    assert listing.status_code == 200 and listing.headers["cache-control"] == "private, no-store"
    file = await client.get("/docs/a.pdf", headers=token)
    assert file.headers["cache-control"] == "private, no-store"
    # A folder inside it is behind the same check: nothing of it without the login
    inside = await client.get("/docs/sub/", headers=token)
    assert inside.status_code == 200 and "deep.pdf" in inside.text
    assert inside.headers["cache-control"] == "private, no-store"
    refused = await client.get("/docs/sub/")
    assert refused.status_code == 403 and "deep.pdf" not in refused.text
    assert refused.headers["cache-control"] == "private, no-store"


async def test_access_document_when_verification_is_unconfigured(client, deps, caplog):
    deps.source.verifier = None
    response = await client.get("/private")
    assert response.status_code == 403
    assert "access: is not configured" in caplog.text


async def test_counters_count_opens_by_id(client, deps):
    await client.get("/")
    await client.get("/")
    await client.head("/")
    await client.get("/", headers={"Range": "bytes=0-1"})
    await client.get("/docs/a.pdf")
    await client.get("/nope")
    await client.get("/private")  # refused: not an open
    assert deps.counters.snapshot() == {"catalogue-k3f9": 2, "docs-d0c5": 1}


async def test_a_revalidation_counts_as_an_open(client, deps):
    etag = (await client.get("/download")).headers["etag"]
    response = await client.get("/download", headers={"If-None-Match": etag})
    assert response.status_code == 304
    assert deps.counters.get("download-a1b2") == 2


async def test_cache_max_age_zero(client, deps):
    from tests.web.conftest import make_config

    deps.source.reconfigure(make_config(cache={"max_age": 0}))
    response = await client.get("/")
    assert response.headers["cache-control"] == "no-cache"


async def test_stylesheets(client, deps, tmp_path):
    css = await client.get("/_pdftunnel/app.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert css.headers["cache-control"] == "no-cache"
    again = await client.get("/_pdftunnel/app.css", headers={"If-None-Match": css.headers["etag"]})
    assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"
    missing = await client.get("/_pdftunnel/custom.css")
    assert missing.status_code == 404 and missing.headers["cache-control"] == "no-store"
    custom = tmp_path / "custom.css"
    custom.write_text("h1 { color: red }")
    deps.custom_css = str(custom)
    response = await client.get("/_pdftunnel/custom.css")
    assert response.status_code == 200 and "red" in response.text
    assert response.headers["cache-control"] == "no-cache"
    revalidated = await client.get(
        "/_pdftunnel/custom.css", headers={"If-Modified-Since": response.headers["last-modified"]}
    )
    assert revalidated.status_code == 304
    custom.unlink()
    assert (await client.get("/_pdftunnel/custom.css")).status_code == 404


async def test_access_log_line(client, caplog):
    with caplog.at_level(logging.INFO, logger="pdftunnel.access"):
        await client.get("/docs/a.pdf", headers={"CF-Connecting-IP": "203.0.113.9"})
        await client.head("/docs/a.pdf", headers={"CF-Connecting-IP": "203.0.113.9"})
        await client.get("/healthz")
    lines = [r.getMessage() for r in caplog.records if r.name == "pdftunnel.access"]
    assert any(line.startswith("203.0.113.9 GET docs.example.com/docs/a.pdf 200") for line in lines)
    assert any(
        line.startswith("203.0.113.9 HEAD docs.example.com/docs/a.pdf 200 0B") for line in lines
    )
    assert not any("/healthz" in line for line in lines)  # quiet path
