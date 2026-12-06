"""What the web layer needs from the rest of the application, as protocols."""

from pathlib import Path
from typing import Protocol

from pdftunnel.access import AccessVerifier
from pdftunnel.config.pages import Page
from pdftunnel.config.schema import Config
from pdftunnel.serve import Counters, RouteTable
from pdftunnel.store import Documents
from pdftunnel.tunnel import TunnelStatus
from pdftunnel.web.middleware import AddressRule


class ConfigSource(Protocol):
    """The configuration and the documents in use right now; they change under hot reload."""

    @property
    def config(self) -> Config: ...
    @property
    def documents(self) -> Documents: ...
    @property
    def routes(self) -> RouteTable: ...
    @property
    def verifier(self) -> AccessVerifier | None: ...
    @property
    def config_error(self) -> str | None: ...
    def page(self, host: str) -> Page | None:
        """The list page of a host name, when it has a working one."""
        ...

    def page_hosts(self) -> list[str]:
        """The host names with a working list page."""
        ...


class TunnelSource(Protocol):
    @property
    def status(self) -> TunnelStatus: ...


class WebDeps(Protocol):
    @property
    def source(self) -> ConfigSource: ...
    @property
    def tunnel(self) -> TunnelSource: ...
    @property
    def counters(self) -> Counters: ...
    @property
    def version(self) -> str: ...
    @property
    def api_token(self) -> str | None: ...
    @property
    def address_rule(self) -> AddressRule:
        """How the access log finds the visitor's address."""
        ...

    @property
    def site_dir(self) -> Path: ...
    @property
    def custom_css(self) -> str | None:
        """Path of the operator's stylesheet, when the file exists."""
        ...
