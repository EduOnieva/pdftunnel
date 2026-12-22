"""The documents under `routes/`: one folder each, read, checked and watched.

A broken document is reported and left out; it never hides another one. Each `route.yaml` is
read again only when its signature changed, and it counts as changed only when what was read
is new. What depends on `config.yaml` (the host names, the Access settings) is checked again on
every `resolve`, without reading a file. So is what depends on the time: a document with
`starts_on` waits until that moment, and `resolve` is told what time it is.
"""

import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from pdftunnel.config.loader import YamlError, file_signature, format_validation_errors, read_yaml
from pdftunnel.config.schema import ROUTE_FILE, Config, Document

log = logging.getLogger(__name__)

ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,40}-[a-z0-9]{4}")
READABLE_LONGEST = 40

# What a folder looked like at the last scan: the signature of its route.yaml, or "link" for a
# folder that is a symbolic link
_Signature = tuple[int, int, int] | str | None
_Parsed = Document | str
_ALWAYS = datetime.min.replace(tzinfo=UTC)


def utc_now() -> datetime:
    """The clock that decides when a timed document starts. The process's own `TZ` plays no
    part: the moment is kept in UTC and compared in UTC."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class Entry:
    """One folder under `routes/` whose name is a document id."""

    id: str
    folder: Path
    document: Document | None  # None when route.yaml could not be read or checked
    problem: str | None = None
    waiting: bool = False  # switched on, with a `starts_on` that has not come yet

    @property
    def broken(self) -> bool:
        return self.problem is not None

    @property
    def holds(self) -> bool:
        """Switched on and not broken: the address is its own, now or from its time on."""
        return self.document is not None and self.problem is None and self.document.enabled

    @property
    def served(self) -> bool:
        """Switched on, not broken, and its time has come: it answers at its address."""
        return self.holds and not self.waiting


@dataclass(frozen=True)
class Documents:
    """Every document as one configuration sees it, sorted by id."""

    entries: tuple[Entry, ...] = ()

    @property
    def served(self) -> list[Entry]:
        return [e for e in self.entries if e.served]

    @property
    def broken(self) -> list[Entry]:
        return [e for e in self.entries if e.broken]

    @property
    def next_start(self) -> datetime | None:
        """The earliest moment at which a waiting document starts: when to look again."""
        times = [
            e.document.starts_on
            for e in self.entries
            if e.waiting and e.document is not None and e.document.starts_on is not None
        ]
        return min(times, default=None)

    def get(self, doc_id: str) -> Entry | None:
        return next((e for e in self.entries if e.id == doc_id), None)

    def summary(self) -> str:
        served = len(self.served)
        broken = len(self.broken)
        return f"{served} served, {len(self.entries) - served - broken} off, {broken} broken"


def readable_part(label: str) -> str:
    """The readable part of an id, from a title: lower case, no accents, a-z0-9 and single
    hyphens, at most 40 characters, `doc` when nothing is left."""
    plain = "".join(
        char
        for char in unicodedata.normalize("NFKD", label.lower())
        if not unicodedata.combining(char)
    )
    text = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
    return text[:READABLE_LONGEST].rstrip("-") or "doc"


def read_document(folder: Path) -> _Parsed:
    """The folder's `route.yaml` as a Document, or the problem with it in one line."""
    try:
        text = (folder / ROUTE_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return f"no {ROUTE_FILE} in the folder"
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else exc
        return f"cannot read {ROUTE_FILE}: {reason}"
    try:
        data: Any = read_yaml(text)
    except YamlError as exc:
        return f"{ROUTE_FILE}: not valid YAML: {' '.join(str(exc).split())}"
    if data is None:
        return f"{ROUTE_FILE} is empty"
    if not isinstance(data, dict):
        return f"{ROUTE_FILE}: the top level must be a mapping"
    try:
        # An empty `title:` or `video:` means "not given"
        return Document.model_validate({k: v for k, v in data.items() if v is not None})
    except ValidationError as exc:
        return "; ".join(format_validation_errors(exc))


class DocumentStore:
    """Reads `routes/` and remembers what it read, so a poll re-reads only what changed."""

    def __init__(self, routes_dir: Path) -> None:
        self._dir = routes_dir
        self._seen: dict[str, tuple[_Signature, _Parsed]] = {}
        self._warned: set[str] = set()
        self._reported: dict[str, str] = {}
        self._unreadable: str | None = None

    def _list(self) -> dict[str, _Signature] | None:
        """The document folders and their signatures; None when the folder cannot be read."""
        found: dict[str, _Signature] = {}
        try:
            with os.scandir(self._dir) as children:
                for child in children:
                    if child.name.startswith("."):
                        continue  # .incoming, .trash and temporary files are never documents
                    if child.is_symlink():
                        if ID_PATTERN.fullmatch(child.name):
                            found[child.name] = "link"
                        else:
                            self._warn(child.name)
                        continue
                    if not child.is_dir(follow_symlinks=False):
                        continue  # a plain file directly under routes/ is not a document
                    if not ID_PATTERN.fullmatch(child.name):
                        self._warn(child.name)
                        continue
                    found[child.name] = file_signature(Path(child.path) / ROUTE_FILE)
        except FileNotFoundError:
            return {}  # no documents yet
        except OSError as exc:
            reason = exc.strerror or str(exc)
            if reason != self._unreadable:
                log.warning("Cannot read %s, keeping the documents in use: %s", self._dir, reason)
            self._unreadable = reason
            return None
        self._unreadable = None
        return found

    def _warn(self, name: str) -> None:
        if name not in self._warned:
            self._warned.add(name)
            log.warning(
                "routes/%s is not a document: its name must look like price-list-k3f9", name
            )

    def scan(self) -> bool:
        """Look at the folder and re-read what changed. Returns whether anything did."""
        found = self._list()
        if found is None:
            return False
        changed = found.keys() != self._seen.keys()
        seen: dict[str, tuple[_Signature, _Parsed]] = {}
        for doc_id, signature in found.items():
            previous = self._seen.get(doc_id)
            if previous is not None and previous[0] == signature:
                seen[doc_id] = previous
                continue
            if signature == "link":
                parsed: _Parsed = "the folder is a symbolic link; a document needs a real folder"
            else:
                parsed = read_document(self._dir / doc_id)
            seen[doc_id] = (signature, parsed)
            # Read again, and only a change if what was read is new: a chmod, a chown or a
            # backup that links the file moves its change time and nothing else
            if previous is None or previous[1] != parsed:
                changed = True
        self._seen = seen
        return changed

    def resolve(self, config: Config, now: datetime) -> Documents:
        """Every document checked against `config` and against the time `now`: its host name,
        the Access settings, whether its `starts_on` has come, and the addresses that
        switched-on documents compete for."""
        entries: list[Entry] = []
        for doc_id in sorted(self._seen):
            _, parsed = self._seen[doc_id]
            folder = self._dir / doc_id
            if isinstance(parsed, str):
                entries.append(Entry(doc_id, folder, None, parsed))
                continue
            problem = None
            if parsed.host not in config.host_set:
                problem = f"host: {parsed.host} is not one of hosts: in config.yaml"
            elif parsed.access and not config.access.is_configured:
                problem = "access: true needs access.team_domain and access.audience in config.yaml"
            waiting = parsed.enabled and parsed.starts_on is not None and parsed.starts_on > now
            entries.append(Entry(doc_id, folder, parsed, problem, waiting))
        # Only switched-on documents compete for an address; the id that sorts first keeps it.
        # One with a `starts_on` comes after every one without, and a later time after an
        # earlier one, whether the time has come or not: so a document that is being served
        # never loses its address to one that starts later, and a clash shows before the time
        owners: dict[tuple[str, str], str] = {}

        def turn(index: int) -> tuple[datetime, str]:
            document = entries[index].document
            starts_on = document.starts_on if document is not None else None
            return (starts_on or _ALWAYS, entries[index].id)

        for index in sorted(range(len(entries)), key=turn):
            entry = entries[index]
            if not entry.holds or entry.document is None:
                continue
            address = (entry.document.host, entry.document.path)
            owner = owners.get(address)
            if owner is None:
                owners[address] = entry.id
            else:
                entries[index] = Entry(
                    entry.id,
                    entry.folder,
                    entry.document,
                    f"address already used by {owner}",
                    entry.waiting,
                )
        return Documents(tuple(entries))

    def report(self, documents: Documents) -> None:
        """Log each broken document once, and again only when its problem changes."""
        current: dict[str, str] = {}
        for entry in documents.entries:
            if entry.problem is None:
                if entry.id in self._reported:
                    log.info("routes/%s works again", entry.id)
                continue
            current[entry.id] = entry.problem
            if self._reported.get(entry.id) != entry.problem:
                log.warning("routes/%s is broken: %s", entry.id, entry.problem)
        self._reported = current
