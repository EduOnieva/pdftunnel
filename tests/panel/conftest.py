from collections.abc import AsyncIterator

import httpx
import pytest

from pdftunnel.config.schema import Config
from pdftunnel.panel import PanelDeps, create_panel_app
from pdftunnel.panel.actions import ActionLog
from pdftunnel.panel.files import Writer
from pdftunnel.panel.limiter import SignInLimit
from pdftunnel.panel.password import PasswordChecker, hash_password, parse_hash_line
from pdftunnel.panel.session import COOKIE, Sessions
from pdftunnel.web.middleware import AddressRule
from tests.conftest import HOST, OTHER
from tests.fakes.sources import FakeSource

PANEL = "files.example.com"
PASSWORD = "correct horse battery staple"
# Made once: one scrypt run takes about a tenth of a second
LINE = hash_password(PASSWORD, salt=b"0123456789abcdef")
KEY = b"k" * 32


class Clock:
    """A clock the tests move by hand."""

    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def deps(paths, clock) -> PanelDeps:
    paths.panel_dir.mkdir()
    paths.incoming_dir.mkdir()
    config = Config(hosts=[HOST, OTHER], panel={"host": PANEL})
    source = FakeSource(paths, config)
    return PanelDeps(
        source=source,
        paths=paths,
        sessions=Sessions(KEY, LINE, clock),
        checker=PasswordChecker(parse_hash_line(LINE)),
        limit=SignInLimit(clock=clock),
        actions=ActionLog(paths.actions_file),
        rule=AddressRule(),
        version="test",
        writer=Writer(paths),
        refresh=source.reconfigure,
    )


@pytest.fixture
async def client(deps) -> AsyncIterator[httpx.AsyncClient]:
    """A browser at https://files.example.com, not signed in."""
    transport = httpx.ASGITransport(app=create_panel_app(deps), client=("203.0.113.5", 4000))
    async with httpx.AsyncClient(transport=transport, base_url=f"https://{PANEL}") as client:
        yield client


@pytest.fixture
async def signed(client, deps) -> httpx.AsyncClient:
    """The same browser with a session, made without a password check."""
    value, _ = deps.sessions.issue(7)
    browser: httpx.AsyncClient = client
    browser.cookies.set(COOKIE, value, domain=PANEL)
    return browser


def csrf_of(deps, client) -> str:
    session = deps.sessions.read(client.cookies.get(COOKIE))
    assert session is not None
    token: str = deps.sessions.csrf_token(session)
    return token
