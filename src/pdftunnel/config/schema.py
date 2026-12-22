"""The shape of `config.yaml` (the general settings) and of `route.yaml` (one document).

Each document lives in its own folder under `routes/` and belongs to one of the host names
that `config.yaml` lists. Nothing in a document's folder but the file it names is served.
"""

import re
import unicodedata
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Any, Self
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

# The application's own URLs. A document on one of them would be shadowed, so it is refused.
RESERVED_PREFIXES = ("/healthz", "/api", "/_pdftunnel")
ROUTE_FILE = "route.yaml"
_FILENAME_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f/\\"]')
_HOST_NAME = re.compile(r"[a-z0-9.-]{1,253}")
# Line breaks and control characters, including the Unicode ones a phone keyboard can send
_NOT_ONE_LINE = frozenset({"Cc", "Zl", "Zp"})


class Disposition(StrEnum):
    INLINE = "inline"  # the browser shows the PDF, with a download button of its own
    ATTACHMENT = "attachment"  # the browser saves it


class Language(StrEnum):
    EN = "en"
    ES = "es"


def normalise_url_path(raw: str, *, folder: bool) -> str:
    """Clean a configured URL path: one leading slash, no empty or dot segments, a trailing
    slash exactly when it names a folder."""
    if not raw.startswith("/"):
        raise ValueError("must start with /")
    # Every control character, as the message says; 1.x only looked for NUL. A path with a line
    # break in it could never be served: the router refuses such an address before the matching
    if any(char in "?#" or unicodedata.category(char) == "Cc" for char in raw):
        raise ValueError("must not contain ?, # or control characters")
    segments = raw.strip("/").split("/") if raw.strip("/") else []
    for segment in segments:
        if segment in ("", ".", ".."):
            raise ValueError("must not contain empty, . or .. segments")
    path = "/" + "/".join(segments)
    if folder and path != "/":
        path += "/"
    return path


def check_host_name(raw: str) -> str:
    """A public host name as a browser sends it: lower case, ASCII, no scheme, port or path."""
    # Checked before lower(): a few non-ASCII letters lower-case into ASCII ones
    if not raw.isascii():
        raise ValueError(
            "write a name with other letters in its ASCII form (xn--...), as a browser sends it"
        )
    # The dot a name written in full ends with is dropped, as it is from a request's Host
    # header: both spellings are one name
    host = raw.strip().lower().removesuffix(".")
    if not _HOST_NAME.fullmatch(host):
        raise ValueError(
            "must be a host name such as docs.example.com, without scheme, port or path"
        )
    return host


def split_panel_host(raw: str) -> tuple[str, int | None]:
    """`files.example.com` or `localhost:8081`: the name and the port, if one is given."""
    name, sep, port = raw.rpartition(":")
    if not sep or not port.isdigit():
        return check_host_name(raw), None
    if not 1 <= int(port) <= 65535:
        raise ValueError("the port after : must be a number from 1 to 65535")
    return check_host_name(name), int(port)


def check_one_line(value: str, *, longest: int) -> str:
    """A text shown to people: one line, no control characters, 1 to `longest` characters."""
    text = value.strip()
    if any(unicodedata.category(char) in _NOT_ONE_LINE for char in text):
        raise ValueError("must be one line without control characters")
    if not 1 <= len(text) <= longest:
        raise ValueError(f"must have 1 to {longest} characters")
    return text


def check_https_url(value: str, *, longest: int = 500) -> str:
    """An address to another site: https, a host, no white space."""
    if len(value) > longest:
        raise ValueError(f"must have at most {longest} characters")
    if any(char.isspace() or unicodedata.category(char) == "Cc" for char in value):
        raise ValueError("must not contain white space or control characters")
    if not value.startswith("https://"):
        raise ValueError("must start with https://")
    try:
        host = urlsplit(value).hostname
    except ValueError as exc:
        raise ValueError(f"is not a valid address: {exc}") from exc
    if not host:
        raise ValueError("must have a host name after https://")
    return value


def check_name_in_folder(raw: str) -> str:
    """A file or folder name inside the document's own folder: one plain name, no dotfile."""
    if not raw or raw.strip() != raw:
        raise ValueError("must not be empty or have surrounding spaces")
    if "/" in raw or "\\" in raw:
        raise ValueError("must be a plain name in the document's folder, without a slash")
    if raw.startswith("."):
        raise ValueError("must not start with a dot")
    if any(unicodedata.category(char) == "Cc" for char in raw):
        raise ValueError("must not contain control characters")
    return raw


def _as_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    # YAML turns an unquoted time into a datetime, a day alone into a date, and leaves a quoted
    # one as text. A day alone is that day at 00:00, with or without quotes
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime(value.year, value.month, value.day, tzinfo=UTC)
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError('must be a time such as "2026-12-03T10:12:00Z"') from exc
    else:
        raise ValueError('must be a time such as "2026-12-03T10:12:00Z"')
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    try:
        return moment.astimezone(UTC)
    except OverflowError as exc:
        # The first or the last day of the calendar, with an offset that leaves it. Raised as
        # it is, it would not be a broken document: it would end the reading of them all
        raise ValueError("is outside the calendar once it is brought to UTC") from exc


HostName = Annotated[str, AfterValidator(check_host_name)]


