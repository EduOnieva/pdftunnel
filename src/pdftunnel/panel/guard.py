"""What stands between a request and the panel. Every request is checked, in this order:

1. the `Host` header is the panel's one name (only `/healthz` answers under any name);
2. the method is GET, HEAD or POST;
3. a page needs a valid session, or the answer is a redirect to `/login`;
4. a POST comes from the panel's own pages: its `Origin`, when it has one, and the hidden
   `csrf` field (the sign-in has no session yet, so it has no field);
5. every answer, whatever its status, carries the panel's headers.

A small form is read here, never past 64 KiB, and handed on already parsed. An upload is not
read here: its handler checks the `csrf` field when it arrives, before the file.

A body that stops arriving ends its request: the server below has no limit of its own for it.
A small form must be whole within `BODY_SECONDS`; an upload may not pause longer than that
between two pieces. Either one is answered 408, and the connection is closed.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import parse_qs, urlsplit

from pdftunnel.panel.session import COOKIE, Session, Sessions, cookie_value
from pdftunnel.web.middleware import AddressRule, client_ip, request_line

log = logging.getLogger("pdftunnel.access")
errors = logging.getLogger(__name__)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

METHODS = frozenset({"GET", "HEAD", "POST"})
HEALTH_PATH = "/healthz"
LOGIN_PATH = "/login"
# What answers without a session: the sign-in page and its stylesheet
OPEN_PATHS = frozenset({LOGIN_PATH, "/_pdftunnel/panel.css"})
MAX_FORM_BYTES = 64 * 1024
MAX_FORM_FIELDS = 50
# How long a body may stay away. Not a setting: what stands in front may be stricter
BODY_SECONDS = 60.0
FORM_TYPE = "application/x-www-form-urlencoded"
# Where the handlers find what was checked here
SESSION_KEY = "pdftunnel.session"
FORM_KEY = "pdftunnel.form"

HEADERS = {
    "content-security-policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "x-frame-options": "DENY",
    # Not `no-referrer`: with it a browser sends `Origin: null` with every form it posts, and
    # rule 4 refuses that. With `same-origin` the panel's own forms carry the panel's origin,
    # and another site still gets nothing
    "referrer-policy": "same-origin",
    "cache-control": "no-store",
    "x-robots-tag": "noindex",
    "x-content-type-options": "nosniff",
}


class RefusedError(Exception):
    """The guard's own answer: a status, a line of text, and a header or two."""

    def __init__(self, status: int, text: str, **headers: str) -> None:
        super().__init__(text)
        self.status = status
        self.text = text
        self.headers = headers


class BodyStalledError(Exception):
    """An upload's body stopped arriving."""


def header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key == name:
            return str(value.decode("latin-1"))
    return None


