import asyncio
import threading
import time

import pytest

from pdftunnel.panel import password as module
from pdftunnel.panel.password import (
    HashLineError,
    PasswordChecker,
    Verdict,
    hash_password,
    parse_hash_line,
    password_bytes,
)

PASSWORD = "correct horse battery staple"
SALT = b"0123456789abcdef"
LINE = hash_password(PASSWORD, salt=SALT)


def test_the_shape_of_the_line():
    prefix, n, salt, digest = LINE.split(":")
    assert (prefix, n) == ("scrypt", "n=65536,r=8,p=1")
    assert salt == "MDEyMzQ1Njc4OWFiY2RlZg"  # base64url, no padding
    assert len(digest) == 43 and "=" not in salt + digest
    # One word: nothing a shell, a .env file or a compose line would swallow
    assert not any(char in LINE for char in " $+/\n")


def test_round_trip():
    parsed = parse_hash_line(LINE)
    assert parsed.salt == SALT and len(parsed.digest) == 32 and parsed.line == LINE
    assert parsed.matches(PASSWORD)
    assert not parsed.matches(PASSWORD + " ")
    assert not parsed.matches("")


def test_a_fresh_salt_every_time():
    first, second = hash_password(PASSWORD), hash_password(PASSWORD)
    assert first != second and parse_hash_line(second).matches(PASSWORD)


def test_fewer_than_twelve_characters_is_refused():
    with pytest.raises(ValueError, match="at least 12 characters"):
        hash_password("elevenchars")
    assert hash_password("twelve chars", salt=SALT)


def test_the_same_password_typed_two_ways_gives_the_same_bytes():
    composed, decomposed = "contraseña larga", "contraseña larga"
    assert password_bytes(composed) == password_bytes(decomposed)
    assert parse_hash_line(hash_password(composed, salt=SALT)).matches(decomposed)


def test_half_a_character_never_matches():
    assert not parse_hash_line(LINE).matches("\udcff" * 12)
    with pytest.raises(ValueError, match="not text"):
        hash_password("\udcff" * 12)


@pytest.mark.parametrize(
    "line",
    [
        "",
        "plain text password",
        "scrypt:n=65536,r=8,p=1",
        LINE + ":more",
        LINE.replace("n=65536", "n=16384"),  # only the parameters 2.0 writes
        LINE.replace("scrypt", "argon2"),
        LINE.replace("r=8", "r=16"),
        "scrypt:n=65536,r=8,p=1:short:" + LINE.split(":")[3],
        "scrypt:n=65536,r=8,p=1:" + LINE.split(":")[2] + ":short",
        "scrypt:n=65536,r=8,p=1:c2FsdA:" + LINE.split(":")[3],  # a salt of 4 bytes
        LINE + "AAAA",  # a hash of 35 bytes
        LINE[:-1] + "=",
        LINE[:-1] + "+",
        LINE.replace(":", " "),
        "$" + LINE,
    ],
)
def test_a_line_that_does_not_parse_and_never_shows_itself(line):
    with pytest.raises(HashLineError) as info:
        parse_hash_line(line)
    # Always the same words, whatever the line was: nothing of it can show
    assert str(info.value) == (
        "is not a line of `pdftunnel hash-password` (scrypt:n=65536,r=8,p=1:<salt>:<hash>)"
    )


async def test_one_check_at_a_time(monkeypatch):
    """Each check takes 64 MiB: five at once would take 320."""
    running = 0
    most = 0
    lock = threading.Lock()

    def slow_matches(self, password):
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        time.sleep(0.02)
        with lock:
            running -= 1
        return password == PASSWORD

    monkeypatch.setattr(module.PasswordHash, "matches", slow_matches)
    checker = PasswordChecker(parse_hash_line(LINE))
    results = await asyncio.gather(*(checker.check(PASSWORD) for _ in range(5)), checker.check("x"))
    assert results == [Verdict.RIGHT] * 5 + [Verdict.WRONG]
    assert most == 1


async def test_the_check_runs_in_a_thread_and_the_loop_keeps_turning(monkeypatch):
    ticks = 0

    def slow_matches(self, password):
        time.sleep(0.1)
        return True

    monkeypatch.setattr(module.PasswordHash, "matches", slow_matches)

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker = asyncio.create_task(tick())
    assert await PasswordChecker(parse_hash_line(LINE)).check(PASSWORD) is Verdict.RIGHT
    ticker.cancel()
    assert ticks >= 3


async def test_the_limit_is_asked_when_the_turn_comes(monkeypatch):
    """Six tries arrive at once; the limit lets five through, and the sixth is not checked."""
    checked = 0

    def matches(self, password):
        nonlocal checked
        checked += 1
        return False

    monkeypatch.setattr(module.PasswordHash, "matches", matches)
    checker = PasswordChecker(parse_hash_line(LINE))
    failures = 0

    async def one_try() -> Verdict:
        nonlocal failures
        verdict = await checker.check("wrong", allowed=lambda: failures < 5)
        if verdict is Verdict.WRONG:
            failures += 1
        return verdict

    results = await asyncio.gather(*(one_try() for _ in range(6)))
    assert results.count(Verdict.WRONG) == 5 and results.count(Verdict.LIMITED) == 1
    assert checked == 5


async def test_at_most_ten_checks_wait_in_line(monkeypatch):
    """Behind 150 wrong tries from 150 addresses a real sign-in waited 13 seconds. One is
    being checked, ten wait, and one more is told to come back: it is not checked at all."""
    checked = 0

    def slow_matches(self, password):
        nonlocal checked
        checked += 1
        time.sleep(0.01)
        return False

    monkeypatch.setattr(module.PasswordHash, "matches", slow_matches)
    checker = PasswordChecker(parse_hash_line(LINE))
    results = await asyncio.gather(*(checker.check("wrong") for _ in range(40)))
    assert results.count(Verdict.WRONG) == 11 and results.count(Verdict.BUSY) == 29
    assert checked == 11
    # The line empties again: the next one is checked
    assert await checker.check("wrong") is Verdict.WRONG
