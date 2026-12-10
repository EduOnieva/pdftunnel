import re
from html.parser import HTMLParser
from typing import Any

import pytest
import yaml

from tests.conftest import HOST, OTHER, PDF, write_document
from tests.web.conftest import make_config

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def set_route(paths, doc_id: str, **changes) -> None:
    file = paths.routes_dir / doc_id / "route.yaml"
    data = yaml.safe_load(file.read_text())
    data.update(changes)
    file.write_text(yaml.safe_dump(data, allow_unicode=True))


def write_pages(paths, pages: dict[str, Any]) -> None:
    paths.site_dir.mkdir(exist_ok=True)
    paths.pages_file.write_text(yaml.safe_dump(pages, allow_unicode=True))


@pytest.fixture
def site(paths, deps):
    """A list page for docs.example.com; the document at / moves to /catalogue."""
    set_route(paths, "catalogue-k3f9", path="/catalogue", created="2026-12-01T10:00:00Z")
    set_route(paths, "download-a1b2", title="Download", created="2026-12-03T10:00:00Z")
    write_pages(paths, {HOST: {"title": "Free guides", "intro": "Keep them."}})
    deps.source.reconfigure()
    return paths


def reload(deps, paths, pages: dict[str, Any] | None = None) -> None:
    if pages is not None:
        write_pages(paths, pages)
    deps.source.reconfigure()


