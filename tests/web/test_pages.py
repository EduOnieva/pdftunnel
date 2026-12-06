import os
import shutil

import pytest

from tests.conftest import PDF
from tests.web.conftest import make_config


async def test_root_without_a_document_is_not_found(client, deps, paths):
    shutil.rmtree(paths.routes_dir / "catalogue-k3f9")
    deps.source.reconfigure()
    response = await client.get("/")
    assert response.status_code == 404 and response.headers["cache-control"] == "no-store"


async def test_root_with_a_document_serves_it(client):
    response = await client.get("/", headers={"Accept": "text/html"})
    assert response.headers["content-type"] == "application/pdf"


async def test_listing_page(client):
    response = await client.get("/docs/")
    assert response.status_code == 200
    html = response.text
    assert '<html lang="en">' in html
    assert "<title>Documents</title>" in html
    assert 'href="/docs/a.pdf"' in html and 'href="/docs/b.txt"' in html
    assert 'href="/docs/alias.pdf"' in html
    assert ".hidden" not in html and "sub" not in html and "up.txt" not in html
    assert "sibling" not in html and "escape" not in html
    assert "&lt;" not in html
    assert 'name="robots"' not in html  # it follows its document, by header
    headers = response.headers
    assert headers["content-security-policy"].startswith("default-src 'none'")
    assert headers["x-frame-options"] == "DENY" and headers["cache-control"] == "no-cache"
    assert "custom.css" not in html


async def test_listing_links_custom_css(client, deps, tmp_path):
    deps.custom_css = str(tmp_path / "custom.css")
    assert "/_pdftunnel/custom.css" in (await client.get("/docs/")).text


async def test_listing_escapes_names(client, paths):
    (paths.routes_dir / "docs-d0c5" / "files" / "<b>.txt").write_text("x")
    html = (await client.get("/docs/")).text
    assert "&lt;b&gt;.txt" in html and "<b>.txt" not in html


async def test_listing_links_are_percent_encoded(client, paths):
    """Written as they are, the link of p%41.pdf opened pA.pdf, another file, and the links of
    q?x.pdf and h#x.pdf opened nothing."""
    files = paths.routes_dir / "docs-d0c5" / "files"
    for name in ("p%41.pdf", "q?x.pdf", "h#x.pdf", "a b.pdf", "café.pdf", "a&b.pdf"):
        (files / name).write_bytes(b"this one")
    (files / "pA.pdf").write_bytes(b"another file")
    html = (await client.get("/docs/")).text
    links = (
        "/docs/p%2541.pdf",
        "/docs/q%3Fx.pdf",
        "/docs/h%23x.pdf",
        "/docs/a%20b.pdf",
        "/docs/caf%C3%A9.pdf",
    )
    for link in links:
        assert f'href="{link}"' in html
        assert (await client.get(link)).content == b"this one"  # each link opens its own file
    assert 'href="/docs/a&amp;b.pdf"' in html
    assert ">p%41.pdf</a>" in html and ">q?x.pdf</a>" in html  # the label is the name as it is


async def test_a_file_gone_since_it_was_listed_is_left_out(client, deps, monkeypatch):
    real = deps.source.routes.listing
    monkeypatch.setattr(
        deps.source.routes, "listing", lambda folder: [*real(folder), folder / "vanished.pdf"]
    )
    response = await client.get("/docs/")
    assert response.status_code == 200
    assert "vanished.pdf" not in response.text and 'href="/docs/a.pdf"' in response.text


async def test_a_name_that_is_not_utf8_does_not_break_the_listing(client, paths):
    try:
        (paths.routes_dir / "docs-d0c5" / "files" / os.fsdecode(b"bad\xff.pdf")).write_bytes(PDF)
    except OSError:
        pytest.skip("this file system takes only UTF-8 names")
    response = await client.get("/docs/")
    assert response.status_code == 200 and 'href="/docs/a.pdf"' in response.text
    assert "bad" not in response.text  # no address leads to it


async def test_listing_empty_in_both_languages(client, deps, paths):
    for name in ("a.pdf", "b.txt", "alias.pdf"):
        (paths.routes_dir / "docs-d0c5" / "files" / name).unlink()
    assert "This folder is empty." in (await client.get("/docs/")).text
    deps.source.reconfigure(make_config(site={"language": "es"}))
    html = (await client.get("/docs/")).text
    assert '<html lang="es">' in html and "Esta carpeta está vacía." in html


def test_human_size():
    from pdftunnel.web.pages import human_size

    assert human_size(0) == "0 B"
    assert human_size(999) == "999 B"
    assert human_size(2048) == "2.0 KB"
    assert human_size(5 * 1024 * 1024) == "5.0 MB"
    assert human_size(3 * 1024**3) == "3.0 GB"
    assert human_size(3000 * 1024**3) == "3000.0 GB"
