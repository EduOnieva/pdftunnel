"""What every public answer gets, whatever produced it: only GET and HEAD reach the application,
the security headers and a Cache-Control are on every response (an unexpected error is answered
here, so it has them too), a HEAD answer carries no body, and one access-log line per request.
"""

import logging
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from pdftunnel.serve import NO_STORE, SECURITY_HEADERS

log = logging.getLogger("pdftunnel.access")
errors = logging.getLogger(__name__)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

QUIET_PATHS = frozenset({"/healthz"})
METHODS = frozenset({"GET", "HEAD"})


def client_ip(scope: Scope) -> str:
    """The visitor's address as Cloudflare saw it, or the socket peer when not behind it."""
    for name, value in scope.get("headers", []):
        if name == b"cf-connecting-ip":
            return str(value.decode("latin-1"))
    client = scope.get("client")
    return str(client[0]) if client else "-"


async def _plain(send: Send, status: int, text: str, extra: list[tuple[bytes, bytes]]) -> None:
    body = text.encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
                *extra,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class HeadersAndAccessLog:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        method = scope.get("method", "-")
        status = 0
        sent = 0

        async def send_wrapper(message: Message) -> None:
            nonlocal status, sent
            if message["type"] == "http.response.start":
                status = int(message["status"])
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                for name, value in (*SECURITY_HEADERS.items(), ("cache-control", NO_STORE)):
                    if name.encode() not in present:
                        headers.append((name.encode(), value.encode()))
                message["headers"] = headers
            elif message["type"] == "http.response.body":
                # Whatever server runs this, a HEAD answer has the headers of a GET and no body
                if method == "HEAD" and message.get("body"):
                    message = {**message, "body": b""}
                sent += len(message.get("body", b""))
            await send(message)

        try:
            if method not in METHODS:
                # By itself, before any route: a proxy in front may hand every method on
                await _plain(send_wrapper, 405, "Method not allowed\n", [(b"allow", b"GET, HEAD")])
            else:
                await self.app(scope, receive, send_wrapper)
        except Exception:
            if status:
                raise  # the answer has begun; the server closes the connection
            errors.exception("Unexpected error on %s %s", method, scope.get("path", ""))
            await _plain(send_wrapper, 500, "Internal server error\n", [])
        finally:
            path = scope.get("path", "")
            level = logging.DEBUG if path in QUIET_PATHS else logging.INFO
            log.log(
                level,
                "%s %s %s %d %dB %.0fms",
                client_ip(scope),
                method,
                path,
                status,
                sent,
                (time.monotonic() - started) * 1000,
            )
