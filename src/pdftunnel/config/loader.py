"""Read, validate and watch `config.yaml`.

The file is re-read while the container runs, once a change has settled. A broken edit keeps the
last good configuration and is logged once, so a typo never takes a public page down; at
startup it is an error.
"""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from pdftunnel.config.schema import Config
from pdftunnel.paths import ConfigPaths

log = logging.getLogger(__name__)

EXAMPLE_TEXT = """\
# pdftunnel configuration: the general settings. Re-read while the container runs.
# Each document lives in its own folder under routes/, with its file and a route.yaml.

# The public host names this instance answers for. A request under any other name is
# "not found". At Cloudflare, one tunnel entry per host name, with an empty path.
hosts:
  # - docs.example.com

site:
  language: en      # en | es. The language of the public pages

cache:
  max_age: 300      # seconds browsers and Cloudflare may cache a file. 0 disables caching

# Only for documents with access: true. The Access application in Zero Trust gives both values.
access:
  team_domain:      # myteam.cloudflareaccess.com
  audience:         # the application's AUD tag

# Only read by `pdftunnel admin`, the panel
panel:
  host:             # the one name the panel answers to, for example files.example.com
  language: es      # es | en. The language the panel opens in
  upload_max_mb: 100
  trash_days: 30    # days a deleted document or a replaced file is kept. 0: none
  session_days: 7   # days a sign-in lasts
"""

# Keys of a 1.x file. Each one gets the way out instead of pydantic's "extra inputs"
_MOVED_TOP = {"routes": 'routes: moved to routes/<id>/route.yaml in 2.0; run "pdftunnel migrate"'}
_MOVED_SITE = {
    key: f'site.{key}: moved to site/pages.yaml in 2.0; run "pdftunnel migrate"'
    for key in ("index", "title")
}
_UNSET = object()


class ConfigError(Exception):
    """A configuration the application refuses to run with. `problems` lists them."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


class YamlError(Exception):
    """A text that cannot be read as YAML, whatever PyYAML raised for it."""


def _whole_characters(data: Any) -> bool:
    """Whether every text in what YAML loaded can be written as UTF-8. An escape such as
    "\\uD800" loads as half a character, which no page, header or log line can carry."""
    pending = [data]
    seen: set[int] = set()  # YAML can hold a list inside itself
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            try:
                item.encode("utf-8")
            except UnicodeEncodeError:
                return False
        elif isinstance(item, dict | list | set) and id(item) not in seen:
            seen.add(id(item))
            pending.extend(item)
            if isinstance(item, dict):
                pending.extend(item.values())
    return True


def read_yaml(text: str) -> Any:
    """`yaml.safe_load`, with every way it fails as one error.

    Two of PyYAML's errors are not its own YAMLError: a plain ValueError for a day that does not
    exist, written without quotes (`created: 2026-02-30`), and a RecursionError for very deep
    nesting. Left alone, one such file would stop every other file from being read. And a text
    with half a character in it loads, passes every rule and then fails each page that shows it.
    """
    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        raise YamlError(str(exc) or type(exc).__name__) from exc
    if not _whole_characters(data):
        raise YamlError('a text holds half a character (an escape such as "\\uD800")')
    return data


def format_validation_errors(exc: ValidationError) -> list[str]:
    """`hosts[1]: must be a host name ...` instead of pydantic's multi-line report."""
    problems: list[str] = []
    for error in exc.errors():
        location = ""
        for part in error["loc"]:
            location += f"[{part}]" if isinstance(part, int) else (f".{part}" if location else part)
        message = error["msg"].removeprefix("Value error, ").removeprefix("Assertion failed, ")
        problems.append(f"{location}: {message}" if location else message)
    return problems


def without_empty_values(data: dict[Any, Any]) -> dict[Any, Any]:
    """A section whose entries are all commented out, or an empty `team_domain:`, parse as None;
    they mean "not given", one level down as well."""
    return {
        key: {k: v for k, v in value.items() if v is not None} if isinstance(value, dict) else value
        for key, value in data.items()
        if value is not None
    }