class Links(HTMLParser):
    """Every address the page names, by tag and attribute."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[tuple[str, dict[str, str | None]]] = []
        self.scripts = 0

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.scripts += 1
        self.found.append((tag, dict(attrs)))


def parse(html: str) -> Links:
    links = Links()
    links.feed(html)
    return links


def card_titles(html: str) -> list[str]:
    return re.findall(r'<a class="open" href="[^"]*">([^<]*)</a>', html)


async def test_the_page(client, site):
    response = await client.get("/")
    assert response.status_code == 200
    html = response.text
    assert '<html lang="en">' in html and "<title>Free guides</title>" in html
    assert "<h1>Free guides</h1>" in html and '<p class="intro">Keep them.</p>' in html
    headers = response.headers
    assert headers["content-type"].startswith("text/html")
    assert headers["cache-control"] == "no-cache"
    # Styles, pictures and fonts from this host name; nothing else, and nothing from elsewhere
    assert headers["content-security-policy"] == (
        "default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "font-src 'self'"
    )
    assert headers["x-frame-options"] == "DENY"
    assert "x-robots-tag" not in headers and 'name="robots"' not in html
    assert (await client.head("/")).status_code == 200


async def test_which_documents_are_on_it(client, site, paths, deps):
    write_document(paths, "broken-b4d1", f"host: {HOST}\npath: nope\nfile: a.pdf\nlisted: true\n")
    set_route(paths, "off-0ff1", listed=True)
    set_route(paths, "missing-m1ss", listed=True)
    set_route(paths, "other-0th3", listed=True)
    write_document(
        paths,
        "nolist-n0l1",
        {"host": HOST, "path": "/n/", "dir": "files", "listed": True},
        {"files/a.pdf": PDF},
    )
    reload(deps, paths)
    titles = card_titles((await client.get("/")).text)
    # listed, switched on, not broken, file there; a folder only with a listing
    assert sorted(titles) == ["Catálogo 2026.pdf", "Documents", "Download"]


async def test_another_host_names_documents_never_appear(client, site, paths, deps):
    write_pages(paths, {HOST: {"title": "A"}, OTHER: {"title": "B"}})
    set_route(paths, "other-0th3", path="/x", listed=True, title="Other host")
    reload(deps, paths)
    assert "Other host" not in (await client.get("/")).text
    other = await client.get("/", headers={"Host": OTHER})
    assert card_titles(other.text) == ["Other host"]


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        # Documents is a folder without `created`: the oldest
        ("newest", ["Download", "Catálogo 2026.pdf", "Documents"]),
        ("oldest", ["Documents", "Catálogo 2026.pdf", "Download"]),
        ("title", ["Catálogo 2026.pdf", "Documents", "Download"]),
    ],
)
async def test_the_three_orders(client, site, paths, deps, order, expected):
    reload(deps, paths, {HOST: {"title": "T", "order": order}})
    assert card_titles((await client.get("/")).text) == expected


ORDERS = {
    # As test_the_three_orders: Documents is a folder without `created`, the oldest
    "newest": ["Download", "Catálogo 2026.pdf", "Documents"],
    "oldest": ["Documents", "Catálogo 2026.pdf", "Download"],
    "title": ["Catálogo 2026.pdf", "Documents", "Download"],
}
IDS = {"Download": "download-a1b2", "Catálogo 2026.pdf": "catalogue-k3f9", "Documents": "docs-d0c5"}
PINNED_MARK = '<span class="badge">Pinned</span>'


@pytest.mark.parametrize("order", list(ORDERS))
async def test_without_a_pin_the_order_is_the_pages_and_no_card_has_the_mark(
    client, site, paths, deps, order
):
    reload(deps, paths, {HOST: {"title": "T", "order": order}})
    html = (await client.get("/")).text
    assert card_titles(html) == ORDERS[order] and "Pinned" not in html


@pytest.mark.parametrize("order", list(ORDERS))
@pytest.mark.parametrize("pinned", list(IDS))
async def test_one_pinned_card_comes_first_then_the_pages_order(
    client, site, paths, deps, order, pinned
):
    set_route(paths, IDS[pinned], pinned="2026-12-06T19:00:00Z")
    reload(deps, paths, {HOST: {"title": "T", "order": order}})
    html = (await client.get("/")).text
    assert card_titles(html) == [pinned] + [title for title in ORDERS[order] if title != pinned]
    assert html.count(PINNED_MARK) == 1
    # The mark stands in the pinned card, after its title
    assert f">{pinned}</a>{PINNED_MARK}" in html


@pytest.mark.parametrize("order", list(ORDERS))
async def test_three_pinned_cards_stand_in_pin_order_whatever_the_pages_order(
    client, site, paths, deps, order
):
    set_route(paths, "catalogue-k3f9", pinned="2026-12-06T19:00:02Z")  # pinned last: on top
    set_route(paths, "docs-d0c5", pinned="2026-12-06T19:00:01Z")
    set_route(paths, "download-a1b2", pinned="2026-12-06T19:00:00Z")
    reload(deps, paths, {HOST: {"title": "T", "order": order}})
    html = (await client.get("/")).text
    assert card_titles(html) == ["Catálogo 2026.pdf", "Documents", "Download"]
    assert html.count(PINNED_MARK) == 3


async def test_two_pinned_cards_the_one_pinned_last_on_top(client, site, paths, deps):
    set_route(paths, "download-a1b2", pinned="2026-12-01T08:00:00Z")
    set_route(paths, "docs-d0c5", pinned="2026-12-05T08:00:00Z")
    reload(deps, paths)
    assert card_titles((await client.get("/")).text) == [
        "Documents",
        "Download",
        "Catálogo 2026.pdf",
    ]
    # Unpinned and pinned again, the other one is on top
    set_route(paths, "download-a1b2", pinned="2026-12-06T08:00:00Z")
    reload(deps, paths)
    assert card_titles((await client.get("/")).text)[:2] == ["Download", "Documents"]


async def test_two_pins_of_the_same_second_follow_each_other_by_title(client, site, paths, deps):
    for doc_id in ("download-a1b2", "docs-d0c5"):
        set_route(paths, doc_id, pinned="2026-12-06T19:00:00Z")
    reload(deps, paths)
    assert card_titles((await client.get("/")).text)[:2] == ["Documents", "Download"]


@pytest.mark.parametrize("change", [{"listed": False}, {"enabled": False}])
async def test_a_pinned_document_that_is_unlisted_or_switched_off_is_not_on_the_page(
    client, site, paths, deps, change
):
    set_route(paths, "download-a1b2", pinned="2026-12-06T19:00:00Z", **change)
    reload(deps, paths)
    html = (await client.get("/")).text
    assert card_titles(html) == ["Catálogo 2026.pdf", "Documents"] and "Pinned" not in html


async def test_another_host_names_pins_never_matter(client, site, paths, deps):
    write_pages(paths, {HOST: {"title": "A"}, OTHER: {"title": "B"}})
    set_route(
        paths, "other-0th3", path="/x", listed=True, title="Other", pinned="2026-12-06T19:00:00Z"
    )
    reload(deps, paths)
    html = (await client.get("/")).text
    assert card_titles(html) == ORDERS["newest"] and "Pinned" not in html
    other = (await client.get("/", headers={"Host": OTHER})).text
    assert card_titles(other) == ["Other"] and other.count(PINNED_MARK) == 1


async def test_a_file_made_by_hand_may_pin_more_than_three(client, site, paths, deps):
    """The limit is the panel's rule: the page shows every pinned card first."""
    write_document(
        paths,
        "fourth-4444",
        {"host": HOST, "path": "/fourth", "file": "a.pdf", "listed": True, "title": "Fourth"},
        {"a.pdf": PDF},
    )
    for second, doc_id in enumerate(
        ("fourth-4444", "download-a1b2", "docs-d0c5", "catalogue-k3f9")
    ):
        set_route(paths, doc_id, pinned=f"2026-12-06T19:00:0{second}Z")
    reload(deps, paths)
    html = (await client.get("/")).text
    assert card_titles(html) == ["Catálogo 2026.pdf", "Documents", "Download", "Fourth"]
    assert html.count(PINNED_MARK) == 4


