"""The service: the web server, the tunnel, the watcher of the configuration and the documents,
and the counters, started together and stopped in order."""

import asyncio
import logging
import signal
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import uvicorn

from pdftunnel import __version__
from pdftunnel.access import AccessVerifier
from pdftunnel.config import Config, ConfigError, ConfigWatcher, EnvSettings, load_config
from pdftunnel.config.env import TunnelMode
from pdftunnel.config.pages import Page, SitePages
from pdftunnel.paths import ConfigPaths
from pdftunnel.serve import Counters, RouteTable, site_picture
from pdftunnel.store import Documents, DocumentStore, utc_now
from pdftunnel.tunnel import ExternalTunnel, TunnelSupervisor
from pdftunnel.web import create_app
from pdftunnel.web.middleware import AddressRule

log = logging.getLogger(__name__)

COUNTERS_FLUSH_SECONDS = 60.0


class WebStartError(Exception):
    """The web server could not start, usually a port in use."""


Step = tuple[str, Callable[[], object]]


def reload_once(steps: Sequence[Step], failures: dict[str, str]) -> None:
    """One check of everything that is watched. The reload never stops: a step that fails in a
    way nothing expected is logged once, the other steps still run, what is in use stays, and
    the next check tries again. `failures` remembers what was said, from one check to the next.
    """
    for name, step in steps:
        try:
            step()
        except Exception as exc:
            problem = f"{type(exc).__name__}: {exc}"
            if failures.get(name) != problem:
                log.exception("Cannot reload %s; what is in use stays", name)
            failures[name] = problem
        else:
            failures.pop(name, None)