def ensure_config_files(paths: ConfigPaths) -> bool:
    """Write the commented example when there is no config file yet. Returns whether it did."""
    if paths.config_file.exists():
        return False
    try:
        paths.config_file.write_text(EXAMPLE_TEXT, encoding="utf-8")
    except OSError as exc:
        log.warning("Cannot write %s: %s", paths.config_file, exc.strerror or exc)
        return False
    return True


def parse_config_text(text: str, source: str = "config.yaml") -> Config:
    try:
        data: Any = read_yaml(text)
    except YamlError as exc:
        raise ConfigError([f"{source}: not valid YAML: {exc}"]) from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError([f"{source}: the top level must be a mapping"])
    problems = [help_text for key, help_text in _MOVED_TOP.items() if key in data]
    site = data.get("site")
    if isinstance(site, dict):
        problems += [help_text for key, help_text in _MOVED_SITE.items() if key in site]
        data = {**data, "site": {k: v for k, v in site.items() if k not in _MOVED_SITE}}
    data = without_empty_values({k: v for k, v in data.items() if k not in _MOVED_TOP})
    config: Config | None = None
    try:
        config = Config.model_validate(data)
    except ValidationError as exc:
        problems += format_validation_errors(exc)
    if problems or config is None:
        raise ConfigError([f"{source}: {p}" for p in problems])
    return config


def load_config(paths: ConfigPaths) -> Config:
    try:
        text = paths.config_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Config()
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else exc
        raise ConfigError([f"cannot read {paths.config_file}: {reason}"]) from exc
    return parse_config_text(text, str(paths.config_file))


def dump_config(config: Config) -> str:
    return yaml.safe_dump(config.model_dump(mode="json"), sort_keys=False, allow_unicode=True)


def file_signature(path: Path) -> tuple[int, int, int] | None:
    """What tells one state of a file from the next without reading it. The change time is
    part of it: the system sets it at every write and at a rename, and no tool can set it
    back, so a file replaced by one with the same time and size still reads as another. Not
    the inode number: on some network file systems it is not the same at every look."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size


class SettledFile:
    """Tells when a watched file has changed and then stayed the same for one more check.

    Tools replace a file in steps (git deletes it, creates it, then writes into it), and a
    check can fall between two of them. Missing, empty or half-written at one check is
    therefore never read: only what two checks in a row agree on.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._in_use = file_signature(path)
        self._seen: object = _UNSET

    def changed(self) -> bool:
        current = file_signature(self._path)
        if current == self._in_use:
            self._seen = _UNSET
            return False
        if current != self._seen:
            self._seen = current
            return False
        self._in_use = current
        self._seen = _UNSET
        return True


class ConfigWatcher:
    """Holds the current configuration and re-reads the file when a change has settled."""

    def __init__(
        self,
        paths: ConfigPaths,
        initial: Config,
        on_change: Callable[[Config], None] | None = None,
        check: Callable[[Config], list[str]] | None = None,
    ) -> None:
        self._paths = paths
        self._config = initial
        self._on_change = on_change
        # What this command needs from the file beyond its rules: an edit that takes it away
        # is a broken edit, and the last good configuration stays
        self._check = check
        self._file = SettledFile(paths.config_file)
        self._last_error: str | None = None

    @property
    def config(self) -> Config:
        return self._config

    @property
    def last_error(self) -> str | None:
        """The problem with the latest edit, while the last good configuration is in use."""
        return self._last_error

    def poll(self) -> bool:
        """Re-read the file if it changed and settled. Returns True when a new configuration
        is in use."""
        if not self._file.changed():
            return False
        try:
            config = load_config(self._paths)
            if self._check is not None and (missing := self._check(config)):
                raise ConfigError(missing)
        except ConfigError as exc:
            message = "; ".join(exc.problems)
            if message != self._last_error:
                log.error("config.yaml not reloaded, keeping the previous one: %s", message)
            self._last_error = message
            return False
        if self._last_error is None and config == self._config:
            # Touched, not changed: a chmod, a chown or a backup that links the file moves its
            # change time. It was read again, and there is nothing to take or to say
            return False
        if self._last_error is not None:
            log.info("config.yaml is valid again")
        self._last_error = None
        self._config = config
        log.info("Configuration reloaded: %d host name(s)", len(config.hosts))
        if self._on_change is not None:
            self._on_change(config)
        return True
