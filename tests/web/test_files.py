import logging

import pytest

from tests.conftest import OTHER, PDF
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
    "host", ["nope.example.com", "example.com", "docs.example.com.evil.example", "127.0.0.1"]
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