class LiveState:
    """The configuration and the documents in use, swapped as a whole when something changes."""

    def __init__(
        self,
        paths: ConfigPaths,
        config: Config,
        store: DocumentStore,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._paths = paths
        self._store = store
        self._config = config
        self._now = now
        # When the first waiting document starts: nothing on disk changes at that moment, so
        # the watcher asks the clock at every check
        self._next_start: datetime | None = None
        self._verifier = self._build_verifier(config)
        self._error: str | None = None
        store.scan()
        self._documents = Documents()
        self._routes = RouteTable(paths.routes_dir, (), ())
        self._rebuild()
        self._pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        self._pages.load(config)

    @staticmethod
    def _build_verifier(config: Config) -> AccessVerifier | None:
        return AccessVerifier(config.access) if config.access.is_configured else None

    def _rebuild(self) -> None:
        waited = {entry.id for entry in self._documents.entries if entry.waiting}
        documents = self._store.resolve(self._config, self._now())
        self._store.report(documents)
        for entry in documents.entries:
            started = entry.document.starts_on if entry.document is not None else None
            # Only what the clock opened: one that was switched on by hand has no time left
            if entry.id in waited and entry.served and started is not None:
                log.info(
                    "routes/%s is switched on: its time has come (starts_on %s)",
                    entry.id,
                    f"{started:%Y-%m-%dT%H:%M:%SZ}",
                )
        self._documents = documents
        self._next_start = documents.next_start
        self._routes = RouteTable(self._paths.routes_dir, self._config.hosts, documents.entries)

    def update(self, config: Config) -> None:
        """A new config.yaml. Documents are checked again when what they depend on changed."""
        previous = self._config
        self._config = config
        if config.access != previous.access:
            self._verifier = self._build_verifier(config)
        if config.host_set != previous.host_set or config.access != previous.access:
            self._rebuild()
            log.info("Documents reloaded: %s", self._documents.summary())
        if config.host_set != previous.host_set:
            self._pages.recheck(config)

    def poll_documents(self) -> bool:
        """Look at routes/ and take what changed, and what a time that has come changes: a
        document with `starts_on` opens here, at the first check after its moment, with no
        file touched. Returns whether anything changed."""
        changed = self._store.scan()
        due = self._next_start is not None and self._now() >= self._next_start
        if not changed and not due:
            return False
        self._rebuild()
        log.info("Documents reloaded: %s", self._documents.summary())
        return True

    def poll_pages(self) -> bool:
        """Read site/pages.yaml again once a change has settled."""
        return self._pages.poll(self._config)

    def page(self, host: str) -> Page | None:
        return self._pages.get(host)

    def page_hosts(self) -> list[str]:
        return sorted(self._pages.pages)

    def set_error(self, message: str | None) -> None:
        self._error = message

    @property
    def config(self) -> Config:
        return self._config

    @property
    def documents(self) -> Documents:
        return self._documents

    @property
    def routes(self) -> RouteTable:
        return self._routes

    @property
    def verifier(self) -> AccessVerifier | None:
        return self._verifier

    @property
    def config_error(self) -> str | None:
        return self._error


@dataclass
class Deps:
    source: LiveState
    tunnel: TunnelSupervisor | ExternalTunnel
    counters: Counters
    version: str
    api_token: str | None
    paths: ConfigPaths
    address_rule: AddressRule

    @property
    def site_dir(self) -> Path:
        return self.paths.site_dir

    @property
    def custom_css(self) -> str | None:
        stylesheet = self.paths.stylesheet()
        return str(stylesheet) if stylesheet is not None else None


class Application:
    def __init__(self, env: EnvSettings, paths: ConfigPaths) -> None:
        self.env = env
        self.paths = paths

    async def run(self) -> int:
        env = self.env
        builtin = env.tunnel_mode is TunnelMode.BUILTIN
        if builtin and env.tunnel_token is None:
            raise ConfigError(
                ["TUNNEL_TOKEN is not set: the token of the Cloudflare Tunnel is required"]
            )
        if not builtin and env.tunnel_token is not None:
            log.info("TUNNEL_TOKEN is not used: with TUNNEL_MODE=external no cloudflared starts")
        config = load_config(self.paths)
        if not config.hosts:
            log.warning(
                'No host names in %s: every request will be "not found"', self.paths.config_file
            )
        live = LiveState(self.paths, config, DocumentStore(self.paths.routes_dir))
        watcher = ConfigWatcher(self.paths, config, on_change=live.update)
        counters = Counters(self.paths.counters_file)
        counters.load()
        supervisor = (
            TunnelSupervisor(env.cloudflared_bin, env.tunnel_token)
            if builtin and env.tunnel_token is not None
            else None
        )
        if supervisor is not None:
            version = await supervisor.read_version()
            connector = f"with cloudflared {version or '(unknown version)'}"
        else:
            connector = "without its own connector (TUNNEL_MODE=external)"
        if env.api_token is None and not config.access.is_configured:
            log.info("Status API off: set API_TOKEN to enable /api/status")

        deps = Deps(
            source=live,
            tunnel=supervisor if supervisor is not None else ExternalTunnel(),
            counters=counters,
            version=__version__,
            api_token=env.api_token.get_secret_value() if env.api_token else None,
            paths=self.paths,
            address_rule=AddressRule(
                # 1.x's rule only for its own connector with no proxy in front
                cloudflare=builtin and not env.trusted_proxies,
                trusted_proxies=env.trusted_proxies,
                header=env.client_ip_header,
            ),
        )
        app = create_app(deps)
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host=env.run_bind,
                port=env.web_port,
                log_config=None,
                access_log=False,
                server_header=False,
                date_header=True,
                proxy_headers=False,
            )
        )
        log.info(
            "pdftunnel %s %s, %d host name(s), documents: %s; on %s:%d, config %s",
            __version__,
            connector,
            len(config.hosts),
            live.documents.summary(),
            env.run_bind,
            env.web_port,
            self.paths.config_file,
        )

        def poll_config() -> None:
            watcher.poll()
            live.set_error(watcher.last_error)

        steps: tuple[Step, ...] = (
            ("config.yaml", poll_config),
            ("routes/", live.poll_documents),
            ("site/pages.yaml", live.poll_pages),
        )

        async def watch() -> None:
            failures: dict[str, str] = {}
            while True:
                await asyncio.sleep(env.reload_seconds)
                reload_once(steps, failures)

        async def flush() -> None:
            while True:
                await asyncio.sleep(COUNTERS_FLUSH_SECONDS)
                counters.save()

        # uvicorn installs its own SIGTERM/SIGINT handlers while serving and re-raises the
        # signal afterwards with the previous handler restored. With these in place first, the
        # re-raised signal is ours and the shutdown below completes instead of killing us
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, _note_signal, server, sig)

        tasks = [
            asyncio.create_task(watch(), name="config-watch"),
            asyncio.create_task(flush(), name="counters"),
        ]
        if supervisor is not None:
            tasks.append(asyncio.create_task(supervisor.run(), name="tunnel"))
        try:
            await self._serve(server)
        finally:
            try:
                if supervisor is not None:
                    await supervisor.stop()
                for task in tasks:
                    task.cancel()
                # A task that had ended with an error must not take the last save with it
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for task, result in zip(tasks, results, strict=True):
                    if isinstance(result, Exception):
                        log.error("The %s task had ended on an error: %r", task.get_name(), result)
            finally:
                counters.save()
                log.info("Stopped")
        return 0

    @staticmethod
    async def _serve(server: uvicorn.Server) -> None:
        try:
            await server.serve()
        except SystemExit as exc:
            raise WebStartError(f"web server exited with {exc.code}") from exc


def _note_signal(server: uvicorn.Server, sig: int) -> None:
    log.debug("Signal %s", signal.Signals(sig).name)
    server.should_exit = True
