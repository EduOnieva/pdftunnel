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
    assert ".hidden" not in html and "up.txt" not in html
    assert "sibling" not in html and "escape" not in html
    # The folder inside is a row of its own, before the files; nothing is above this page
    assert '<a href="/docs/sub/">sub/</a>' in html and "deep.pdf" not in html
    assert html.index('href="/docs/sub/"') < html.index('href="/docs/a.pdf"')
    assert "Up one folder" not in html and 'class="where"' not in html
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
        deps.source.routes,
        "listing",
        lambda root, folder: [*real(root, folder), folder / "vanished.pdf"],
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
    shutil.rmtree(paths.routes_dir / "docs-d0c5" / "files" / "sub")
    assert "This folder is empty." in (await client.get("/docs/")).text
    deps.source.reconfigure(make_config(site={"language": "es"}))
    html = (await client.get("/docs/")).text
    assert '<html lang="es">' in html and "Esta carpeta está vacía." in html


class TestAFolderInside:
    """A folder inside a folder document: a row in the listing above it, and a listing of its
    own at its address."""

    async def test_its_listing(self, client, deps, paths):
        sub = paths.routes_dir / "docs-d0c5" / "files" / "sub"
        (sub / "más y más#1").mkdir()
        (sub / "más y más#1" / "x.pdf").write_bytes(PDF)
        (sub / "empty").mkdir()
        response = await client.get("/docs/sub/")
        assert response.status_code == 200
        html = response.text
        assert "<title>Documents</title>" in html
        assert '<p class="where"><a href="/docs/">← Up one folder</a> sub/</p>' in html
        assert '<a href="/docs/sub/deep.pdf">deep.pdf</a>' in html
        # Encoded like every address on a page: a space, an accent and a # stay one link
        link = "/docs/sub/m%C3%A1s%20y%20m%C3%A1s%231/"
        assert f'<a href="{link}">más y más#1/</a>' in html
        assert '<span class="meta">Folder</span>' in html
        assert html.index(f'href="{link}"') < html.index('href="/docs/sub/deep.pdf"')
        assert "a.pdf" not in html  # the folder above is not listed here
        headers = response.headers
        assert headers["content-security-policy"].startswith("default-src 'none'")
        assert headers["x-frame-options"] == "DENY" and headers["cache-control"] == "no-cache"
        assert "x-robots-tag" not in headers  # as its document: listed

        deeper = await client.get(link)
        assert deeper.status_code == 200
        assert '<a href="/docs/sub/">← Up one folder</a> sub/más y más#1/</p>' in deeper.text
        assert f'<a href="{link}x.pdf">x.pdf</a>' in deeper.text
        file = await client.get(f"{link}x.pdf")
        assert file.content == PDF
        assert file.headers["content-disposition"] == 'inline; filename="x.pdf"'

        empty = await client.get("/docs/sub/empty/")
        assert empty.status_code == 200 and "This folder is empty." in empty.text
        assert '<a href="/docs/sub/">← Up one folder</a> sub/empty/</p>' in empty.text
        # A listing is a page: only the one whole file above was counted
        assert deps.counters.snapshot() == {"docs-d0c5": 1}

    async def test_head(self, client):
        response = await client.head("/docs/sub/")
        assert response.status_code == 200 and response.content == b""
        assert response.headers["content-type"].startswith("text/html")

    async def test_in_spanish(self, client, deps):
        deps.source.reconfigure(make_config(site={"language": "es"}))
        assert '<span class="meta">Carpeta</span>' in (await client.get("/docs/")).text
        assert "← Subir una carpeta</a> sub/" in (await client.get("/docs/sub/")).text

    async def test_names_are_escaped(self, client, paths):
        (paths.routes_dir / "docs-d0c5" / "files" / "sub" / "<i>").mkdir()
        (paths.routes_dir / "docs-d0c5" / "files" / "sub" / "<i>" / "a&b").mkdir()
        html = (await client.get("/docs/sub/")).text
        assert '<a href="/docs/sub/%3Ci%3E/">&lt;i&gt;/</a>' in html and "<i>" not in html
        inside = (await client.get("/docs/sub/%3Ci%3E/")).text
        assert "sub/&lt;i&gt;/</p>" in inside and "<i>" not in inside
        assert '<a href="/docs/sub/%3Ci%3E/a&amp;b/">a&amp;b/</a>' in inside

    @pytest.mark.parametrize(
        "path",
        [
            "/docs/sub",  # without its slash
            "/docs/sub//",
            "/docs/nope/",
            "/docs/a.pdf/",
            "/docs/sub/deep.pdf/",
            "/docs/.git/",
            "/docs/sub/..%2f",
            "/docs/sub/%2e%2e/",
            "/docs/%2e%2e/docs/sub/",
            "/docs/sub/%00/",
            "/docs/sub%00/",
            "/docs/out/",
            "/docs/own/",
            "/plain/sub/",  # its document has no listing
        ],
    )
    async def test_not_found(self, client, deps, paths, tmp_path, path):
        docs = paths.routes_dir / "docs-d0c5"
        (docs / "files" / ".git").mkdir()
        (docs / "files" / "out").symlink_to(tmp_path)
        (docs / "files" / "own").symlink_to(docs)
        (paths.routes_dir / "plain-p1a2" / "files" / "sub").mkdir()
        response = await client.get(path)
        assert response.status_code == 404 and response.text == "Not found\n"
        assert response.headers["cache-control"] == "no-store"
        assert deps.counters.snapshot() == {}

    async def test_other_methods(self, client):
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            assert (await client.request(method, "/docs/sub/")).status_code == 405, method


def test_human_size():
    from pdftunnel.web.pages import human_size

    assert human_size(0) == "0 B"
    assert human_size(999) == "999 B"
    assert human_size(2048) == "2.0 KB"
    assert human_size(5 * 1024 * 1024) == "5.0 MB"
    assert human_size(3 * 1024**3) == "3.0 GB"
    assert human_size(3000 * 1024**3) == "3000.0 GB"
