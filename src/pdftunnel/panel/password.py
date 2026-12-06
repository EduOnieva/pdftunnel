"""The panel's one password: the line `pdftunnel hash-password` prints, and its check.

The line is `scrypt:n=65536,r=8,p=1:<salt>:<hash>`, salt and hash in base64url without padding:
one word, with no character that a shell or a `.env` file would swallow. The parameters stand in
the line so that a later version can change them and still read an old line; 2.0 accepts only
the ones it writes.
"""

import asyncio
import base64
import hashlib
import hmac
import re
import secrets
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

N, R, P = 65536, 8, 1
SALT_BYTES = 16
HASH_BYTES = 32
MIN_CHARACTERS = 12
# Checks that may wait for their turn. Without an end to the line, wrong tries from many
# addresses make a real sign-in wait as long as they like
MAX_WAITING = 10
# One check takes 128 * n * r bytes, 64 MiB. OpenSSL refuses n = 65536 under its default limit
_MAXMEM = 128 * N * R * 2
_PREFIX = f"scrypt:n={N},r={R},p={P}"
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+")
_SHAPE = f"{_PREFIX}:<salt>:<hash>"


class HashLineError(ValueError):
    """A line that is not one `hash-password` printed. The message never holds the line."""


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(text: str) -> bytes:
    if not _BASE64URL.fullmatch(text):
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def password_bytes(password: str) -> bytes:
    """NFC, then UTF-8: the same password typed on a phone and on a laptop gives the same
    bytes."""
    return unicodedata.normalize("NFC", password).encode("utf-8")


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password_bytes(password), salt=salt, n=N, r=R, p=P, maxmem=_MAXMEM, dklen=HASH_BYTES
    )


def hash_password(password: str, salt: bytes | None = None) -> str:
    """The line for `PANEL_PASSWORD_HASH`. Refuses a password under 12 characters."""
    if len(unicodedata.normalize("NFC", password)) < MIN_CHARACTERS:
        raise ValueError(f"the password needs at least {MIN_CHARACTERS} characters")
    used = salt if salt is not None else secrets.token_bytes(SALT_BYTES)
    try:
        digest = _derive(password, used)
    except UnicodeEncodeError as exc:
        raise ValueError("the password holds something that is not text") from exc
    return f"{_PREFIX}:{_encode(used)}:{_encode(digest)}"


@dataclass(frozen=True)
class PasswordHash:
    """A parsed line."""

    line: str
    salt: bytes
    digest: bytes

    def matches(self, password: str) -> bool:
        """Slow on purpose, and 64 MiB while it runs: call it through `PasswordChecker`."""
        try:
            candidate = _derive(password, self.salt)
        except (UnicodeEncodeError, ValueError):
            return False
        return hmac.compare_digest(candidate, self.digest)


def parse_hash_line(line: str) -> PasswordHash:
    problem = f"is not a line of `pdftunnel hash-password` ({_SHAPE})"
    parts = line.split(":")
    if len(parts) != 4 or f"{parts[0]}:{parts[1]}" != _PREFIX:
        raise HashLineError(problem)
    try:
        salt, digest = _decode(parts[2]), _decode(parts[3])
    except ValueError as exc:
        raise HashLineError(problem) from exc
    if len(salt) != SALT_BYTES or len(digest) != HASH_BYTES:
        raise HashLineError(problem)
    return PasswordHash(line, salt, digest)


class Verdict(Enum):
    RIGHT = "right"
    WRONG = "wrong"
    LIMITED = "limited"  # `allowed` said no: this address has to wait
    BUSY = "busy"  # the line is full: not checked at all


class PasswordChecker:
    """One check at a time, in a thread. Five at once would take 320 MiB, and the event loop
    must keep answering meanwhile. At most `max_waiting` checks wait for their turn."""

    def __init__(self, expected: PasswordHash, max_waiting: int = MAX_WAITING) -> None:
        self._expected = expected
        self._lock = asyncio.Lock()
        self._max_waiting = max_waiting
        self._inside = 0  # the one being checked, and the ones waiting

    async def check(self, password: str, allowed: Callable[[], bool] | None = None) -> Verdict:
        """`allowed` is asked once this check's turn has come, so tries that waited in line
        are not let through by a limit that was read before them."""
        if self._inside > self._max_waiting:
            return Verdict.BUSY
        self._inside += 1
        try:
            async with self._lock:
                if allowed is not None and not allowed():
                    return Verdict.LIMITED
                right = await asyncio.to_thread(self._expected.matches, password)
                return Verdict.RIGHT if right else Verdict.WRONG
        finally:
            self._inside -= 1
