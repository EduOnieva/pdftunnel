"""`pdftunnel admin`: what it needs before it starts, and the process itself.

It speaks plain HTTP on its port. HTTPS, and "only from the private network", are the job of
whatever stands in front of it.
"""

import asyncio
import logging
import os
import signal
from pathlib import Path

import uvicorn

from pdftunnel import __version__
from pdftunnel.app import LiveState, WebStartError, reload_once
from pdftunnel.config import Config, ConfigError, ConfigWatcher, EnvSettings, load_config
from pdftunnel.panel.actions import ActionLog
from pdftunnel.panel.changes import housekeeping
from pdftunnel.panel.files import Writer
from pdftunnel.panel.limiter import SignInLimit
from pdftunnel.panel.pages import PanelDeps
from pdftunnel.panel.password import HashLineError, PasswordChecker, PasswordHash, parse_hash_line
from pdftunnel.panel.session import KEY_BYTES, SecretKeyError, Sessions, load_secret_key
from pdftunnel.panel.web import create_panel_app
from pdftunnel.paths import ConfigPaths
from pdftunnel.store import DocumentStore
from pdftunnel.web.middleware import AddressRule

log = logging.getLogger(__name__)

# An upload that is still arriving at the stop is cut after this; its part file goes away at
# the next start. So the panel always stops with exit code 0
STOP_GRACE_SECONDS = 5
DAY_SECONDS = 24 * 60 * 60.0


def _needs_panel_host(config: Config) -> list[str]:
    return [] if config.panel.host is not None else ["panel.host is not set in config.yaml"]


def _password_hash(env: EnvSettings) -> PasswordHash | str:
    """The parsed line, or what is wrong with it. The value itself is never part of the text."""
    if env.panel_password_hash is None:
        return "PANEL_PASSWORD_HASH is not set (make one with `pdftunnel hash-password`)"
    try:
        return parse_hash_line(env.panel_password_hash.get_secret_value())
    except HashLineError as exc:
        return f"PANEL_PASSWORD_HASH {exc}"


def _writable(folder: Path) -> bool:
    """Whether this user can write in `folder`, or could make it: for a folder that is not
    there yet, the nearest one above it decides."""
    while not folder.exists() and folder.parent != folder:
        folder = folder.parent
    return folder.is_dir() and os.access(folder, os.W_OK | os.X_OK)


def _make_folders(paths: ConfigPaths) -> None:
    """What `admin` owns. The modes are set here, not left to the umask: the public process,
    a backup and the owner must always be able to read a document."""
    for folder in (paths.routes_dir, paths.incoming_dir, paths.trash_dir, paths.panel_dir):
        try:
            if not folder.is_dir():
                folder.mkdir(parents=True)
                folder.chmod(0o755)
        except OSError:
            continue  # said below, with the user id, as a folder that is not writable


def admin_refusals(env: EnvSettings, paths: ConfigPaths, config: Config) -> list[str]:
    """Why `admin` would not start with this environment, one line each. It changes nothing
    on disk, so `check-config` can ask too."""
    problems = _needs_panel_host(config)
    password = _password_hash(env)
    if isinstance(password, str):
        problems.append(password)
    for name, folder in (("routes/", paths.routes_dir), ("panel/", paths.panel_dir)):
        if not _writable(folder):
            # In a container the user id is the first thing to look at
            problems.append(f"{name} is not writable by user {os.getuid()}")
    key = paths.secret_key_file
    try:
        if key.stat().st_size != KEY_BYTES or not os.access(key, os.R_OK):
            raise SecretKeyError
    except FileNotFoundError:
        pass  # made at the first start
    except (OSError, SecretKeyError):
        problems.append(
            f"panel/{key.name} cannot be read or is not {KEY_BYTES} bytes long: delete it and "
            "the panel makes a new one (every session ends)"
        )
    return problems


async def run_admin(env: EnvSettings, paths: ConfigPaths) -> int:
    config = load_config(paths)
    _make_folders(paths)
    problems = admin_refusals(env, paths, config)
    password = _password_hash(env)
    if problems or isinstance(password, str):
        raise ConfigError(problems)
    try:
        secret_key = load_secret_key(paths.secret_key_file)
    except SecretKeyError as exc:
        raise ConfigError([str(exc)]) from exc

    live = LiveState(paths, config, DocumentStore(paths.routes_dir))
    watcher = ConfigWatcher(paths, config, on_change=live.update, check=_needs_panel_host)
    deps = PanelDeps(
        source=live,
        paths=paths,
        sessions=Sessions(secret_key, password.line),
        checker=PasswordChecker(password),
        limit=SignInLimit(),
        actions=ActionLog(paths.actions_file),
        # Never Cloudflare's header by itself: nothing in front of the panel makes it true, and
        # a new value at every try would walk around the sign-in limit
        rule=AddressRule(trusted_proxies=env.trusted_proxies, header=env.client_ip_header),
        version=__version__,
        writer=Writer(paths),
        refresh=live.poll_documents,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            create_panel_app(deps),
            host=env.admin_bind,
            port=env.web_port,
            log_config=None,
            access_log=False,
            server_header=False,
            date_header=True,
            proxy_headers=False,
            timeout_graceful_shutdown=STOP_GRACE_SECONDS,
        )
    )
    log.info(
        "pdftunnel %s panel for %s, %d host name(s), documents: %s; on %s:%d, config %s",
        __version__,
        config.panel.host,
        len(config.hosts),
        live.documents.summary(),
        env.admin_bind,
        env.web_port,
        paths.config_file,
    )

    def poll_config() -> None:
        watcher.poll()
        live.set_error(watcher.last_error)

    steps = (
        ("config.yaml", poll_config),
        ("routes/", live.poll_documents),
        ("site/pages.yaml", live.poll_pages),
    )

    async def watch() -> None:
        failures: dict[str, str] = {}
        while True:
            await asyncio.sleep(env.reload_seconds)
            reload_once(steps, failures)

    async def daily() -> None:
        start = True
        while True:
            try:
                await housekeeping(deps, start=start)
            except Exception:
                # As for the reload: said once, and tomorrow's run still happens
                log.exception("The clean-up of the trash failed; the next one is in a day")
            start = False
            await asyncio.sleep(DAY_SECONDS)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _note_signal, server, sig)
    tasks = [
        asyncio.create_task(watch(), name="panel-watch"),
        asyncio.create_task(daily(), name="panel-daily"),
    ]
    try:
        try:
            await server.serve()
        except SystemExit as exc:
            raise WebStartError(f"web server exited with {exc.code}") from exc
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        log.info("Stopped")
    return 0


def _note_signal(server: uvicorn.Server, sig: int) -> None:
    log.debug("Signal %s", signal.Signals(sig).name)
    server.should_exit = True
