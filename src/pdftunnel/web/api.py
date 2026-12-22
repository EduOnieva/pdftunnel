"""`/api/status`: the tunnel, the configuration and every document with its request count.

It names the published files, so it is not public: the caller shows `API_TOKEN` as a bearer
token, or a Cloudflare Access login when Access is configured. Without a token configured
the endpoint does not exist.
"""

import asyncio
import hmac
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from pdftunnel.access import HEADER, AccessDeniedError
from pdftunnel.serve import NO_STORE
from pdftunnel.store import Entry
from pdftunnel.tunnel import TunnelState
from pdftunnel.web.services import WebDeps

log = logging.getLogger(__name__)


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


async def authorised(request: Request, deps: WebDeps) -> bool:
    token = deps.api_token
    bearer = _bearer(request)
    if token is not None and bearer is not None:
        return hmac.compare_digest(bearer.encode(), token.encode())
    verifier = deps.source.verifier
    if verifier is not None and request.headers.get(HEADER):
        try:
            await asyncio.to_thread(verifier.verify, request.headers.get(HEADER))
        except AccessDeniedError as exc:
            log.warning("Status API refused: %s", exc)
            return False
        return True
    return False


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds")


def _document(entry: Entry, deps: WebDeps, counts: dict[str, int]) -> dict[str, Any]:
    document = entry.document
    routes = deps.source.routes
    item: dict[str, Any] = {
        "id": entry.id,
        "host": None,
        "path": None,
        "kind": None,
        "enabled": None,
        "starts_on": None,
        "listed": None,
        "access": None,
        "exists": None,
        "size": None,
        "modified": None,
        "requests": counts.get(entry.id, 0),
        "error": entry.problem,
    }
    if document is None:
        return item  # route.yaml could not be read: nothing more is known
    item.update(
        host=document.host,
        path=document.path,
        kind="dir" if document.is_dir else "file",
        enabled=document.enabled,
        starts_on=(
            document.starts_on.isoformat(timespec="seconds") if document.starts_on else None
        ),
        listed=document.listed,
        access=document.access,
    )
    if document.is_dir:
        folder = routes.folder_for(entry)
        item["exists"] = folder is not None
        item["files"] = len(routes.listing(folder)) if folder is not None else 0
    else:
        file = routes.file_for(entry)
        try:
            stat = file.stat() if file is not None else None
        except OSError:
            stat = None  # gone between the check and the answer
        item["exists"] = stat is not None
        if stat is not None:
            item["size"] = stat.st_size
            item["modified"] = _iso(stat.st_mtime)
    return item


def _tunnel(deps: WebDeps) -> dict[str, Any]:
    tunnel = deps.tunnel.status
    if tunnel.state is TunnelState.EXTERNAL:
        nothing = dict.fromkeys(
            (
                "cloudflared_version",
                "connections",
                "restarts",
                "last_exit_code",
                "last_error",
                "connected_since",
            )
        )
        return {"mode": "external", "state": "external", **nothing}
    return {
        "mode": "builtin",
        "cloudflared_version": tunnel.version,
        "state": tunnel.state.value,
        "connections": tunnel.connections,
        "restarts": tunnel.restarts,
        "last_exit_code": tunnel.last_exit_code,
        "last_error": tunnel.last_error,
        "connected_since": (
            tunnel.connected_since.isoformat(timespec="seconds") if tunnel.connected_since else None
        ),
    }


def status_payload(deps: WebDeps) -> dict[str, Any]:
    source = deps.source
    counts = deps.counters.snapshot()
    documents = source.documents
    return {
        "version": deps.version,
        "tunnel": _tunnel(deps),
        "config": {
            "hosts": list(source.config.hosts),
            "documents": len(documents.entries),
            "broken": len(documents.broken),
            "pages": source.page_hosts(),
            "access_configured": source.config.access.is_configured,
            "error": source.config_error,
        },
        "documents": [_document(entry, deps, counts) for entry in documents.entries],
    }


def router(deps: WebDeps) -> APIRouter:
    api = APIRouter()

    @api.api_route("/api/status", methods=["GET", "HEAD"], include_in_schema=False)
    async def status(request: Request) -> JSONResponse:
        if deps.api_token is None and deps.source.verifier is None:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if not await authorised(request, deps):
            return JSONResponse(
                {"detail": "Unauthorized"},
                status_code=401,
                headers={"www-authenticate": "Bearer", "cache-control": NO_STORE},
            )
        return JSONResponse(status_payload(deps), headers={"cache-control": NO_STORE})

    return api