async def test_the_mark_is_in_the_pages_language(client, site, paths, deps):
    set_route(paths, "download-a1b2", pinned="2026-12-06T19:00:00Z")
    reload(deps, paths, {HOST: {"title": "T", "language": "es"}})
    html = (await client.get("/")).text
    assert '<span class="badge">Fijado</span>' in html and "Pinned" not in html


async def test_ties_follow_each_other_by_title_then_id(client, site, paths, deps):
    for doc_id, title in (
        ("zz-same-0001", "beta"),
        ("aa-same-0002", "Alpha"),
        ("bb-same-0003", "beta"),
    ):
        write_document(
            paths,
            doc_id,
            {"host": HOST, "path": f"/{doc_id}", "file": "a.pdf", "listed": True, "title": title},
            {"a.pdf": PDF},
        )
    for name in ("catalogue-k3f9", "download-a1b2", "docs-d0c5"):
        set_route(paths, name, listed=False)
    reload(deps, paths, {HOST: {"title": "T", "order": "newest"}})
    html = (await client.get("/")).text
    assert re.findall(r'href="/([a-z]{2}-same-\d{4})"', html) == [
        "aa-same-0002",
        "bb-same-0003",
        "zz-same-0001",
    ]


async def test_a_card_with_and_without_description_and_video(client, site, paths, deps):
    set_route(
        paths,
        "download-a1b2",
        description="Valid until June.",
        video="https://video.example/watch/abc",
    )
    reload(deps, paths)
    html = (await client.get("/")).text
    assert "<p>Valid until June.</p>" in html
    assert (
        '<a class="video" href="https://video.example/watch/abc" target="_blank" '
        'rel="noopener noreferrer" aria-label="Video: Download">Video' in html
    )
    assert html.count('class="video"') == 1  # only the card that has one


async def test_the_card_link_and_the_links_of_other_sites(client, site, paths, deps):
    reload(
        deps,
        paths,
        {
            HOST: {
                "title": "T",
                "links": [
                    {"name": "Social", "url": "https://social.example/me", "text": "Follow me"},
                    {"name": "Video", "url": "https://video.example/@me"},
                ],
                "footer": "(c) Example",
            }
        },
    )
    page = parse((await client.get("/")).text)
    anchors = [attrs for tag, attrs in page.found if tag == "a"]
    for attrs in anchors:
        href = attrs["href"] or ""
        if href.startswith("https://"):
            assert attrs.get("target") == "_blank" and attrs.get("rel") == "noopener noreferrer"
        else:
            assert "target" not in attrs, href
    html = (await client.get("/")).text
    assert 'class="button primary" href="https://social.example/me"' in html
    assert "<span>Follow me</span>" in html and "<span>Video</span>" in html
    assert ">Social</a>" in html and "<p>(c) Example</p>" in html


async def test_card_addresses_are_percent_encoded(client, site, paths, deps):
    set_route(paths, "download-a1b2", path="/precios 2027/catálogo")
    reload(deps, paths)
    html = (await client.get("/")).text
    assert 'href="/precios%202027/cat%C3%A1logo"' in html
    assert (await client.get("/precios%202027/cat%C3%A1logo")).status_code == 200


