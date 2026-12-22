"""Fakes for the web layer's protocols."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from pdftunnel.access import AccessVerifier
from pdftunnel.config.pages import Page, SitePages
from pdftunnel.config.schema import Config
from pdftunnel.paths import ConfigPaths
from pdftunnel.serve import Counters, RouteTable, site_picture
from pdftunnel.store import Documents, DocumentStore, utc_now
from pdftunnel.tunnel import TunnelState, TunnelStatus
from pdftunnel.web.middleware import AddressRule


class FakeTunnel:
    def __init__(self, state: TunnelState = TunnelState.CONNECTED) -> None:
        self.state = state

    @property
    def status(self) -> TunnelStatus:
        connected = self.state is TunnelState.CONNECTED
        return TunnelStatus(
            state=self.state,
            connections=2 if connected else 0,
            restarts=0,
            last_exit_code=None,
            last_error=None,
            connected_since=datetime(2026, 1, 1, tzinfo=UTC) if connected else None,
            version="2026.10.7",
        )


class FakeSource:
    """The real store and table over the test folder, rebuilt on demand."""

    def __init__(
        self,
        paths: ConfigPaths,
        config: Config,
        verifier: AccessVerifier | None = None,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.now = now
        self.paths = paths
        self.verifier = verifier
        self.config_error: str | None = None
        self.config = config
        self.documents = Documents()
        self.routes = RouteTable(paths.routes_dir, (), ())
        self.reconfigure(config)

    def reconfigure(self, config: Config | None = None) -> None:
        """Take a new configuration, and what is on disk now."""
        if config is not None:
            self.config = config
        store = DocumentStore(self.paths.routes_dir)
        store.scan()
        self.documents = store.resolve(self.config, self.now())
        self.routes = RouteTable(self.paths.routes_dir, self.config.hosts, self.documents.entries)
        self.pages = SitePages(self.paths.pages_file, self.paths.site_dir, site_picture)
        self.pages.load(self.config)

    def page(self, host: str) -> Page | None:
        return self.pages.get(host)

    def page_hosts(self) -> list[str]:
        return sorted(self.pages.pages)


@dataclass
class FakeDeps:
    source: FakeSource
    tunnel: FakeTunnel
    counters: Counters
    version: str = "test"
    api_token: str | None = None
    custom_css: str | None = None
    extra: dict[str, str] = field(default_factory=dict)
    # As `run` with its own connector and no trusted proxies: 1.x's rule
    address_rule: AddressRule = field(default_factory=lambda: AddressRule(cloudflare=True))

    @property
    def site_dir(self) -> Path:
        return self.source.paths.site_dir
