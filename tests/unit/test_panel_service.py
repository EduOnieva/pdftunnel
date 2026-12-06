import asyncio
import logging
import os
import signal
import socket
import stat

import httpx
import pytest

from pdftunnel.config import ConfigError, EnvSettings
from pdftunnel.panel import run_admin
from pdftunnel.panel.password import hash_password
from tests.conftest import HOST, OTHER, PDF, write_document

pytestmark = pytest.mark.usefixtures("clean_env")

PASSWORD = "correct horse battery staple"
LINE = hash_password(PASSWORD, salt=b"0123456789abcdef")


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port: int = sock.getsockname()[1]
    sock.close()
    return port


async def _until(check, seconds: float = 10) -> None:
    async with asyncio.timeout(seconds):
        while not await check():
            await asyncio.sleep(0.05)


def _touch(file) -> None:
    info = file.stat()
    os.utime(file, ns=(info.st_atime_ns, info.st_mtime_ns + 10**9))


async def test_admin_starts_serves_reloads_and_stops(paths, monkeypatch, caplog):
    port = free_port()
    panel = f"localhost:{port}"
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("PANEL_PASSWORD_HASH", LINE)
    monkeypatch.setenv("WEB_BIND", "127.0.0.1")
    monkeypatch.setenv("WEB_PORT", str(port))
    monkeypatch.setenv("RELOAD_SECONDS", "0.05")
    # Set, valid and of no use to the panel: it starts no tunnel and reads neither
    monkeypatch.setenv("TUNNEL_MODE", "external")
    monkeypatch.setenv("TUNNEL_TOKEN", "unused")
    paths.config_file.write_text(f"hosts: [{HOST}]\npanel:\n  host: {panel}\n")
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(run_admin(EnvSettings(), paths))
    async with httpx.AsyncClient(base_url=f"http://{panel}") as client:

        async def healthy() -> bool:
            try:
                return (await client.get("/healthz")).status_code == 200
            except httpx.ConnectError:
                return False

        await _until(healthy)
        # What admin owns was made, with the modes the public process and a backup can read
        for folder in (paths.routes_dir, paths.incoming_dir, paths.trash_dir, paths.panel_dir):
            assert folder.is_dir()
        assert stat.S_IMODE(paths.trash_dir.stat().st_mode) == 0o755
        assert stat.S_IMODE(paths.secret_key_file.stat().st_mode) == 0o600
        assert not paths.state_dir.exists()  # state/ is run's, not the panel's

        assert (await client.get("/")).status_code == 303
        signed_in = await client.post("/login", data={"password": PASSWORD})
        assert signed_in.status_code == 303
        cookie = signed_in.headers["set-cookie"].split(";")[0]
        signed = {"Cookie": cookie}  # by hand: the cookie is Secure, and this is plain http
        page = await client.get("/", headers=signed)
        assert page.status_code == 200 and "catalogue-k3f9" in page.text

        async def page_has(text: str) -> bool:
            return text in (await client.get("/", headers=signed)).text

        # A document made by hand appears without a restart
        write_document(
            paths, "new-n3w1", {"host": HOST, "path": "/new", "file": "a.pdf"}, {"a.pdf": PDF}
        )
        await _until(lambda: page_has("new-n3w1"))
        # A new host name appears too
        paths.config_file.write_text(f"hosts: [{HOST}, {OTHER}]\npanel:\n  host: {panel}\n")
        _touch(paths.config_file)
        await _until(lambda: page_has(f"<h2>{OTHER}"))
        # An edit that takes panel.host away is a broken edit: the panel keeps answering
        paths.config_file.write_text(f"hosts: [{HOST}]\n")
        _touch(paths.config_file)

        async def logged() -> bool:
            return "config.yaml not reloaded" in caplog.text

        await _until(logged)
        assert (await client.get("/", headers=signed)).status_code == 200
        assert await page_has(f"<h2>{OTHER}")  # the last good configuration stays
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        assert await task == 0
    assert f"panel for {panel}, 1 host name(s)" in caplog.text
    assert "List pages: 0 working, 0 broken" in caplog.text
    assert "panel.host is not set in config.yaml" in caplog.text
    assert "Stopped" in caplog.text and "cloudflared" not in caplog.text
    assert LINE not in caplog.text and PASSWORD not in caplog.text


async def test_sessions_survive_a_restart_and_end_with_the_key(paths, monkeypatch):
    """The key is in panel/secret.key: the same file and the same password, the same sessions."""
    from pdftunnel.panel.session import Sessions, load_secret_key

    paths.panel_dir.mkdir()
    first = Sessions(load_secret_key(paths.secret_key_file), LINE)
    value, _ = first.issue(7)
    again = Sessions(load_secret_key(paths.secret_key_file), LINE)
    assert again.read(value) is not None
    paths.secret_key_file.unlink()
    assert Sessions(load_secret_key(paths.secret_key_file), LINE).read(value) is None


async def test_a_port_in_use_is_a_start_error(paths, monkeypatch):
    from pdftunnel.app import WebStartError

    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("PANEL_PASSWORD_HASH", LINE)
    monkeypatch.setenv("WEB_BIND", "127.0.0.1")
    monkeypatch.setenv("WEB_PORT", str(taken.getsockname()[1]))
    paths.config_file.write_text(f"hosts: [{HOST}]\npanel:\n  host: files.example.com\n")
    try:
        with pytest.raises(WebStartError):
            await run_admin(EnvSettings(), paths)
    finally:
        taken.close()


async def test_refusals_come_before_anything_is_started(paths, monkeypatch):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(f"hosts: [{HOST}]\n")
    with pytest.raises(ConfigError) as info:
        await run_admin(EnvSettings(), paths)
    assert len(info.value.problems) == 2
    assert not paths.secret_key_file.exists()  # no key is made for a panel that will not start


async def test_a_clean_up_that_fails_does_not_end_the_panel(paths, monkeypatch, caplog):
    """An error nothing expected in the clean-up is said once; the panel goes on."""

    async def broken(deps, start=False):
        raise RuntimeError("an odd folder")

    monkeypatch.setattr("pdftunnel.panel.service.housekeeping", broken)
    port = free_port()
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("PANEL_PASSWORD_HASH", LINE)
    monkeypatch.setenv("WEB_BIND", "127.0.0.1")
    monkeypatch.setenv("WEB_PORT", str(port))
    paths.config_file.write_text(f"hosts: [{HOST}]\npanel:\n  host: localhost:{port}\n")
    caplog.set_level(logging.INFO)
    task = asyncio.create_task(run_admin(EnvSettings(), paths))
    async with httpx.AsyncClient(base_url=f"http://localhost:{port}") as client:

        async def healthy() -> bool:
            try:
                return (await client.get("/healthz")).status_code == 200
            except httpx.ConnectError:
                return False

        await _until(healthy)
        assert (await client.get("/login")).status_code == 200
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(10):
        assert await task == 0
    assert "The clean-up of the trash failed; the next one is in a day" in caplog.text
    assert "RuntimeError: an odd folder" in caplog.text and "Stopped" in caplog.text