async def test_the_access_mark(client, site, paths, deps):
    set_route(paths, "private-pr1v", listed=True)
    reload(deps, paths)
    assert '<span class="badge">login</span>' in (await client.get("/")).text


async def test_the_empty_page_and_its_labels(client, site, paths, deps):
    for name in ("catalogue-k3f9", "download-a1b2", "docs-d0c5"):
        set_route(paths, name, listed=False)
    reload(deps, paths)
    assert '<p class="empty">Nothing published yet.</p>' in (await client.get("/")).text
    reload(deps, paths, {HOST: {"title": "T", "language": "es"}})
    html = (await client.get("/")).text
    assert '<html lang="es">' in html and "Aún no hay nada publicado." in html
    reload(deps, paths, {HOST: {"title": "T", "labels": {"empty": "Soon."}}})
    assert '<p class="empty">Soon.</p>' in (await client.get("/")).text


async def test_the_page_language_defaults_to_the_site(client, site, paths, deps):
    deps.source.reconfigure(make_config(site={"language": "es"}))
    set_route(paths, "download-a1b2", video="https://video.example/x")
    deps.source.reconfigure()
    html = (await client.get("/")).text
    assert '<html lang="es">' in html and ">Vídeo<svg" in html


async def test_every_text_is_escaped(client, site, paths, deps):
    set_route(paths, "download-a1b2", title="<script>alert(1)</script>", description="a & <b>")
    reload(
        deps,
        paths,
        {HOST: {"title": "<b>Guides</b>", "intro": '"quoted" <i>', "footer": "<script>x"}},
    )
    html = (await client.get("/")).text
    assert "<script>" not in html and "<b>" not in html and "<i>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "a &amp; &lt;b&gt;" in html
    assert "&#34;quoted&#34;" in html


async def test_search_engines_both_ways(client, site, paths, deps):
    reload(deps, paths, {HOST: {"title": "T", "search_engines": False}})
    response = await client.get("/")
    assert response.headers["x-robots-tag"] == "noindex"
    assert '<meta name="robots" content="noindex">' in response.text


@pytest.mark.parametrize(
    ("theme", "scheme", "media"),
    [("auto", "light dark", True), ("light", "light", False), ("dark", "dark", False)],
)
async def test_themes(client, site, paths, deps, theme, scheme, media):
    reload(deps, paths, {HOST: {"title": "T", "theme": theme}})
    html = (await client.get("/")).text
    assert f'<meta name="color-scheme" content="{scheme}">' in html
    assert ("@media (prefers-color-scheme:dark)" in html) is media
    style = re.search(r"<style>(.*?)</style>", html, re.S)
    assert style is not None
    assert f"color-scheme:{'dark' if theme == 'dark' else 'light'}" in style.group(1)


async def test_the_derived_colours_with_a_pale_accent(client, site, paths, deps):
    reload(deps, paths, {HOST: {"title": "T", "colors": {"accent": "#ffeb3b"}}})
    style = re.search(r"<style>(.*?)</style>", (await client.get("/")).text, re.S)
    assert style is not None
    light, dark = style.group(1).split("@media")
    assert "--accent:#FFEB3B;--accent-text:#15171C;--ink:#FFEB3B" in light
    assert "--accent:#FFEB3B;--accent-text:#15171C;--ink:#FFF493" in dark


async def test_a_document_at_the_root_wins(client, site, paths, deps):
    set_route(paths, "catalogue-k3f9", path="/")
    reload(deps, paths)
    assert (await client.get("/")).headers["content-type"] == "application/pdf"


async def test_a_folder_at_the_root_wins_only_with_a_listing(client, site, paths, deps):
    set_route(paths, "plain-p1a2", path="/")
    reload(deps, paths)
    assert "<h1>Free guides</h1>" in (await client.get("/")).text
    set_route(paths, "plain-p1a2", path="/", listing=True)
    reload(deps, paths)
    assert "Free guides" not in (await client.get("/")).text


async def test_a_host_name_without_a_block_has_no_page(client, site):
    response = await client.get("/", headers={"Host": OTHER})
    assert response.headers["content-type"] == "application/pdf"  # its document at /
    assert (await client.get("/nope")).status_code == 404


