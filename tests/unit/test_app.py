import asyncio
import json
import logging
import os
import signal
import socket
import time
from collections.abc import Awaitable, Callable

import httpx
import jwt
import pytest

from pdftunnel.app import Application, LiveState, reload_once
from pdftunnel.config import EnvSettings, parse_config_text
from pdftunnel.config.schema import AccessConfig, Config
from pdftunnel.store import DocumentStore
from tests.conftest import FAKES_BIN, HOST, OTHER, PDF, get_entry, write_document
from tests.fakes.access import FakeKeys

pytestmark = pytest.mark.usefixtures("clean_env")

BOTH = Config(hosts=[HOST, OTHER], access=AccessConfig(team_domain="t", audience="aud"))


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port: int = sock.getsockname()[1]
    sock.close()
    return port


def live(paths, config: Config = BOTH) -> LiveState:
    return LiveState(paths, config, DocumentStore(paths.routes_dir))


class TestLiveState:
    def test_without_access(self, paths):
        state = live(paths, Config(hosts=[HOST]))
        assert state.verifier is None and state.routes.match(HOST, "/") is not None
        assert get_entry(state.documents, "private-pr1v").broken
        assert state.config_error is None
        state.set_error("broken")
        assert state.config_error == "broken"

    def test_new_access_settings_build_a_verifier_and_repair(self, paths):
        state = live(paths, Config(hosts=[HOST, OTHER]))
        state.update(BOTH)
        assert state.verifier is not None and get_entry(state.documents, "private-pr1v").served

    def test_same_access_config_keeps_the_verifier(self, paths):
        state = live(paths)
        verifier = state.verifier
        state.update(BOTH.model_copy(update={"cache": BOTH.cache.model_copy()}))
        assert state.verifier is verifier  # and with it the cached keys

    def test_a_host_taken_out_and_put_back(self, paths, caplog):
        state = live(paths)
        with caplog.at_level(logging.INFO):
            state.update(Config(hosts=[HOST], access=BOTH.access))
        assert state.routes.match(OTHER, "/") is None
        assert get_entry(state.documents, "other-0th3").broken
        assert "Documents reloaded" in caplog.text
        state.update(BOTH)
        assert state.routes.match(OTHER, "/") is not None

    def test_poll_documents(self, paths):
        state = live(paths)
        assert not state.poll_documents()
        write_document(
            paths, "new-n3w1", {"host": HOST, "path": "/new", "file": "a.pdf"}, {"a.pdf": PDF}
        )
        assert state.poll_documents()
        assert state.routes.match(HOST, "/new") is not None


class TestReloadOnce:
    """The reload never stops: an error nothing expected in one step is logged once, the other
    steps still run, and the next check tries again."""

    def test_a_failing_step_does_not_stop_the_others(self, caplog):
        ran: list[str] = []

        def boom() -> None:
            raise RuntimeError("an odd file")

        steps = (
            ("config.yaml", lambda: ran.append("config")),
            ("routes/", boom),
            ("site/pages.yaml", lambda: ran.append("pages")),
        )
        failures: dict[str, str] = {}
        with caplog.at_level(logging.ERROR):
            reload_once(steps, failures)
            reload_once(steps, failures)
            reload_once(steps, failures)
        assert ran == ["config", "pages"] * 3
        assert caplog.text.count("Cannot reload routes/; what is in use stays") == 1  # said once
        assert "RuntimeError: an odd file" in caplog.text  # with what it was
        assert failures == {"routes/": "RuntimeError: an odd file"}

    def test_another_error_is_said_again_and_a_good_check_forgets(self, caplog):
        outcomes = iter([RuntimeError("one"), RuntimeError("two"), None, RuntimeError("two")])

        def step() -> None:
            error = next(outcomes)
            if error is not None:
                raise error

        failures: dict[str, str] = {}
        with caplog.at_level(logging.ERROR):
            for _ in range(4):
                reload_once((("routes/", step),), failures)
        assert caplog.text.count("Cannot reload routes/") == 3