async def read_small_body(scope: Scope, receive: Receive, limit: int = MAX_FORM_BYTES) -> bytes:
    """The whole body of a small POST. Past `limit` it is refused with 413, by what the request
    says about itself and by the bytes that really arrive: `/login` works without a session,
    and a stranger must not fill the memory through it."""
    declared = header(scope, b"content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > limit):
        raise RefusedError(413, "Too large")
    body = b""
    while True:
        message = await receive()
        if message["type"] != "http.request":
            raise RefusedError(400, "Bad request")  # the client went away
        chunk: bytes = message.get("body", b"")
        body += chunk
        if len(body) > limit:
            raise RefusedError(413, "Too large")
        if not message.get("more_body", False):
            return body


def parse_form(body: bytes) -> dict[str, str]:
    """A urlencoded form as text fields; of a field given twice, the first value."""
    try:
        fields = parse_qs(
            body.decode("ascii"),
            keep_blank_values=True,
            encoding="utf-8",
            errors="strict",
            max_num_fields=MAX_FORM_FIELDS,
        )
    except ValueError as exc:  # not ASCII, not UTF-8 once decoded, or too many fields
        raise RefusedError(400, "Bad request") from exc
    return {name: values[0] for name, values in fields.items()}


def _origin_host(origin: str) -> str | None:
    """The host (and port) of an Origin header; None for one that cannot be read as an
    address, which is then a foreign one like any other."""
    try:
        return urlsplit(origin).netloc.lower()
    except ValueError:
        return None


async def _empty_body() -> Message:
    return {"type": "http.request", "body": b"", "more_body": False}


def kept_arriving(receive: Receive, seconds: float) -> Receive:
    """`receive` for a body that must keep arriving: when no piece of it comes for `seconds`,
    the read ends with `BodyStalledError`. Counted piece by piece, so a slow upload that keeps
    arriving is never cut. Once the body is whole the wait has no limit: what follows is the
    client going away, and that may take as long as the answer does."""
    whole = False

    async def limited() -> Message:
        nonlocal whole
        if whole:
            return await receive()
        try:
            async with asyncio.timeout(seconds):
                message = await receive()
        except TimeoutError:
            raise BodyStalledError from None
        whole = message["type"] != "http.request" or not message.get("more_body", False)
        return message

    return limited


class Guard:
    def __init__(
        self,
        app: ASGIApp,
        *,
        panel_host: Callable[[], str | None],
        sessions: Sessions,
        rule: AddressRule,
        uploads: Callable[[str], bool] = lambda _path: False,
        body_seconds: float = BODY_SECONDS,
    ) -> None:
        self.app = app
        self._panel_host = panel_host
        self._sessions = sessions
        self._rule = rule
        self._uploads = uploads
        self._body_seconds = body_seconds

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "lifespan":
                await self.app(scope, receive, send)
            return  # the panel speaks HTTP and nothing else
        started = time.monotonic()
        method = scope.get("method", "-")
        status = 0
        sent = 0

        async def send_wrapper(message: Message) -> None:
            nonlocal status, sent
            if message["type"] == "http.response.start":
                status = int(message["status"])
                forced = {name.encode() for name in HEADERS}
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() not in forced]
                headers += [(name.encode(), value.encode()) for name, value in HEADERS.items()]
                if status == 408:
                    # The body stopped half-way. What is left of it, should it still come,
                    # cannot be told from a new request: this connection is over
                    headers.append((b"connection", b"close"))
                message = {**message, "headers": headers}
            elif message["type"] == "http.response.body":
                if method == "HEAD" and message.get("body"):
                    message = {**message, "body": b""}
                sent += len(message.get("body", b""))
            await send(message)

        try:
            try:
                receive = await self._check(scope, receive)
            except RefusedError as refusal:
                await _plain(send_wrapper, refusal)
            else:
                await self.app(scope, receive, send_wrapper)
        except asyncio.CancelledError:
            # The stop cut this request short, after its short wait. It is answered and ends
            # here: raised further, it would be a traceback in the log at every such stop
            if not status:
                with contextlib.suppress(Exception):
                    await _plain(send_wrapper, RefusedError(503, "Stopping"))
        except Exception:
            if status:
                raise  # the answer has begun; the server closes the connection
            errors.exception("Unexpected error on %s %s", method, request_line(scope))
            await _plain(send_wrapper, RefusedError(500, "Internal server error"))
        finally:
            level = logging.DEBUG if scope.get("path") == HEALTH_PATH else logging.INFO
            log.log(
                level,
                "%s %s %s %d %dB %.0fms",
                client_ip(scope, self._rule),
                method,
                request_line(scope),
                status,
                sent,
                (time.monotonic() - started) * 1000,
            )

    async def _check(self, scope: Scope, receive: Receive) -> Receive:
        """Raises `RefusedError`, or returns what the application reads the body from."""
        method = scope.get("method", "")
        path = scope.get("path", "")
        if path == HEALTH_PATH:
            if method not in ("GET", "HEAD"):
                raise RefusedError(405, "Method not allowed", allow="GET, HEAD")
            return receive
        panel_host = self._panel_host()
        asked = (header(scope, b"host") or "").strip().lower()
        if panel_host is None or asked != panel_host:
            raise RefusedError(404, "Not found")
        if method not in METHODS:
            raise RefusedError(405, "Method not allowed", allow="GET, HEAD, POST")
        session = self._sessions.read(cookie_value(header(scope, b"cookie"), COOKIE))
        if session is None and path not in OPEN_PATHS:
            # Always to /login, a path without scheme and host: no forwarded header is read
            raise RefusedError(303, "Sign in first", location=LOGIN_PATH)
        scope[SESSION_KEY] = session
        if method != "POST":
            return receive
        origin = header(scope, b"origin")
        if origin is not None and _origin_host(origin) != panel_host:
            raise RefusedError(403, "Forbidden")
        if self._uploads(path):
            # Its handler meets the csrf field in the stream, before the file
            return kept_arriving(receive, self._body_seconds)
        return await self._small_form(scope, receive, session, path)

    async def _small_form(
        self, scope: Scope, receive: Receive, session: Session | None, path: str
    ) -> Receive:
        kind = (header(scope, b"content-type") or "").partition(";")[0].strip().lower()
        try:
            # The whole of it, not piece by piece: /login answers without a session, and a
            # stranger could send 64 KiB one byte at a time
            async with asyncio.timeout(self._body_seconds):
                body = await read_small_body(scope, receive)
        except TimeoutError:
            raise RefusedError(408, "Request timeout") from None
        if kind != FORM_TYPE and body:
            raise RefusedError(415, "Unsupported media type")
        form = parse_form(body)
        if path != LOGIN_PATH and not self._sessions.csrf_matches(session, form.get("csrf")):
            raise RefusedError(403, "Forbidden")
        scope[FORM_KEY] = form
        return _empty_body


async def _plain(send: Send, refusal: RefusedError) -> None:
    body = f"{refusal.text}\n".encode()
    headers = [
        (b"content-type", b"text/plain; charset=utf-8"),
        (b"content-length", str(len(body)).encode()),
        *((name.encode(), value.encode()) for name, value in refusal.headers.items()),
    ]
    await send({"type": "http.response.start", "status": refusal.status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