async def test_the_head(client, site, paths, deps):
    paths.site_dir.joinpath("logo.png").write_bytes(PNG)
    paths.site_dir.joinpath("preview.png").write_bytes(PNG)
    reload(deps, paths, {HOST: {"title": "T", "logo": "logo.png", "image": "preview.png"}})
    html = (await client.get("/")).text
    assert f'<link rel="canonical" href="https://{HOST}/">' in html
    assert f'<meta property="og:url" content="https://{HOST}/">' in html
    assert f'content="https://{HOST}/_pdftunnel/site/preview.png"' in html
    assert '<meta name="twitter:card" content="summary_large_image">' in html
    assert '<link rel="icon" href="/_pdftunnel/site/logo.png">' in html
    assert '<meta name="description" content="T">' in html  # no intro: the title
    reload(deps, paths, {HOST: {"title": "T", "intro": "I"}})
    html = (await client.get("/")).text
    assert '<meta name="twitter:card" content="summary">' in html and "og:image" not in html
    assert '<meta name="description" content="I">' in html
    reload(deps, paths, {HOST: {"title": "T", "intro": "I", "description": "D"}})
    assert '<meta property="og:description" content="D">' in (await client.get("/")).text


DARK_SOURCE = '<source srcset="/_pdftunnel/site/{}" media="(prefers-color-scheme: dark)">'


def dark_pages(theme: str) -> dict[str, Any]:
    link = {"name": "S", "url": "https://social.example/me", "icon": "icon.svg"}
    link["icon_dark"] = "icon-dark.svg"
    block = {"title": "T", "theme": theme, "logo": "logo.png", "logo_dark": "logo-dark.png"}
    return {HOST: {**block, "links": [link]}}