async def _until(check: Callable[[], Awaitable[bool]], seconds: float = 5) -> None:
    async with asyncio.timeout(seconds):
        while not await check():
            await asyncio.sleep(0.05)


def _touch(file) -> None:
    """Move a file's time on, so a check sees a change even within the same second."""
    stat = file.stat()
    os.utime(file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))


async def test_run_serves_reloads_and_stops_on_sigterm(paths, monkeypatch, caplog):
    port = free_port()
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    monkeypatch.setenv("API_TOKEN", "api")
    monkeypatch.setenv("WEB_PORT", str(port))
    monkeypatch.setenv("RELOAD_SECONDS", "0.05")
    monkeypatch.setenv("CLOUDFLARED_BIN", str(FAKES_BIN / "cloudflared"))
    monkeypatch.setenv("FAKE_CLOUDFLARED_MODE", "connect")
    monkeypatch.setattr("pdftunnel.app.COUNTERS_FLUSH_SECONDS", 0.05)
    paths.config_file.write_text(f"hosts: [{HOST}, {OTHER}]\n")
    caplog.set_level(logging.INFO)

    task = asyncio.create_task(Application(EnvSettings(), paths).run())
    base = f"http://127.0.0.1:{port}"
    async with httpx.AsyncClient(base_url=base, headers={"Host": HOST}) as client:

        async def status_of(path: str, host: str = HOST) -> int:
            return (await client.get(path, headers={"Host": host})).status_code

        async def healthy() -> bool:
            try:
                return (await client.get("/healthz")).status_code == 200
            except httpx.ConnectError:
                return False

        await _until(healthy, 10)
        assert (await client.get("/")).headers["content-type"] == "application/pdf"
        assert await status_of("/", OTHER) == 200

        # The owner's stylesheet: in site/, or in the 2.0 place, which comes first. No restart
        assert await status_of("/_pdftunnel/custom.css") == 404
        paths.site_dir.mkdir(exist_ok=True)
        paths.site_custom_css.write_text("h1{color:red}")
        assert (await client.get("/_pdftunnel/custom.css")).text == "h1{color:red}"
        assert await status_of("/_pdftunnel/site/custom.css") == 404  # site/ serves pictures
        paths.custom_css.write_text("h1{color:blue}")
        assert (await client.get("/_pdftunnel/custom.css")).text == "h1{color:blue}"
        paths.custom_css.unlink()
        paths.site_custom_css.unlink()
        assert await status_of("/_pdftunnel/custom.css") == 404

        # A document added, changed, broken, repaired and removed while running
        folder = write_document(
            paths, "new-n3w1", {"host": HOST, "path": "/new", "file": "a.pdf"}, {"a.pdf": PDF}
        )
        await _until(lambda: _is(status_of("/new"), 200))
        (folder / "route.yaml").write_text(f"host: {HOST}\npath: /newer\nfile: a.pdf\n")
        _touch(folder / "route.yaml")
        await _until(lambda: _is(status_of("/newer"), 200))
        assert await status_of("/new") == 404
        (folder / "route.yaml").write_text("host: [")
        _touch(folder / "route.yaml")
        await _until(lambda: _is(status_of("/newer"), 404))
        assert await status_of("/") == 200  # the others keep working
        (folder / "route.yaml").write_text(f"host: {HOST}\npath: /newer\nfile: a.pdf\n")
        _touch(folder / "route.yaml")
        await _until(lambda: _is(status_of("/newer"), 200))
        (folder / "route.yaml").unlink()
        await _until(lambda: _is(status_of("/newer"), 404))

        # A host name taken out of hosts: and put back
        paths.config_file.write_text(f"hosts: [{HOST}]\n")
        _touch(paths.config_file)
        await _until(lambda: _is(status_of("/", OTHER), 404))
        paths.config_file.write_text(f"hosts: [{HOST}, {OTHER}]\n")
        _touch(paths.config_file)
        await _until(lambda: _is(status_of("/", OTHER), 200))

        # A broken config.yaml keeps the last good one
        paths.config_file.write_text("hosts: [https://nope]\n")
        _touch(paths.config_file)
        await _until(lambda: _logged(caplog, "not reloaded"))
        assert await status_of("/", OTHER) == 200
        status = (await client.get("/api/status", headers={"Authorization": "Bearer api"})).json()
        assert status["config"]["error"] is not None and status["config"]["hosts"] == [HOST, OTHER]
        assert (await client.head("/healthz")).status_code == 200
        await _until(lambda: _exists(paths.counters_file))

    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        assert await task == 0
    assert "Stopping cloudflared" in caplog.text and "Stopped" in caplog.text
    assert "with cloudflared 2026.10.7, 2 host name(s), documents: " in caplog.text
    assert "routes/new-n3w1 is broken" in caplog.text and "Documents reloaded" in caplog.text
    assert status["tunnel"]["cloudflared_version"] == "2026.10.7"
    counts = json.loads(paths.counters_file.read_text())
    assert counts["catalogue-k3f9"] >= 2 and counts["other-0th3"] >= 2


