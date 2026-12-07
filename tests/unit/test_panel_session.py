import base64
import json
import os
import stat

import pytest

from pdftunnel.panel.session import (
    COOKIE,
    SecretKeyError,
    Sessions,
    cookie_value,
    language_cookie,
    load_secret_key,
    session_cookie,
)

KEY = b"k" * 32
LINE = "scrypt:n=65536,r=8,p=1:c2FsdA:aGFzaA"


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def sessions(clock) -> Sessions:
    return Sessions(KEY, LINE, clock)


def test_issue_and_read(sessions, clock):
    value, session = sessions.issue(7)
    assert sessions.read(value) == session
    assert session.expires - session.issued == 7 * 86400
    payload, signature = value.split(".")
    data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert set(data) == {"sid", "iat", "exp"} and len(signature) == 43
    other, another = sessions.issue(7)
    assert another.sid != session.sid and other != value


def test_it_ends_when_it_expires(sessions, clock):
    value, _ = sessions.issue(1)
    clock.now += 86400 - 1
    assert sessions.read(value) is not None
    clock.now += 1
    assert sessions.read(value) is None


def _forged(value: str, **changes) -> str:
    payload, signature = value.split(".")
    data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    data.update(changes)
    again = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    return f"{again}.{signature}"


def test_a_tampered_cookie(sessions):
    value, session = sessions.issue(7)
    payload, signature = value.split(".")
    tampered = [
        _forged(value, exp=session.expires + 86400 * 365),  # a longer life, the old signature
        _forged(value, sid="another"),
        f"{payload}.{signature[:-1]}{'A' if signature[-1] != 'A' else 'B'}",
        f"{payload}.",
        payload,
        f"{payload}.{signature}.{signature}",
        f".{signature}",
        value + "x",
        value.swapcase(),
        "",
        None,
        "x" * 600,
        "ñ.ñ",
        "a.b",
    ]
    for candidate in tampered:
        assert sessions.read(candidate) is None, candidate


def test_a_value_signed_by_us_with_the_wrong_shape(sessions):
    """Only a bug could sign these; they are still refused."""
    for data in ([1, 2], {"sid": 5, "iat": 1, "exp": 2}, {"sid": "s", "iat": True, "exp": 9e18}):
        payload = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
        value = f"{payload}.{sessions._sign(b'session', payload.encode())}"
        assert sessions.read(value) is None
    garbage = "!!!!"
    assert sessions.read(f"{garbage}.{sessions._sign(b'session', garbage.encode())}") is None


def test_a_new_password_or_a_new_key_ends_every_session(sessions, clock):
    value, _ = sessions.issue(7)
    assert Sessions(KEY, LINE, clock).read(value) is not None  # a restart keeps it
    assert Sessions(KEY, LINE + "x", clock).read(value) is None
    assert Sessions(b"z" * 32, LINE, clock).read(value) is None


def test_the_csrf_token_belongs_to_one_session(sessions, clock):
    _, first = sessions.issue(7)
    _, second = sessions.issue(7)
    token = sessions.csrf_token(first)
    assert sessions.csrf_matches(first, token)
    assert not sessions.csrf_matches(second, token)
    assert not sessions.csrf_matches(None, token)
    assert not sessions.csrf_matches(first, None)
    assert not sessions.csrf_matches(first, "")
    assert not sessions.csrf_matches(first, token + "x")
    assert not sessions.csrf_matches(first, "ñ")
    # Not the cookie's own signature: a stolen token is not a session
    assert token not in sessions.issue(7)[0]
    assert Sessions(KEY, LINE + "x", clock).csrf_token(first) != token


def test_the_cookie_lines():
    line = session_cookie("VALUE", 604800)
    assert line == f"{COOKIE}=VALUE; Max-Age=604800; Path=/; Secure; HttpOnly; SameSite=Strict"
    assert COOKIE == "__Host-pdftunnel" and "Domain" not in line  # __Host- forbids a Domain
    assert session_cookie("", 0).startswith(f"{COOKIE}=; Max-Age=0;")
    assert language_cookie("es") == (
        "lang=es; Max-Age=31536000; Path=/; Secure; HttpOnly; SameSite=Lax"
    )


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (f"{COOKIE}=abc", "abc"),
        (f"lang=es; {COOKIE}=abc.def; other=1", "abc.def"),
        (f"{COOKIE}=first; {COOKIE}=second", "first"),
        (f"x{COOKIE}=abc", None),
        (f"{COOKIE}", None),
        ("", None),
        (None, None),
        (f"{COOKIE}=", ""),
        (f"{COOKIE}=a=b", "a=b"),
    ],
)
def test_cookie_value(header, expected):
    assert cookie_value(header, COOKIE) == expected


class TestSecretKey:
    def test_made_at_the_first_start_and_kept(self, tmp_path):
        file = tmp_path / "secret.key"
        key = load_secret_key(file)
        assert len(key) == 32 and file.read_bytes() == key
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        assert load_secret_key(file) == key
        assert sorted(p.name for p in tmp_path.iterdir()) == ["secret.key"]  # no .tmp left

    def test_on_the_disk_before_it_has_its_name(self, tmp_path, monkeypatch):
        """Renamed without a flush, a power cut at the first start could leave the name with
        an empty file behind it: a panel that refuses to start until someone deletes it."""
        file = tmp_path / "secret.key"
        flushed: list[tuple[object, bool]] = []
        real = os.fsync

        def spy(fd: int) -> None:
            info = os.fstat(fd)
            what = "folder" if stat.S_ISDIR(info.st_mode) else info.st_size
            flushed.append((what, file.exists()))
            real(fd)

        monkeypatch.setattr(os, "fsync", spy)
        load_secret_key(file)
        # The 32 bytes while the name is not there yet, then the folder that holds the name
        assert flushed == [(32, False), ("folder", True)]

    def test_a_disk_that_refuses_the_flush(self, tmp_path, monkeypatch):
        def refuse(_fd: int) -> None:
            raise OSError(5, "Input/output error")

        monkeypatch.setattr(os, "fsync", refuse)
        with pytest.raises(SecretKeyError, match=r"cannot write panel/secret\.key"):
            load_secret_key(tmp_path / "secret.key")
        assert not (tmp_path / "secret.key").exists()  # never a key that may not be whole

    def test_a_leftover_temporary_file_does_not_widen_the_mode(self, tmp_path):
        (tmp_path / "secret.key.tmp").write_bytes(b"old")
        (tmp_path / "secret.key.tmp").chmod(0o644)
        load_secret_key(tmp_path / "secret.key")
        assert stat.S_IMODE((tmp_path / "secret.key").stat().st_mode) == 0o600

    @pytest.mark.parametrize("content", [b"", b"short", b"x" * 33])
    def test_a_damaged_key_is_never_written_over(self, tmp_path, content):
        file = tmp_path / "secret.key"
        file.write_bytes(content)
        with pytest.raises(SecretKeyError, match="delete it and the panel makes a new one"):
            load_secret_key(file)
        assert file.read_bytes() == content

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads and writes everything")
    def test_unreadable_and_unwritable(self, tmp_path):
        file = tmp_path / "secret.key"
        file.write_bytes(b"k" * 32)
        file.chmod(0)
        with pytest.raises(SecretKeyError, match=r"cannot read panel/secret\.key"):
            load_secret_key(file)
        folder = tmp_path / "locked"
        folder.mkdir()
        folder.chmod(0o555)
        try:
            with pytest.raises(SecretKeyError, match=r"cannot write panel/secret\.key"):
                load_secret_key(folder / "secret.key")
        finally:
            folder.chmod(0o755)