class TestThePicturesOfTheDarkLook:
    @pytest.fixture
    def pictures(self, site, paths):
        for name in ("logo.png", "logo-dark.png"):
            paths.site_dir.joinpath(name).write_bytes(PNG)
        for name in ("icon.svg", "icon-dark.svg"):
            paths.site_dir.joinpath(name).write_bytes(SVG)
        return paths

    async def test_auto_leaves_the_choice_to_the_browser(self, client, pictures, deps):
        reload(deps, pictures, dark_pages("auto"))
        html = (await client.get("/")).text
        assert (
            f"<picture>{DARK_SOURCE.format('logo-dark.png')}"
            '<img class="logo" src="/_pdftunnel/site/logo.png" alt=""></picture>'
        ) in html
        assert (
            f"<picture>{DARK_SOURCE.format('icon-dark.svg')}"
            '<img src="/_pdftunnel/site/icon.svg" alt="" width="24" height="24"></picture>'
        ) in html
        # The tab's icon stays the logo: browsers do not agree on a second one
        assert '<link rel="icon" href="/_pdftunnel/site/logo.png">' in html
        assert html.count('rel="icon"') == 1

    async def test_light_names_only_the_light_pictures(self, client, pictures, deps):
        reload(deps, pictures, dark_pages("light"))
        html = (await client.get("/")).text
        assert "<picture" not in html and "-dark." not in html
        assert '<img class="logo" src="/_pdftunnel/site/logo.png" alt="">' in html
        assert '<img src="/_pdftunnel/site/icon.svg" alt="" width="24" height="24">' in html

    async def test_dark_names_only_the_dark_pictures(self, client, pictures, deps):
        reload(deps, pictures, dark_pages("dark"))
        html = (await client.get("/")).text
        assert "<picture" not in html and "icon.svg" not in html
        assert '<img class="logo" src="/_pdftunnel/site/logo-dark.png" alt="">' in html
        assert '<img src="/_pdftunnel/site/icon-dark.svg" alt="" width="24" height="24">' in html
        assert '<link rel="icon" href="/_pdftunnel/site/logo.png">' in html

    @pytest.mark.parametrize("theme", ["auto", "dark"])
    async def test_a_dark_picture_that_is_not_there_falls_back(self, client, pictures, deps, theme):
        pictures.site_dir.joinpath("logo-dark.png").unlink()
        pictures.site_dir.joinpath("icon-dark.svg").unlink()
        reload(deps, pictures, dark_pages(theme))
        html = (await client.get("/")).text
        assert "<picture" not in html and "-dark." not in html
        assert '<img class="logo" src="/_pdftunnel/site/logo.png" alt="">' in html
        assert '<img src="/_pdftunnel/site/icon.svg" alt="" width="24" height="24">' in html
        # It arrives later: on the page at the next visit, with no change to pages.yaml
        pictures.site_dir.joinpath("logo-dark.png").write_bytes(PNG)
        assert "logo-dark.png" in (await client.get("/")).text

    async def test_without_the_light_one_auto_shows_no_picture(self, client, pictures, deps):
        """The light picture is what a browser without a dark look shows: a page cannot name
        the dark one alone. With `theme: dark` there is no such browser to think of."""
        pictures.site_dir.joinpath("logo.png").unlink()
        pictures.site_dir.joinpath("icon.svg").unlink()
        reload(deps, pictures, dark_pages("auto"))
        html = (await client.get("/")).text
        assert "<img" not in html and "<source" not in html and 'rel="icon"' not in html
        reload(deps, pictures, dark_pages("dark"))
        html = (await client.get("/")).text
        assert '<img class="logo" src="/_pdftunnel/site/logo-dark.png" alt="">' in html

    async def test_the_same_file_for_both_looks_is_one_picture(self, client, pictures, deps):
        pages = dark_pages("auto")
        pages[HOST]["logo_dark"] = "logo.png"
        reload(deps, pictures, pages)
        html = (await client.get("/")).text
        assert '<img class="logo" src="/_pdftunnel/site/logo.png" alt="">' in html
        assert html.count("<picture>") == 1  # the icon's

    async def test_a_link_out_of_site_is_no_dark_picture(self, client, pictures, deps, tmp_path):
        (tmp_path / "outside.png").write_bytes(PNG)
        pictures.site_dir.joinpath("logo-dark.png").unlink()
        pictures.site_dir.joinpath("logo-dark.png").symlink_to(tmp_path / "outside.png")
        reload(deps, pictures, dark_pages("auto"))
        assert "logo-dark.png" not in (await client.get("/")).text

    async def test_every_address_stays_on_this_host(self, client, pictures, deps):
        reload(deps, pictures, dark_pages("auto"))
        page = parse((await client.get("/")).text)
        sources = [attrs["srcset"] for tag, attrs in page.found if tag == "source"]
        assert sources == ["/_pdftunnel/site/logo-dark.png", "/_pdftunnel/site/icon-dark.svg"]
        assert page.scripts == 0


async def test_no_script_and_no_other_origin(client, site, paths, deps, tmp_path):
    paths.site_dir.joinpath("logo.png").write_bytes(PNG)
    paths.site_dir.joinpath("icon.svg").write_bytes(SVG)
    set_route(paths, "download-a1b2", video="https://video.example/x")
    deps.custom_css = str(tmp_path / "custom.css")
    links = [{"name": "S", "url": "https://social.example/me", "icon": "icon.svg"}]
    reload(deps, paths, {HOST: {"title": "T", "logo": "logo.png", "links": links}})
    page = parse((await client.get("/")).text)
    assert page.scripts == 0
    configured = {"https://social.example/me", "https://video.example/x"}
    for tag, attrs in page.found:
        for name in ("src", "href"):
            value = attrs.get(name)
            if value is None:
                continue
            if tag == "a" and value in configured:
                continue
            assert value.startswith(("/", f"https://{HOST}/")), (tag, name, value)
    assert "/_pdftunnel/custom.css" in str(page.found)