async def _is(value: Awaitable[int], expected: int) -> bool:
    return await value == expected


async def _logged(caplog, text: str) -> bool:
    return text in caplog.text


async def _exists(path) -> bool:
    return bool(path.exists())


async def test_a_config_change_waits_until_it_settled(paths, monkeypatch, caplog):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    monkeypatch.setenv("WEB_PORT", str(free_port()))
    monkeypatch.setenv("RELOAD_SECONDS", "0.2")
    monkeypatch.setenv("CLOUDFLARED_BIN", str(FAKES_BIN / "cloudflared"))
    paths.config_file.write_text(f"hosts: [{HOST}]\n")
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(Application(EnvSettings(), paths).run())
    await _until(lambda: _logged(caplog, "Uvicorn running"), 10)
    paths.config_file.write_text(f"hosts: [{HOST}, {OTHER}]\n")
    _touch(paths.config_file)
    changed = time.monotonic()
    await _until(lambda: _logged(caplog, "Configuration reloaded"))
    # Read at the second check that saw it: at least one whole interval after the change
    assert time.monotonic() - changed >= 0.2
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        await task


async def test_run_warns_without_hosts(paths, monkeypatch, caplog):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    monkeypatch.setenv("WEB_PORT", str(free_port()))
    monkeypatch.setenv("CLOUDFLARED_BIN", str(FAKES_BIN / "cloudflared"))
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(Application(EnvSettings(), paths).run())
    await _until(lambda: _logged(caplog, "Uvicorn running"), 10)
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        await task
    assert "No host names" in caplog.text and "Status API off" in caplog.text
    # Every document's host name is missing from hosts:, so every one is reported broken
    assert "routes/catalogue-k3f9 is broken: host: docs.example.com is not one of hosts:" in (
        caplog.text
    )


def test_parse_helper_is_exported():
    assert parse_config_text("") == Config()


async def test_run_serves_and_reloads_the_list_pages(paths, monkeypatch, caplog):
    third = "third.example.net"
    port = free_port()
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    monkeypatch.setenv("WEB_PORT", str(port))
    monkeypatch.setenv("RELOAD_SECONDS", "0.05")
    monkeypatch.setenv("CLOUDFLARED_BIN", str(FAKES_BIN / "cloudflared"))
    paths.config_file.write_text(f"hosts: [{HOST}, {OTHER}, {third}]\n")
    paths.site_dir.mkdir()
    paths.pages_file.write_text(f"{third}:\n  title: First\n")
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(Application(EnvSettings(), paths).run())
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", headers={"Host": third}
    ) as client:

        async def page_says(text: str) -> bool:
            try:
                return text in (await client.get("/")).text
            except httpx.ConnectError:
                return False

        await _until(lambda: page_says("<h1>First</h1>"), 10)
        paths.pages_file.write_text(f"{third}:\n  title: Second\n")
        _touch(paths.pages_file)
        await _until(lambda: page_says("<h1>Second</h1>"))
        paths.pages_file.write_text(f"{third}:\n  title: ''\n")
        _touch(paths.pages_file)
        await _until(lambda: _logged(caplog, "List pages: 1 working, 1 broken"))
        assert await page_says("<h1>Second</h1>")  # the last good page stays
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        await task
    assert "List pages: 1 working, 0 broken" in caplog.text
    assert f"site/pages.yaml: {third}: title: must have 1 to 80 characters" in caplog.text


