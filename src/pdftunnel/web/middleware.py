"""What every public answer gets, whatever produced it: only GET and HEAD reach the application,
the security headers and a Cache-Control are on every response (an unexpected error is answered
here, so it has them too), a HEAD answer carries no body, and one access-log line per request:
`<address> <method> <host><path> <status> <bytes>B <time>ms`.
"""

import ipaddress
import logging
import time
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any

from pdftunnel.config.env import IPNetwork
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


@dataclass(frozen=True)
class AddressRule:
    """How to find the visitor's address. `cloudflare` is 1.x's rule (believe
    Cf-Connecting-Ip), only for `run` with its own connector and no trusted proxies."""

    cloudflare: bool = False
    trusted_proxies: tuple[IPNetwork, ...] = ()
    header: str = "x-forwarded-for"


def _header_values(scope: Scope, name: bytes) -> list[str]:
    values: list[str] = []
    for key, value in scope.get("headers", []):
        if key == name:
            values += [part.strip() for part in value.decode("latin-1").split(",")]
    return values


def _address(value: str) -> str | None:
    """A header's value as an address, or None when it is anything else. One with a zone
    (fe80::1%eth0) is something else: what follows the % is free text, and it would go into
    the logs as it came."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.scope_id is not None:
        return None
    return str(address)


def client_ip(scope: Scope, rule: AddressRule) -> str:
    """The visitor's address, for the logs and the panel's sign-in limit. Nothing else uses it.

    A header is believed only from a trusted peer, and only its last value: the one the
    trusted proxy wrote. Whatever else a visitor sends in it is theirs to invent. A value that
    is not an address is never believed: the socket peer stands in for it."""
    client = scope.get("client")
    peer = str(client[0]) if client else "-"
    if rule.cloudflare:
        values = _header_values(scope, b"cf-connecting-ip")
        return (_address(values[0]) if values else None) or peer
    try:
        peer_address = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if not any(peer_address in network for network in rule.trusted_proxies):
        return peer
    values = _header_values(scope, rule.header.encode("latin-1"))
    return (_address(values[-1]) if values else None) or peer


def _escaped(raw: bytes, keep: frozenset[int]) -> str:
    """Every byte outside `keep` written as \\xNN: nothing a visitor sends can break a log line."""
    return "".join(chr(b) if b in keep else f"\\x{b:02x}" for b in raw)


_HOST_BYTES = frozenset(b"abcdefghijklmnopqrstuvwxyz0123456789.-:[]")
# A path as it came over the wire is percent-encoded; anything else printable is kept, but for
# the backslash: a \x0a typed as four characters must not look like an escaped line break
_PATH_BYTES = frozenset(range(0x21, 0x7F)) - {0x5C}


def request_line(scope: Scope) -> str:
    """`<host><path>` as the request carried them: the Host header, in lower case as the
    matching reads it, and the raw path. Every log line that names a request uses it."""
    host = b""
    for key, value in scope.get("headers", []):
        if key == b"host":
            host = value
            break
    raw_path = scope.get("raw_path") or scope.get("path", "").encode("utf-8")
    return _escaped(host.lower(), _HOST_BYTES) + _escaped(raw_path, _PATH_BYTES)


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
    def __init__(self, app: ASGIApp, rule: AddressRule) -> None:
        self.app = app
        self.rule = rule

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
            errors.exception("Unexpected error on %s %s", method, request_line(scope))
            await _plain(send_wrapper, 500, "Internal server error\n", [])
        finally:
            path = scope.get("path", "")
            level = logging.DEBUG if path in QUIET_PATHS else logging.INFO
            log.log(
                level,
                "%s %s %s %d %dB %.0fms",
                client_ip(scope, self.rule),
                method,
                request_line(scope),
                status,
                sent,
                (time.monotonic() - started) * 1000,
            )
