import shutil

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