async def test_external_mode_starts_without_a_token_and_fetches_nothing(paths, monkeypatch, caplog):
    fetched: list[str] = []

    def fetch_data(self):
        fetched.append(self.uri)
        raise jwt.PyJWKClientConnectionError("no way out")

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fetch_data)
    port = free_port()
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_MODE", "external")
    monkeypatch.setenv("WEB_BIND", "127.0.0.1")
    monkeypatch.setenv("WEB_PORT", str(port))
    monkeypatch.setenv("API_TOKEN", "api")
    monkeypatch.setenv("CLOUDFLARED_BIN", str(FAKES_BIN / "missing"))  # never started
    paths.config_file.write_text(
        f"hosts: [{HOST}, {OTHER}]\naccess:\n  team_domain: t\n  audience: aud\n"
    )
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(Application(EnvSettings(), paths).run())
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", headers={"Host": HOST}
    ) as client:

        async def healthy() -> bool:
            try:
                return (await client.get("/healthz")).status_code == 200
            except httpx.ConnectError:
                return False

        await _until(healthy, 10)
        assert (await client.get("/")).status_code == 200
        status = (await client.get("/api/status", headers={"Authorization": "Bearer api"})).json()
        assert fetched == []  # nothing yet: no document with access: true was asked for
        assert (await client.get("/private")).status_code == 403  # no token: no fetch
        assert fetched == []
        token = {"Cf-Access-Jwt-Assertion": FakeKeys().token()}
        assert (await client.get("/private", headers=token)).status_code == 403  # no way out
        assert fetched == ["https://t.cloudflareaccess.com/cdn-cgi/access/certs"]
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        assert await task == 0
    assert status["tunnel"] == {
        "mode": "external",
        "state": "external",
        "cloudflared_version": None,
        "connections": None,
        "restarts": None,
        "last_exit_code": None,
        "last_error": None,
        "connected_since": None,
    }
    assert "without its own connector (TUNNEL_MODE=external)" in caplog.text
    assert "cloudflared" not in caplog.text.replace("its own connector", "")


async def test_external_mode_says_the_token_is_not_used(paths, monkeypatch, caplog):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_MODE", "external")
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    monkeypatch.setenv("WEB_BIND", "127.0.0.1")
    monkeypatch.setenv("WEB_PORT", str(free_port()))
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(Application(EnvSettings(), paths).run())
    await _until(lambda: _logged(caplog, "Uvicorn running"), 10)
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        await task
    assert caplog.text.count("TUNNEL_TOKEN is not used") == 1