class TestFonts:
    """A font of `site/`, for the owner's stylesheet."""

    async def test_served_with_its_headers(self, client, site, paths):
        paths.site_dir.joinpath("round.woff2").write_bytes(b"wOF2 font")
        response = await client.get("/_pdftunnel/site/round.woff2")
        assert response.status_code == 200 and response.content == b"wOF2 font"
        headers = response.headers
        assert headers["content-type"] == "font/woff2"
        assert headers["cache-control"] == "public, max-age=300"
        assert headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in headers["content-security-policy"]
        again = await client.get(
            "/_pdftunnel/site/round.woff2", headers={"If-None-Match": headers["etag"]}
        )
        assert again.status_code == 304
        assert (await client.head("/_pdftunnel/site/round.woff2")).content == b""
        other = await client.get(
            "/_pdftunnel/site/round.woff2", headers={"Host": "nope.example.net"}
        )
        assert other.status_code == 200  # as a picture: under any host name

    async def test_only_woff2(self, client, site, paths):
        for name in ("old.woff", "old.ttf", "old.otf", "font.css", "custom.css"):
            paths.site_dir.joinpath(name).write_bytes(b"x")
            assert (await client.get(f"/_pdftunnel/site/{name}")).status_code == 404, name

    async def test_hostile_names(self, client, site, paths, tmp_path):
        paths.site_dir.joinpath("round.woff2").write_bytes(b"wOF2")
        paths.site_dir.joinpath("logo.png").write_bytes(PNG)
        (tmp_path / "outside.woff2").write_bytes(b"wOF2")
        paths.site_dir.joinpath("escape.woff2").symlink_to(tmp_path / "outside.woff2")
        paths.site_dir.joinpath("to-pages.woff2").symlink_to(paths.pages_file)
        paths.site_dir.joinpath("to-picture.woff2").symlink_to(paths.site_dir / "logo.png")
        paths.site_dir.joinpath("to-font.png").symlink_to(paths.site_dir / "round.woff2")
        for address in (
            "/_pdftunnel/site/escape.woff2",
            "/_pdftunnel/site/to-pages.woff2",
            "/_pdftunnel/site/to-picture.woff2",
            "/_pdftunnel/site/to-font.png",
            "/_pdftunnel/site/round.woff2%00",
            "/_pdftunnel/site/..%2Fround.woff2",
            "/_pdftunnel/site/.round.woff2",
            "/_pdftunnel/site/sub/round.woff2",
        ):
            response = await client.get(address)
            assert response.status_code == 404, address
            assert b"wOF2" not in response.content and b"title" not in response.content

    async def test_the_listings_allow_it_too(self, client):
        """The owner's stylesheet lands on the folder listings as well."""
        headers = (await client.get("/docs/")).headers
        assert headers["content-security-policy"].endswith("font-src 'self'")


