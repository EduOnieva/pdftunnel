"""The ASGI application: a few fixed URLs of its own, then every other address is looked up among
the documents of the request's host name."""

import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.responses import Response

from pdftunnel.access import HEADER, AccessDeniedError
from pdftunnel.serve import (
    PRIVATE,
    ListingMatch,
    WithHeaders,
    document_headers,
    file_response,
    request_host,
)
from pdftunnel.web import api, health, pages
from pdftunnel.web.middleware import HeadersAndAccessLog, request_line
from pdftunnel.web.services import WebDeps

log = logging.getLogger(__name__)


def create_app(deps: WebDeps) -> FastAPI:
    app = FastAPI(
        title="pdftunnel",
        version=deps.version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )
    app.include_router(health.router(deps))
    app.include_router(api.router(deps))
    app.include_router(pages.router(deps))

    @app.api_route("/{_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def serve(request: Request, _path: str) -> Response:
        source = deps.source
        # The path as the server decoded it, once. Not request.url.path: Starlette builds that
        # one again, without tabs and line breaks and with ?, # and \ encoded, so one document
        # would answer under several spellings
        url_path: str = request.scope["path"]
        host = request.headers.get("host")
        match = source.routes.match(host, url_path)
        if match is None:
            # A document at / wins; otherwise the host name's list page, when it has one
            page = source.page(request_host(host)) if url_path == "/" else None
            if page is not None:
                return pages.list_page(deps, request_host(host), page)
            return pages.not_found()
        document = match.document
        extra = document_headers(document)
        if document.access and not await _access_granted(request, deps):
            return Response(
                "Forbidden\n",
                status_code=403,
                media_type="text/plain; charset=utf-8",
                headers={"cache-control": PRIVATE, **extra},
            )
        if isinstance(match, ListingMatch):
            response = pages.listing_page(deps, document, match.directory)
            return WithHeaders(response, extra) if extra else response
        try:
            answer = file_response(match, request, source.config.cache.max_age)
        except OSError:
            # Gone between the match and the answer: "not found", like a file never there
            return pages.not_found()
        # One open is one request without a Range: a PDF viewer then fetches pieces
        if request.method == "GET" and "range" not in request.headers:
            deps.counters.hit(match.entry.id)
        return answer

    @app.exception_handler(404)
    async def no_route(_request: Request, _exc: Exception) -> Response:
        # What no route takes: a request target that is not a path, or a path with a line break
        # in the middle, where the router's pattern stops. FastAPI would answer in JSON; a
        # visitor gets the same "Not found" as for every other address
        return pages.not_found()

    app.add_middleware(HeadersAndAccessLog, rule=deps.address_rule)
    return app


async def _access_granted(request: Request, deps: WebDeps) -> bool:
    verifier = deps.source.verifier
    # Named as in the access log, <host><path> escaped: nothing a visitor sends breaks a line
    asked = request_line(request.scope)
    if verifier is None:
        log.warning("%s needs Cloudflare Access but access: is not configured", asked)
        return False
    try:
        identity = await asyncio.to_thread(verifier.verify, request.headers.get(HEADER))
    except AccessDeniedError as exc:
        log.warning("%s refused: %s", asked, exc)
        return False
    log.debug("%s opened by %s", asked, identity.email or identity.subject or "?")
    return True