async def test_one_bad_day_does_not_stop_the_reload(paths, monkeypatch, caplog):
    """PyYAML raises a plain ValueError for a day that does not exist. Uncaught, it ended the
    watcher without a line: nothing was reloaded after it, and the stop skipped the last save
    of the counters."""
    port = free_port()
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    monkeypatch.setenv("WEB_PORT", str(port))
    monkeypatch.setenv("RELOAD_SECONDS", "0.05")
    monkeypatch.setenv("CLOUDFLARED_BIN", str(FAKES_BIN / "cloudflared"))
    paths.config_file.write_text(f"hosts: [{HOST}]\n")
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(Application(EnvSettings(), paths).run())
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", headers={"Host": HOST}
    ) as client:

        async def status_of(path: str) -> int:
            try:
                return (await client.get(path)).status_code
            except httpx.ConnectError:
                return 0

        await _until(lambda: _is(status_of("/healthz"), 200), 10)
        bad_day = "since: 2026-02-30\n"
        write_document(
            paths,
            "dated-d4t3",
            f"host: {HOST}\npath: /dated\nfile: a.pdf\n{bad_day}",
            {"a.pdf": PDF},
        )
        await _until(lambda: _logged(caplog, "routes/dated-d4t3 is broken: route.yaml: not valid"))
        # The watcher is still there: what comes later is seen
        write_document(
            paths, "later-l4t3", {"host": HOST, "path": "/later", "file": "a.pdf"}, {"a.pdf": PDF}
        )
        await _until(lambda: _is(status_of("/later"), 200))
        paths.site_dir.mkdir()
        paths.pages_file.write_text(f"{HOST}:\n  title: T\n  {bad_day}")
        await _until(lambda: _logged(caplog, "site/pages.yaml: not valid YAML"))
        paths.config_file.write_text(f"hosts: [{HOST}]\n{bad_day}")
        _touch(paths.config_file)
        await _until(lambda: _logged(caplog, "config.yaml not reloaded"))
        folder = write_document(
            paths, "last-l4s7", {"host": HOST, "path": "/last", "file": "a.pdf"}, {"a.pdf": PDF}
        )
        await _until(lambda: _is(status_of("/last"), 200))
        assert folder.is_dir() and await status_of("/") == 200
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        assert await task == 0
    assert "Stopped" in caplog.text and "Cannot reload" not in caplog.text
    assert not any(record.exc_info for record in caplog.records)  # no traceback anywhere
    assert json.loads(paths.counters_file.read_text())["catalogue-k3f9"] >= 1


async def test_a_task_that_ended_on_an_error_does_not_take_the_last_save_with_it(
    paths, monkeypatch, caplog
):
    def dies(steps, failures):
        raise RuntimeError("the watcher died")

    monkeypatch.setattr("pdftunnel.app.reload_once", dies)
    port = free_port()
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    monkeypatch.setenv("WEB_PORT", str(port))
    monkeypatch.setenv("RELOAD_SECONDS", "0.05")
    monkeypatch.setenv("CLOUDFLARED_BIN", str(FAKES_BIN / "cloudflared"))
    paths.config_file.write_text(f"hosts: [{HOST}]\n")
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(Application(EnvSettings(), paths).run())
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", headers={"Host": HOST}
    ) as client:

        async def healthy() -> bool:
            try:
                return (await client.get("/healthz")).status_code == 200
            except httpx.ConnectError:
                return False

        await _until(healthy, 10)
        assert (await client.get("/")).status_code == 200  # one open to save
        await asyncio.sleep(0.2)  # the watcher has had its first check, and is gone
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        assert await task == 0
    assert (
        "The config-watch task had ended on an error: RuntimeError('the watcher died')"
        in caplog.text
    )
    assert "Stopped" in caplog.text
    assert json.loads(paths.counters_file.read_text()) == {"catalogue-k3f9": 1}


@pytest.mark.parametrize(
    ("trusted", "expected"), [("127.0.0.1", "203.0.113.9"), (None, "127.0.0.1")]
)
async def test_the_visitors_address_through_the_real_server(
    paths, monkeypatch, caplog, trusted, expected
):
    """The access log's address with the real server in the way: from a trusted proxy the last
    value of the header, from anyone else the sender."""
    port = free_port()
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_MODE", "external")
    monkeypatch.setenv("WEB_BIND", "127.0.0.1")
    monkeypatch.setenv("WEB_PORT", str(port))
    if trusted:
        monkeypatch.setenv("TRUSTED_PROXIES", trusted)
    paths.config_file.write_text(f"hosts: [{HOST}]\n")
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(Application(EnvSettings(), paths).run())
    base = f"http://127.0.0.1:{port}"
    async with httpx.AsyncClient(base_url=base, headers={"Host": HOST}) as client:

        async def healthy() -> bool:
            try:
                return (await client.get("/healthz")).status_code == 200
            except httpx.ConnectError:
                return False

        await _until(healthy, 10)
        sent = {"X-Forwarded-For": "198.51.100.1, 203.0.113.9"}
        assert (await client.get("/download", headers=sent)).status_code == 200
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        assert await task == 0
    lines = [r.getMessage() for r in caplog.records if r.name == "pdftunnel.access"]
    assert any(line.startswith(f"{expected} GET {HOST}/download 200 ") for line in lines), lines