class Document(BaseModel):
    """One published document: the contents of `routes/<id>/route.yaml`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    host: str = Field(description="One of the host names in config.yaml")
    path: str = Field(description="The address under that host, e.g. /price-list or /docs/")
    file: str | None = Field(None, description="The file in this folder, served at `path`")
    dir: str | None = Field(None, description="A folder in this folder, served under `path`")
    listing: bool = Field(False, description="Folder documents: list the files at `path`")
    filename: str | None = Field(
        None, description="Name the browser shows and saves; default: the file's own name"
    )
    disposition: Disposition = Disposition.INLINE
    title: str | None = Field(None, description="The label in the panel and on the list page")
    description: str | None = Field(None, description="One line under the title")
    video: str | None = Field(None, description="An https:// link on the document's card")
    listed: bool = Field(False, description="On the list page, open to search engines")
    enabled: bool = Field(True, description="false: not found, nothing deleted")
    starts_on: datetime | None = Field(
        None, description="Not found until this moment; `enabled: false` still means off"
    )
    access: bool = Field(False, description="Require a Cloudflare Access login")
    created: datetime | None = None
    updated: datetime | None = None
    pinned: datetime | None = Field(
        None, description="Since when it is pinned to the top of the list page"
    )

    @field_validator("host")
    @classmethod
    def valid_host(cls, value: str) -> str:
        return check_host_name(value)

    @field_validator("path")
    @classmethod
    def clean_path(cls, value: str) -> str:
        path = normalise_url_path(value, folder=False)
        if any(path == p or path.startswith(p + "/") for p in RESERVED_PREFIXES):
            raise ValueError(f"{path} is reserved by pdftunnel")
        return path

    @field_validator("file")
    @classmethod
    def plain_file(cls, value: str | None) -> str | None:
        if value is None:
            return None
        check_name_in_folder(value)
        # The settings file sits in the same folder; it is not a document's file
        if value == ROUTE_FILE:
            raise ValueError(f"must not be {ROUTE_FILE}")
        return value

    @field_validator("dir")
    @classmethod
    def plain_dir(cls, value: str | None) -> str | None:
        return None if value is None else check_name_in_folder(value)

    @field_validator("filename")
    @classmethod
    def plain_filename(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip() or _FILENAME_FORBIDDEN.search(value):
            raise ValueError(
                "must be a plain file name without slashes, quotes or control characters"
            )
        return value.strip()

    @field_validator("title")
    @classmethod
    def one_line_title(cls, value: str | None) -> str | None:
        return None if value is None else check_one_line(value, longest=120)

    @field_validator("description")
    @classmethod
    def one_line_description(cls, value: str | None) -> str | None:
        # An empty line means "no description", as an emptied field in the panel does
        if value is None or not value.strip():
            return None
        return check_one_line(value, longest=200)

    @field_validator("video")
    @classmethod
    def video_address(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return check_https_url(value)

    @field_validator("starts_on", "created", "updated", "pinned", mode="before")
    @classmethod
    def utc_time(cls, value: Any) -> datetime | None:
        return _as_utc(value)

    @model_validator(mode="after")
    def one_target(self) -> Self:
        if (self.file is None) == (self.dir is None):
            raise ValueError("needs exactly one of file: or dir:")
        if self.file is not None and self.listing:
            raise ValueError("listing: applies to dir: documents only")
        # Validators may run again on a copy; stay idempotent
        if self.is_dir and not self.path.endswith("/"):
            object.__setattr__(self, "path", self.path + "/")
        return self

    @property
    def is_dir(self) -> bool:
        return self.dir is not None

    @property
    def label(self) -> str:
        if self.title:
            return self.title
        if self.filename:
            return self.filename
        return self.path if self.is_dir else PurePosixPath(self.file or "").name


class SiteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    language: Language = Field(Language.EN, description="The language of the public pages")


class CacheConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_age: int = Field(300, ge=0, description="Seconds browsers and Cloudflare may cache a file")


class AccessConfig(BaseModel):
    """The Cloudflare Access application that protects documents with `access: true`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    team_domain: str | None = Field(None, description="e.g. myteam.cloudflareaccess.com")
    audience: str | None = Field(None, description="The application's AUD tag")

    @field_validator("team_domain")
    @classmethod
    def bare_domain(cls, value: str | None) -> str | None:
        if value is None:
            return None
        domain = value.strip().lower().removeprefix("https://").rstrip("/")
        if not domain:
            raise ValueError("must not be empty")
        if "." not in domain:
            domain += ".cloudflareaccess.com"
        if not re.fullmatch(r"[a-z0-9.-]+", domain):
            raise ValueError("must be a host name such as myteam.cloudflareaccess.com")
        return domain

    @property
    def is_configured(self) -> bool:
        return self.team_domain is not None and self.audience is not None

    @property
    def issuer(self) -> str:
        return f"https://{self.team_domain}"

    @property
    def certs_url(self) -> str:
        return f"https://{self.team_domain}/cdn-cgi/access/certs"


class PanelConfig(BaseModel):
    """Read by `pdftunnel admin` only, and checked by every command."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    host: str | None = Field(None, description="The one name the panel answers to")
    language: Language = Field(Language.ES, description="The language the panel opens in")
    upload_max_mb: int = Field(100, ge=1, le=2000)
    trash_days: int = Field(30, ge=0, le=365, description="0: delete at once")
    session_days: int = Field(7, ge=1, le=90)

    @field_validator("host")
    @classmethod
    def panel_host(cls, value: str | None) -> str | None:
        if value is None:
            return None
        name, port = split_panel_host(value.strip())
        return name if port is None else f"{name}:{port}"


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    hosts: list[HostName] = Field(default_factory=list, description="The public host names")
    site: SiteConfig = Field(default_factory=SiteConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    access: AccessConfig = Field(default_factory=AccessConfig)
    panel: PanelConfig = Field(default_factory=PanelConfig)

    @model_validator(mode="after")
    def panel_is_not_public(self) -> Self:
        if self.panel.host is not None:
            name, _ = split_panel_host(self.panel.host)
            if name in self.hosts:
                raise ValueError("panel.host: must not be one of hosts:")
        return self

    @property
    def host_set(self) -> frozenset[str]:
        return frozenset(self.hosts)
