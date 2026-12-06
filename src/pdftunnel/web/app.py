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
from pdftunnel.web.middleware import HeadersAndAccessLog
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
        url_path = request.url.path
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
        # One open is one request without a Range: a PDF viewer then fetches pieces
        if request.method == "GET" and "range" not in request.headers:
            deps.counters.hit(match.entry.id)
        return file_response(match, request, source.config.cache.max_age)

    app.add_middleware(HeadersAndAccessLog, rule=deps.address_rule)
    return app


async def _access_granted(request: Request, deps: WebDeps) -> bool:
    verifier = deps.source.verifier
    if verifier is None:
        log.warning("%s needs Cloudflare Access but access: is not configured", request.url.path)
        return False
    try:
        identity = await asyncio.to_thread(verifier.verify, request.headers.get(HEADER))
    except AccessDeniedError as exc:
        log.warning("%s refused: %s", request.url.path, exc)
        return False
    log.debug("%s opened by %s", request.url.path, identity.email or identity.subject or "?")
    return True
