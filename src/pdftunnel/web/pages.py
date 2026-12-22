"""The HTML pages: the list page of a host name, folder listings, the stylesheets, and the
pictures and fonts of `site/`."""

import base64
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape

from pdftunnel.colors import looks
from pdftunnel.config.pages import PICTURE_NAME, Order, Page, Theme
from pdftunnel.config.schema import Config
from pdftunnel.i18n import words
from pdftunnel.serve import (
    PAGE_CSP,
    ListingMatch,
    RouteTable,
    media_type_for,
    page_cache_control,
    picture_response,
    site_file,
    site_picture,
    stylesheet_response,
)
from pdftunnel.store import Documents, Entry
from pdftunnel.web.services import WebDeps

TEMPLATES = Path(__file__).parent / "templates"
STATIC = Path(__file__).parent / "static"
ASSET_PREFIX = "/_pdftunnel"

_env = Environment(
    loader=FileSystemLoader(TEMPLATES),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"  # pragma: no cover - the loop returns at GB


def render(template: str, deps: WebDeps, cache: str, **context: Any) -> HTMLResponse:
    language = deps.source.config.site.language
    html = _env.get_template(template).render(
        language=language.value,
        words=words(language),
        asset_prefix=ASSET_PREFIX,
        custom_css=deps.custom_css is not None,
        version=deps.version,
        **context,
    )
    return HTMLResponse(
        html,
        headers={
            "content-security-policy": PAGE_CSP,
            "x-frame-options": "DENY",
            "cache-control": cache,
        },
    )


# What may stay as it is in an address on a page; everything else is percent-encoded, so a
# space or an accent never breaks the link, and a % or a ? in a file's name stays that file
_ADDRESS_SAFE = "/!$&'()*+,;=:@-._~"


def encoded_address(path: str) -> str:
    """An address as it is written into a page or copied: it stays one link in a chat."""
    return quote(path, safe=_ADDRESS_SAFE)


def listing_page(deps: WebDeps, match: ListingMatch) -> HTMLResponse:
    """The folders and the files of one folder of a folder document. Every address on the page
    is built from the address that was asked, so it leads back through the matching."""
    routes = deps.source.routes
    folders = [
        {"label": f"{folder.name}/", "href": encoded_address(f"{match.address}{folder.name}/")}
        for folder in routes.folders(match.root, match.directory)
    ]
    entries: list[dict[str, str]] = []
    for file in routes.listing(match.root, match.directory):
        try:
            stat = file.stat()
        except OSError:
            continue  # gone since it was listed
        entries.append(
            {
                "label": file.name,
                "href": encoded_address(f"{match.address}{file.name}"),
                "size": human_size(stat.st_size),
                "modified": datetime.fromtimestamp(stat.st_mtime, UTC).strftime("%Y-%m-%d"),
            }
        )
    return render(
        "listing.html",
        deps,
        page_cache_control(match.document),
        title=match.document.label,
        # Inside the document's folder: where this page is, and the way one folder up
        where="".join(f"{part}/" for part in match.inside),
        above=encoded_address(match.above) if match.above is not None else "",
        folders=folders,
        entries=entries,
    )


def card_entries(documents: Documents, routes: RouteTable, host: str, page: Page) -> list[Entry]:
    """The documents on a host name's list page: the pinned ones, the one pinned last on top,
    then the others in the page's order."""
    shown: list[Entry] = []
    for entry in documents.served:
        document = entry.document
        if document is None or document.host != host or not document.listed:
            continue
        # A card leads somewhere: a file that is there, or a folder with a listing to show
        if document.is_dir:
            if not document.listing or routes.folder_for(entry) is None:
                continue
        elif routes.file_for(entry) is None:
            continue
        shown.append(entry)

    def by_title(entry: Entry) -> tuple[str, str]:
        return (entry.document.label.casefold() if entry.document else "", entry.id)

    def by_time(entry: Entry) -> float:
        # A document that opened at a set time is new from that moment, not from its upload
        document = entry.document
        times = [t for t in (document.created, document.starts_on) if t] if document else []
        return max(times).timestamp() if times else float("-inf")  # none: the oldest

    shown.sort(key=by_title)  # also how documents that tie follow each other
    pinned = [entry for entry in shown if entry.document and entry.document.pinned]
    others = [entry for entry in shown if not (entry.document and entry.document.pinned)]
    if page.order is Order.NEWEST:
        others.sort(key=by_time, reverse=True)
    elif page.order is Order.OLDEST:
        others.sort(key=by_time)

    def pin_time(entry: Entry) -> float:
        moment = entry.document.pinned if entry.document else None
        return moment.timestamp() if moment else 0.0

    pinned.sort(key=pin_time, reverse=True)  # two pins of one second stay in title order
    return pinned + others


def _cards(documents: Documents, routes: RouteTable, host: str, page: Page) -> list[dict[str, Any]]:
    shown = card_entries(documents, routes, host, page)
    return [
        {
            "href": encoded_address(entry.document.path),
            "title": entry.document.label,
            "description": entry.document.description,
            "video": entry.document.video,
            "access": entry.document.access,
            "pinned": entry.document.pinned is not None,
        }
        for entry in shown
        if entry.document is not None
    ]


def _variables(page: Page) -> tuple[str, str]:
    """The page's colour variables, and its color-scheme."""
    light, dark = looks(page.colors.given(), page.colors_dark.given())
    if page.theme is Theme.LIGHT:
        return light.variables(), "light"
    if page.theme is Theme.DARK:
        return dark.variables(), "dark"
    return (
        f"{light.variables()}\n@media (prefers-color-scheme:dark){{{dark.variables()}}}",
        "light dark",
    )


def _data_address(path: Path) -> str:
    """A file as an address that carries it, or nothing when it cannot be read."""
    try:
        content = path.read_bytes()
    except OSError:
        return ""
    return f"data:{media_type_for(path)};base64,{base64.b64encode(content).decode('ascii')}"


# A file of site/ as a stylesheet names it: relative to custom.css, or with the whole path
_SITE_URL = re.compile(
    rf"""url\(\s*(?P<quote>["']?)(?:{ASSET_PREFIX}/)?site/(?P<name>{PICTURE_NAME.pattern})"""
    r"""(?P=quote)\s*\)"""
)


def _standalone_css(text: str, site_dir: Path) -> str:
    """A stylesheet made fit for a `<style>` block of a file that stands alone: the files of
    `site/` it names are carried inside it, and nothing in it ends the block."""

    def carried(found: re.Match[str]) -> str:
        path = site_file(site_dir, found["name"])
        address = _data_address(path) if path is not None else ""
        return f'url("{address}")' if address else found[0]

    # `<\/` is the same text to a stylesheet, and no end of the block to the page
    return _SITE_URL.sub(carried, text).replace("</", "<\\/")


def _read_css(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def list_page_html(
    config: Config,
    documents: Documents,
    routes: RouteTable,
    site_dir: Path,
    host: str,
    page: Page,
    *,
    custom_css: Path | None,
    standalone: bool = False,
) -> str:
    """A host name's list page. `standalone` is what `print-page` asks for: one file to open
    from a disk, with the stylesheets and the pictures inside it and whole addresses on the
    cards. Everything else is the page as it is served."""
    language = page.language or config.site.language
    texts = words(language)

    def picture(name: str | None) -> str:
        # Looked at for every visit: a picture that arrives later is on the next one
        return name if name and site_picture(site_dir, name) is not None else ""

    def site_url(name: str) -> str:
        if not standalone:
            return f"{ASSET_PREFIX}/site/{name}"
        path = site_picture(site_dir, name)
        return _data_address(path) if path is not None else ""

    def by_look(light_name: str | None, dark_name: str | None) -> dict[str, str]:
        """The picture the page names, and the one a browser takes in its place in the dark
        look. Only `auto` leaves that choice to the browser; a fixed theme names one."""
        light, dark = picture(light_name), picture(dark_name)
        if page.theme is Theme.DARK:
            return {"src": dark or light, "dark": ""}
        if page.theme is Theme.LIGHT or dark == light:
            return {"src": light, "dark": ""}
        # Without the light one there is no picture: it is what an old browser falls back to
        return {"src": light, "dark": dark if light else ""}

    variables, color_scheme = _variables(page)
    styles: list[str] | None = None
    if standalone:
        styles = [_read_css(STATIC / "page.css"), variables]
        if custom_css is not None:
            styles.append(_standalone_css(_read_css(custom_css), site_dir))
    return _env.get_template("page.html").render(
        language=language.value,
        words=texts,
        labels={
            "video": page.labels.video or texts["page.video"],
            "empty": page.labels.empty or texts["page.empty"],
        },
        page=page,
        host=host,
        description=page.description or page.intro or page.title,
        tab_icon=picture(page.logo),
        logo=by_look(page.logo, page.logo_dark),
        image=picture(page.image),
        links=[
            {
                "name": link.name,
                "url": link.url,
                "text": link.label,
                "icon": by_look(link.icon, link.icon_dark),
            }
            for link in page.links
        ],
        cards=_cards(documents, routes, host, page),
        variables=variables,
        color_scheme=color_scheme,
        asset_prefix=ASSET_PREFIX,
        custom_css=custom_css is not None,
        styles=styles,
        site_url=site_url,
        link_base=f"https://{host}" if standalone else "",
    )


def list_page(deps: WebDeps, host: str, page: Page) -> HTMLResponse:
    source = deps.source
    html = list_page_html(
        source.config,
        source.documents,
        source.routes,
        deps.site_dir,
        host,
        page,
        custom_css=Path(deps.custom_css) if deps.custom_css is not None else None,
    )
    headers = {
        "content-security-policy": PAGE_CSP,
        "x-frame-options": "DENY",
        "cache-control": "no-cache",
    }
    if not page.search_engines:
        headers["x-robots-tag"] = "noindex"
    return HTMLResponse(html, headers=headers)


def not_found() -> Response:
    return Response("Not found\n", status_code=404, media_type="text/plain; charset=utf-8")


def router(deps: WebDeps) -> APIRouter:
    api = APIRouter()

    @api.api_route(f"{ASSET_PREFIX}/app.css", methods=["GET", "HEAD"], include_in_schema=False)
    async def app_css(request: Request) -> Response:
        return stylesheet_response(STATIC / "app.css", request)

    @api.api_route(f"{ASSET_PREFIX}/page.css", methods=["GET", "HEAD"], include_in_schema=False)
    async def page_css(request: Request) -> Response:
        return stylesheet_response(STATIC / "page.css", request)

    @api.api_route(
        f"{ASSET_PREFIX}/site/{{name}}", methods=["GET", "HEAD"], include_in_schema=False
    )
    async def file_of_site(request: Request, name: str) -> Response:
        path = site_file(deps.site_dir, name)
        if path is None:
            return not_found()
        try:
            return picture_response(path, request, deps.source.config.cache.max_age)
        except OSError:
            return not_found()  # gone between the check and the answer

    @api.api_route(f"{ASSET_PREFIX}/custom.css", methods=["GET", "HEAD"], include_in_schema=False)
    async def custom_css(request: Request) -> Response:
        if deps.custom_css is None:
            return not_found()
        try:
            return stylesheet_response(Path(deps.custom_css), request)
        except OSError:
            return not_found()  # gone between the check and the answer

    return api
