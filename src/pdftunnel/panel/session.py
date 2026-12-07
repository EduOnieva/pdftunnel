"""The panel's session: one signed cookie and no store.

The signing key comes from two things, the 32 random bytes of `panel/secret.key` and the
password's hash line, so a new password or a deleted key file ends every session. Signing out
clears the cookie; a copied cookie stays valid until it expires.
"""

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

COOKIE = "__Host-pdftunnel"
KEY_BYTES = 32
_LONGEST_COOKIE = 512
_DAY = 86400


class SecretKeyError(Exception):
    """`panel/secret.key` cannot be used. The message says the way out."""


def load_secret_key(path: Path) -> bytes:
    """The key file's 32 bytes; made at the first start. A damaged file is never written over:
    whoever deletes it knows that every session ends."""
    way_out = "delete it and the panel makes a new one (every session ends)"
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return _create(path)
    except OSError as exc:
        raise SecretKeyError(f"cannot read panel/{path.name} ({exc.strerror}): {way_out}") from exc
    if len(data) != KEY_BYTES:
        raise SecretKeyError(f"panel/{path.name} is not {KEY_BYTES} bytes long: {way_out}")
    return data


def _flush(path: Path) -> None:
    """Bring a file, or a folder's list of names, to the disk."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _create(path: Path) -> bytes:
    key = secrets.token_bytes(KEY_BYTES)
    # Written under a temporary name and renamed, and never readable by anyone else. Flushed
    # before the rename: without it a power cut at the first start can leave the name with an
    # empty file behind it, and the panel then refuses to start until someone deletes it
    tmp = path.with_name(f"{path.name}.tmp")
    try:
        tmp.unlink(missing_ok=True)
        tmp.touch(mode=0o600)
        tmp.chmod(0o600)
        tmp.write_bytes(key)
        _flush(tmp)
        tmp.replace(path)
        _flush(path.parent)
    except OSError as exc:
        raise SecretKeyError(f"cannot write panel/{path.name}: {exc.strerror or exc}") from exc
    return key


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass(frozen=True)
class Session:
    sid: str
    issued: int
    expires: int


class Sessions:
    """Makes and checks the cookie's value, and the token that guards the forms."""

    def __init__(
        self, secret_key: bytes, hash_line: str, clock: Callable[[], float] = time.time
    ) -> None:
        self._key = hmac.new(
            secret_key, b"pdftunnel panel\0" + hash_line.encode("utf-8"), hashlib.sha256
        ).digest()
        self._clock = clock

    def _sign(self, purpose: bytes, data: bytes) -> str:
        return _encode(hmac.new(self._key, purpose + b"\0" + data, hashlib.sha256).digest())

    def issue(self, days: int) -> tuple[str, Session]:
        """A new session and its cookie value: `<payload>.<signature>`."""
        now = int(self._clock())
        session = Session(secrets.token_urlsafe(16), now, now + days * _DAY)
        payload = _encode(
            json.dumps(
                {"sid": session.sid, "iat": session.issued, "exp": session.expires},
                separators=(",", ":"),
            ).encode("ascii")
        )
        return f"{payload}.{self._sign(b'session', payload.encode('ascii'))}", session

    def read(self, value: str | None) -> Session | None:
        """The session a cookie value carries, or None: not ours, tampered with, or expired."""
        if not value or len(value) > _LONGEST_COOKIE or not value.isascii():
            return None
        payload, dot, signature = value.partition(".")
        if not dot:
            return None
        expected = self._sign(b"session", payload.encode("ascii"))
        if not hmac.compare_digest(expected.encode("ascii"), signature.encode("ascii")):
            return None
        try:
            data = json.loads(_decode(payload))
        except (ValueError, binascii.Error):
            return None  # signed by us, so only a bug could bring this
        if not isinstance(data, dict):
            return None
        sid, issued, expires = data.get("sid"), data.get("iat"), data.get("exp")
        if not isinstance(sid, str) or type(issued) is not int or type(expires) is not int:
            return None
        if expires <= self._clock():
            return None
        return Session(sid, issued, expires)

    def csrf_token(self, session: Session) -> str:
        """The hidden field of every form: only a page of this session knows it."""
        return self._sign(b"csrf", session.sid.encode("utf-8"))

    def csrf_matches(self, session: Session | None, token: str | None) -> bool:
        if session is None or not token or not token.isascii():
            return False
        return hmac.compare_digest(self.csrf_token(session).encode("ascii"), token.encode("ascii"))


def cookie_value(header: str | None, name: str) -> str | None:
    """The value of the cookie `name` in a Cookie header: the first one, as it is."""
    for part in (header or "").split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            return value
    return None


def session_cookie(value: str, max_age: int) -> str:
    """The Set-Cookie line. `__Host-` and Secure: a browser sends it only over HTTPS, to this
    name alone. Strict: never with a request that another site started."""
    return f"{COOKIE}={value}; Max-Age={max_age}; Path=/; Secure; HttpOnly; SameSite=Strict"


def language_cookie(language: str) -> str:
    return f"lang={language}; Max-Age={365 * _DAY}; Path=/; Secure; HttpOnly; SameSite=Lax"
