"""Environment variables: the process settings and the secrets.

`FILE__<VAR>` names a file whose contents become the value (the linuxserver convention for
Docker secrets) and beats a plain `<VAR>`. Secrets never land in `config.yaml`.
"""

import ipaddress
import os
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, NoDecode, PydanticBaseSettingsSource, SettingsConfigDict

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
FILE_PREFIX = "FILE__"
LOOPBACK = "127.0.0.1"
EVERY_ADDRESS = "0.0.0.0"  # noqa: S104 - in a container, behind whatever stands in front

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


class TunnelMode(StrEnum):
    BUILTIN = "builtin"  # `run` starts and supervises its own cloudflared
    EXTERNAL = "external"  # a shared connector or a reverse proxy carries the requests in


def _network(item: str) -> IPNetwork:
    """One item of TRUSTED_PROXIES: an address, or a network under its own first address."""
    problem = f"{item!r} is not an address or a network such as 172.30.0.0/24"
    if "%" in item:
        raise ValueError(problem)  # a zone (fe80::1%eth0) is free text after the %
    try:
        whole = ipaddress.ip_network(item, strict=False)
        address = ipaddress.ip_interface(item).ip
    except ValueError as exc:
        raise ValueError(problem) from exc
    if address != whole.network_address:
        # Taken as the network, it would quietly trust every other address in it
        raise ValueError(
            f"{item!r} is one address inside a network: write {address} for that address, or "
            f"{whole} for the whole network"
        )
    return whole


class FileEnvSource(PydanticBaseSettingsSource):
    """Reads `FILE__<FIELD>` variables and substitutes the named file's contents."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        path = os.environ.get(FILE_PREFIX + field_name.upper())
        if path is None:
            return None, field_name, False
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ValueError(
                f"{FILE_PREFIX}{field_name.upper()} points to an unreadable file: {exc}"
            ) from exc
        return value, field_name, False

    def __call__(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for field_name, field in self.settings_cls.model_fields.items():
            value, key, _ = self.get_field_value(field, field_name)
            if value is not None:
                values[key] = value
        return values


class EnvSettings(BaseSettings):
    """Everything the container reads from its environment."""

    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    config_dir: Path = Path("/config")
    tunnel_mode: TunnelMode = TunnelMode.BUILTIN
    # Unset: loopback for `run` with its own cloudflared, the only thing that must reach it;
    # every address otherwise, where something else carries the requests in
    web_bind: str | None = None
    web_port: int = Field(8080, ge=0, le=65535)  # 0 lets the OS pick a port
    # Plain text with commas, not JSON: NoDecode keeps pydantic-settings from parsing it
    trusted_proxies: Annotated[tuple[IPNetwork, ...], NoDecode] = ()
    client_ip_header: str = "x-forwarded-for"
    tunnel_token: SecretStr | None = None
    # The line `pdftunnel hash-password` prints; `admin` needs it, through FILE__ as a rule
    panel_password_hash: SecretStr | None = None
    api_token: SecretStr | None = Field(None, description="Bearer token that enables /api/status")
    cloudflared_bin: Path = Path("/usr/local/bin/cloudflared")
    reload_seconds: float = Field(2.0, gt=0, description="How often config.yaml is checked")
    log_level: str = "INFO"
    tz: str = "Etc/UTC"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings, FileEnvSource(settings_cls), env_settings)

    @field_validator("log_level")
    @classmethod
    def known_log_level(cls, value: str) -> str:
        upper = value.strip().upper()
        if upper not in LOG_LEVELS:
            raise ValueError(f"must be one of {', '.join(LOG_LEVELS)}")
        return upper

    @field_validator("tz")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("is not a known IANA timezone") from exc
        return value

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def comma_separated(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        return tuple(_network(item) for item in (part.strip() for part in value.split(",")) if item)

    @field_validator("client_ip_header")
    @classmethod
    def header_name(cls, value: str) -> str:
        name = value.strip().lower()
        if not name or not all(c.isalnum() or c in "-_" for c in name) or not name.isascii():
            raise ValueError("must be a header name such as x-forwarded-for")
        return name

    @property
    def run_bind(self) -> str:
        """Where `run` listens."""
        if self.web_bind:
            return self.web_bind
        return LOOPBACK if self.tunnel_mode is TunnelMode.BUILTIN else EVERY_ADDRESS

    @property
    def admin_bind(self) -> str:
        """Where `admin` listens: plain HTTP, behind whatever stands in front of it."""
        return self.web_bind or EVERY_ADDRESS

    @field_validator("tunnel_token", "api_token", "panel_password_hash")
    @classmethod
    def non_empty_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().strip():
            return None
        return value
