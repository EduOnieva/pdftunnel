"""The headers a published file, a stylesheet and every other answer go out with."""

import mimetypes
from email.utils import parsedate_to_datetime
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.types import Message, Receive, Scope, Send

from pdftunnel.config.schema import Document
from pdftunnel.serve.routes import FileMatch

# Browser-neutral defaults, so a file saved as .pdf on a system without a mime database is
# still shown inline
mimetypes.add_type("application/pdf", ".pdf")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("font/woff2", ".woff2")

SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
}
# Fonts like pictures: from this host name only, for the owner's stylesheet
PAGE_CSP = (
    "default-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'"
)
PICTURE_CSP = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
# Whatever has no Cache-Control of its own: "not found", 405, 416, an error. A shared cache
# must not keep a "not found" for an address that gets a document a moment later
NO_STORE = "no-store"
PRIVATE = "private, no-store"


def media_type_for(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream"


def cache_control(document: Document, max_age: int) -> str:
    # A file behind Cloudflare Access must never sit in a shared cache, where the next
    # visitor would get it without a login
    if document.access:
        return PRIVATE
    if max_age == 0:
        return "no-cache"
    return f"public, max-age={max_age}"


def page_cache_control(document: Document) -> str:
    """A folder listing: always revalidated; never stored when it is behind Access."""
    return PRIVATE if document.access else "no-cache"


def document_headers(document: Document) -> dict[str, str]:
    """Headers on every answer about a document. An unlisted one asks search engines to stay
    away; a listed one says nothing."""
    return {} if document.listed else {"x-robots-tag": "noindex"}


class WithHeaders(Response):
    """Sends `inner` with headers added to whatever it answers. Starlette's FileResponse builds
    its 416 (and the 400 of a malformed range) by itself, and those answers belong to the
    document as much as the file does."""

    def __init__(self, inner: Response, headers: dict[str, str]) -> None:
        super().__init__(status_code=inner.status_code)
        self._inner = inner
        self._extra = [
            (name.encode("latin-1"), value.encode("latin-1")) for name, value in headers.items()
        ]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers += [(name, value) for name, value in self._extra if name not in present]
                message = {**message, "headers": headers}
            await send(message)

        await self._inner(scope, receive, send_with_headers)
        if self.background is not None:
            await self.background()


def _not_modified(request: Request, etag: str, last_modified: str) -> bool:
    """Whether the browser's copy is current. Starlette only evaluates If-Range, so the
    revalidation Cloudflare and browsers do with If-None-Match is answered here."""
    if "range" in request.headers:
        return False
    if_none_match = request.headers.get("if-none-match")
    if if_none_match is not None:
        tags = {tag.strip().removeprefix("W/") for tag in if_none_match.split(",")}
        return "*" in tags or etag in tags
    if_modified_since = request.headers.get("if-modified-since")
    if if_modified_since is not None:
        try:
            return parsedate_to_datetime(if_modified_since) >= parsedate_to_datetime(last_modified)
        except (TypeError, ValueError):
            return False
    return False


def _conditional(response: Response, request: Request, cache: str) -> Response:
    etag = response.headers["etag"]
    last_modified = response.headers["last-modified"]
    if _not_modified(request, etag, last_modified):
        response = Response(status_code=304, headers={"etag": etag, "last-modified": last_modified})
    response.headers["cache-control"] = cache
    for name, value in SECURITY_HEADERS.items():
        response.headers[name] = value
    return response


def file_response(match: FileMatch, request: Request, max_age: int) -> Response:
    # With the stat result given, the ETag and Last-Modified headers exist before sending
    response = FileResponse(
        match.path,
        stat_result=match.path.stat(),
        media_type=media_type_for(match.path),
        filename=match.download_name,
        content_disposition_type=match.document.disposition.value,
    )
    answer = _conditional(response, request, cache_control(match.document, max_age))
    extra = document_headers(match.document)
    return WithHeaders(answer, extra) if extra else answer


def picture_response(path: Path, request: Request, max_age: int) -> Response:
    """A picture or a font of `site/`: cached like a document's file, and sandboxed, so an
    SVG opened on its own cannot run a script."""
    response = FileResponse(path, stat_result=path.stat(), media_type=media_type_for(path))
    cache = "no-cache" if max_age == 0 else f"public, max-age={max_age}"
    answer = _conditional(response, request, cache)
    answer.headers["content-security-policy"] = PICTURE_CSP
    return answer


def stylesheet_response(path: Path, request: Request) -> Response:
    """A stylesheet: revalidated at every use, so a new image never shows an old one, and
    answered 304 when the browser's copy is current."""
    response = FileResponse(path, stat_result=path.stat(), media_type="text/css")
    return _conditional(response, request, "no-cache")
