"""The service: the web server, the tunnel, the watcher of the configuration and the documents,
and the counters, started together and stopped in order."""

import asyncio
import contextlib
import logging
import signal
from dataclasses import dataclass
from pathlib import Path

import uvicorn

from pdftunnel import __version__
from pdftunnel.access import AccessVerifier
from pdftunnel.config import Config, ConfigError, ConfigWatcher, EnvSettings, load_config
from pdftunnel.config.pages import Page, SitePages
from pdftunnel.paths import ConfigPaths
from pdftunnel.serve import Counters, RouteTable
from pdftunnel.store import Documents, DocumentStore
from pdftunnel.tunnel import TunnelSupervisor
from pdftunnel.web import create_app

log = logging.getLogger(__name__)

COUNTERS_FLUSH_SECONDS = 60.0


class WebStartError(Exception):
    """The web server could not start, usually a port in use."""


class LiveState:
    """The configuration and the documents in use, swapped as a whole when something changes."""

    def __init__(self, paths: ConfigPaths, config: Config, store: DocumentStore) -> None:
        self._paths = paths
        self._store = store
        self._config = config
        self._verifier = self._build_verifier(config)
        self._error: str | None = None
        store.scan()
        self._documents = Documents()
        self._routes = RouteTable(paths.routes_dir, (), ())
        self._rebuild()
        self._pages = SitePages(paths.pages_file, paths.site_dir)
        self._pages.load(config)

    @staticmethod
    def _build_verifier(config: Config) -> AccessVerifier | None:
        return AccessVerifier(config.access) if config.access.is_configured else None

    def _rebuild(self) -> None:
        documents = self._store.resolve(self._config)
        self._store.report(documents)
        self._documents = documents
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
        """Look at routes/ and take what changed. Returns whether anything did."""
        if not self._store.scan():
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
    tunnel: TunnelSupervisor
    counters: Counters
    version: str
    api_token: str | None
    paths: ConfigPaths

    @property
    def site_dir(self) -> Path:
        return self.paths.site_dir

    @property
    def custom_css(self) -> str | None:
        return str(self.paths.custom_css) if self.paths.custom_css.is_file() else None


class Application:
    def __init__(self, env: EnvSettings, paths: ConfigPaths) -> None:
        self.env = env
        self.paths = paths

    async def run(self) -> int:
        env = self.env
        if env.tunnel_token is None:
            raise ConfigError(
                ["TUNNEL_TOKEN is not set: the token of the Cloudflare Tunnel is required"]
            )
        config = load_config(self.paths)
        if not config.hosts:
            log.warning(
                'No host names in %s: every request will be "not found"', self.paths.config_file
            )
        live = LiveState(self.paths, config, DocumentStore(self.paths.routes_dir))
        watcher = ConfigWatcher(self.paths, config, on_change=live.update)
        counters = Counters(self.paths.counters_file)
        counters.load()
        supervisor = TunnelSupervisor(env.cloudflared_bin, env.tunnel_token)
        cloudflared_version = await supervisor.read_version()
        if env.api_token is None and not config.access.is_configured:
            log.info("Status API off: set API_TOKEN to enable /api/status")

        deps = Deps(
            source=live,
            tunnel=supervisor,
            counters=counters,
            version=__version__,
            api_token=env.api_token.get_secret_value() if env.api_token else None,
            paths=self.paths,
        )
        app = create_app(deps)
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host=env.web_bind,
                port=env.web_port,
                log_config=None,
                access_log=False,
                server_header=False,
                date_header=True,
                proxy_headers=False,
            )
        )
        log.info(
            "pdftunnel %s with cloudflared %s, %d host name(s), documents: %s; on %s:%d, config %s",
            __version__,
            cloudflared_version or "(unknown version)",
            len(config.hosts),
            live.documents.summary(),
            env.web_bind,
            env.web_port,
            self.paths.config_file,
        )

        async def watch() -> None:
            while True:
                await asyncio.sleep(env.reload_seconds)
                watcher.poll()
                live.set_error(watcher.last_error)
                live.poll_documents()
                live.poll_pages()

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
            asyncio.create_task(coro, name=name)
            for name, coro in (
                ("tunnel", supervisor.run()),
                ("config-watch", watch()),
                ("counters", flush()),
            )
        ]
        try:
            await self._serve(server)
        finally:
            await supervisor.stop()
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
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
