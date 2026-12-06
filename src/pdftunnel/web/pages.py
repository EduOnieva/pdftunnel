"""The HTML pages: folder listings, and the stylesheets."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape

from pdftunnel.config.schema import Document
from pdftunnel.i18n import words
from pdftunnel.serve import PAGE_CSP, page_cache_control, stylesheet_response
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


def _entry(label: str, href: str, path: Path) -> dict[str, Any]:
    entry: dict[str, Any] = {"label": label, "href": href}
    if path.is_file():
        stat = path.stat()
        entry["size"] = human_size(stat.st_size)
        entry["modified"] = datetime.fromtimestamp(stat.st_mtime, UTC).strftime("%Y-%m-%d")
    return entry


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


def listing_page(deps: WebDeps, document: Document, directory: Path) -> HTMLResponse:
    entries = [
        _entry(file.name, f"{document.path}{file.name}", file)
        for file in deps.source.routes.listing(directory)
    ]
    return render(
        "listing.html", deps, page_cache_control(document), title=document.label, entries=entries
    )


def not_found() -> Response:
    return Response("Not found\n", status_code=404, media_type="text/plain; charset=utf-8")


def router(deps: WebDeps) -> APIRouter:
    api = APIRouter()

    @api.api_route(f"{ASSET_PREFIX}/app.css", methods=["GET", "HEAD"], include_in_schema=False)
    async def app_css(request: Request) -> Response:
        return stylesheet_response(STATIC / "app.css", request)

    @api.api_route(f"{ASSET_PREFIX}/custom.css", methods=["GET", "HEAD"], include_in_schema=False)
    async def custom_css(request: Request) -> Response:
        if deps.custom_css is None:
            return not_found()
        try:
            return stylesheet_response(Path(deps.custom_css), request)
        except FileNotFoundError:
            return not_found()  # removed between the check and the answer

    return api