class TestPictures:
    async def test_served_with_their_headers(self, client, site, paths):
        paths.site_dir.joinpath("logo.png").write_bytes(PNG)
        paths.site_dir.joinpath("icon.SVG").write_bytes(SVG)
        response = await client.get("/_pdftunnel/site/logo.png")
        assert response.status_code == 200 and response.content == PNG
        headers = response.headers
        assert headers["content-type"] == "image/png"
        assert headers["cache-control"] == "public, max-age=300"
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["content-security-policy"] == (
            "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        )
        again = await client.get(
            "/_pdftunnel/site/logo.png", headers={"If-None-Match": headers["etag"]}
        )
        assert again.status_code == 304
        svg = await client.get("/_pdftunnel/site/icon.SVG", headers={"Host": "nope.example.net"})
        assert svg.status_code == 200 and svg.headers["content-type"] == "image/svg+xml"
        assert "sandbox" in svg.headers["content-security-policy"]
        assert (await client.head("/_pdftunnel/site/logo.png")).content == b""

    async def test_no_cache_with_max_age_zero(self, client, site, paths, deps):
        paths.site_dir.joinpath("logo.png").write_bytes(PNG)
        deps.source.reconfigure(make_config(cache={"max_age": 0}))
        response = await client.get("/_pdftunnel/site/logo.png")
        assert response.headers["cache-control"] == "no-cache"

    async def test_not_counted(self, client, site, paths, deps):
        paths.site_dir.joinpath("logo.png").write_bytes(PNG)
        await client.get("/_pdftunnel/site/logo.png")
        await client.get("/")
        assert deps.counters.snapshot() == {}

    @pytest.mark.parametrize(
        "path",
        [
            "/_pdftunnel/site/pages.yaml",
            "/_pdftunnel/site/logo.gif",
            "/_pdftunnel/site/.hidden.png",
            "/_pdftunnel/site/missing.png",
            "/_pdftunnel/site/folder.png",
            "/_pdftunnel/site/escape.png",
            "/_pdftunnel/site/to-pages.png",  # a link inside site/ that leads to pages.yaml
            "/_pdftunnel/site/to-hidden.png",
            "/_pdftunnel/site/../config.yaml",
            "/_pdftunnel/site/%2e%2e/config.yaml",
            "/_pdftunnel/site/..%2Fconfig.yaml",
            "/_pdftunnel/site/sub/a.png",
            "/_pdftunnel/site/logo.png%00",
            "/_pdftunnel/site/",
            "/_pdftunnel/site",
        ],
    )
    async def test_refused(self, client, site, paths, tmp_path, path):
        paths.site_dir.joinpath("logo.gif").write_bytes(b"GIF89a")
        paths.site_dir.joinpath(".hidden.png").write_bytes(PNG)
        paths.site_dir.joinpath("folder.png").mkdir()
        (paths.site_dir / "sub").mkdir()
        paths.site_dir.joinpath("sub", "a.png").write_bytes(PNG)
        outside = tmp_path / "outside.png"
        outside.write_bytes(PNG)
        paths.site_dir.joinpath("escape.png").symlink_to(outside)
        paths.site_dir.joinpath("to-pages.png").symlink_to(paths.pages_file)
        paths.site_dir.joinpath("to-hidden.png").symlink_to(paths.site_dir / ".hidden.png")
        response = await client.get(path)
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"

    async def test_a_link_that_leads_to_pages_yaml_is_no_picture(self, client, site, paths, deps):
        """It was served, as application/yaml: the page's settings under a picture's name."""
        paths.site_dir.joinpath("logo.png").symlink_to(paths.pages_file)
        reload(deps, paths, {HOST: {"title": "T", "logo": "logo.png"}})
        assert "logo.png" not in (await client.get("/")).text  # left out of the page
        assert (await client.get("/_pdftunnel/site/logo.png")).status_code == 404

    async def test_a_picture_gone_between_the_check_and_the_answer(
        self, client, site, paths, monkeypatch
    ):
        monkeypatch.setattr(
            "pdftunnel.web.pages.site_picture", lambda site_dir, name: site_dir / "vanished.png"
        )
        response = await client.get("/_pdftunnel/site/logo.png")
        assert response.status_code == 404 and response.headers["cache-control"] == "no-store"

    async def test_a_link_inside_site_is_fine(self, client, site, paths):
        paths.site_dir.joinpath("real.png").write_bytes(PNG)
        paths.site_dir.joinpath("alias.png").symlink_to(paths.site_dir / "real.png")
        assert (await client.get("/_pdftunnel/site/alias.png")).status_code == 200

    async def test_a_named_picture_that_is_not_there_is_left_out(self, client, site, paths, deps):
        links = [{"name": "S", "url": "https://social.example/me", "icon": "icon.svg"}]
        reload(deps, paths, {HOST: {"title": "T", "logo": "logo.png", "links": links}})
        html = (await client.get("/")).text
        assert "logo.png" not in html and "icon.svg" not in html
        assert "<span>S</span>" in html  # the button, without its icon
        # A picture that arrives later is on the page at the next visit, with no reload
        paths.site_dir.joinpath("logo.png").write_bytes(PNG)
        paths.site_dir.joinpath("icon.svg").write_bytes(SVG)
        html = (await client.get("/")).text
        assert 'class="logo" src="/_pdftunnel/site/logo.png"' in html
        assert 'src="/_pdftunnel/site/icon.svg" alt="" width="24" height="24"' in html


async def test_the_page_stylesheet(client):
    css = await client.get("/_pdftunnel/page.css")
    assert css.status_code == 200 and css.headers["cache-control"] == "no-cache"
    assert css.headers["content-type"].startswith("text/css")
    again = await client.get("/_pdftunnel/page.css", headers={"If-None-Match": css.headers["etag"]})
    assert again.status_code == 304


async def test_the_page_stylesheet_has_no_gap_on_a_flex_box(client):
    css = (await client.get("/_pdftunnel/page.css")).text
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    for selector, body in rules:
        if "gap:" in body:
            assert "display:grid" in body, selector


async def test_the_status_api_names_the_pages(client, site, deps):
    deps.api_token = "t"
    body = (await client.get("/api/status", headers={"Authorization": "Bearer t"})).json()
    assert body["config"]["pages"] == [HOST]
