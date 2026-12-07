"""Everything the panel writes under `routes/`: documents, their files, and the trash.

The public process reads these folders while the panel writes them, so every change is one
rename: a document appears whole or not at all, a file is replaced in one step, and what is
deleted moves into `routes/.trash/`, inside the same mount. Every `route.yaml` and `trash.yaml`
is written under a temporary name and renamed. The modes are set here, not left to a library:
files 0644, folders 0755, so the public process, a backup and the owner can always read.
"""

import contextlib
import os
import re
import secrets
import shutil
import string
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from pdftunnel.config.loader import YamlError, read_yaml
from pdftunnel.config.schema import ROUTE_FILE, Document
from pdftunnel.paths import ConfigPaths
from pdftunnel.serve import Counters
from pdftunnel.store import ID_PATTERN, read_document, readable_part

FILE_MODE = 0o644
FOLDER_MODE = 0o755
TRASH_FILE = "trash.yaml"
DOCUMENT_DIR = "document"  # a deleted document's folder, inside its trash entry
ALPHABET = string.ascii_lowercase + string.digits
SECRET_LENGTH = 22
LONGEST_FILE_NAME = 100
# A file system takes 255 bytes for a name, and a letter can be three or four of them
LONGEST_FILE_NAME_BYTES = 240
ENTRY_PATTERN = re.compile(rf"(\d{{8}}T\d{{6}}Z)-({ID_PATTERN.pattern})")
_STAMP = "%Y%m%dT%H%M%SZ"
_TIME = "%Y-%m-%dT%H:%M:%SZ"
# The keys of a route.yaml, in the order the panel writes them
_KEYS = (
    "host",
    "path",
    "file",
    "dir",
    "listing",
    "filename",
    "disposition",
    "title",
    "description",
    "video",
    "listed",
    "enabled",
    "access",
    "created",
    "updated",
    "pinned",
)


class ChangeError(Exception):
    """A change the panel will not make. `key` names the text that says why."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def _now() -> datetime:
    return datetime.now(UTC)


def clean_file_name(raw: str) -> str:
    """The name an uploaded file is stored under: NFC; letters, digits, space, `-`, `_` and
    `.` kept and anything else a hyphen; no dot at the start; at most 100 characters; always
    ending in `.pdf`. Nothing left: `document.pdf`."""
    name = unicodedata.normalize("NFC", raw)
    # A browser sends a name, some send a path: the last part is the name
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    kept = "".join(char if char.isalnum() or char in " -_." else "-" for char in name)
    stem = kept[:-4] if kept.lower().endswith(".pdf") else kept
    stem = stem.strip(" .")[: LONGEST_FILE_NAME - 4]
    while len(stem.encode("utf-8")) > LONGEST_FILE_NAME_BYTES - 4:
        stem = stem[:-1]
    stem = stem.strip(" .")
    return f"{stem}.pdf" if stem.strip("-") else "document.pdf"


def stored_as_pdf(name: str | None) -> bool:
    """Whether a document's file is stored under a PDF's name. Every file the panel stores
    is; one put there by hand may not be. A replacement keeps the stored name and the name
    decides the content type, so under `notes.txt` a new PDF would be sent as text."""
    return name is not None and name.lower().endswith(".pdf")


def secret_address() -> str:
    """A slash and 22 random characters: an address nobody can guess."""
    return "/" + "".join(secrets.choice(ALPHABET) for _ in range(SECRET_LENGTH))


def document_data(document: Document) -> dict[str, Any]:
    """A document as the panel writes it: the keys in their order, times in UTC with seconds."""
    data = document.model_dump(mode="json", exclude_none=True)
    for name in ("created", "updated", "pinned"):
        moment = getattr(document, name)
        if moment is not None:
            data[name] = moment.astimezone(UTC).strftime(_TIME)
    if not document.is_dir:
        data.pop("listing", None)
    return {key: data[key] for key in _KEYS if key in data}


def _fsync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_yaml(file: Path, data: dict[str, Any]) -> None:
    """Under a temporary name in the same folder, then renamed: never half a file. The name
    starts with a dot, so nothing ever serves it."""
    tmp = file.with_name(f".{file.name}.tmp")
    tmp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.chmod(FILE_MODE)
    _fsync(tmp)
    tmp.replace(file)
    _fsync(file.parent)


def _make_folder(folder: Path) -> None:
    folder.mkdir()
    folder.chmod(FOLDER_MODE)


@dataclass(frozen=True)
class TrashEntry:
    """One folder under `routes/.trash/`: a deleted document, or a replaced file."""

    name: str  # <UTC time>-<id>, the piece of the panel's addresses
    kind: str  # document | file | unknown
    doc_id: str
    time: datetime
    label: str  # a document's title, or a file's name
    file: str | None = None  # a replaced file: the name it is stored under
    filename: str | None = None  # a replaced file: the name the reader saw then


class Writer:
    def __init__(self, paths: ConfigPaths, now: Callable[[], datetime] = _now) -> None:
        self._paths = paths
        self._now = now

    @property
    def routes(self) -> Path:
        return self._paths.routes_dir

    @property
    def trash(self) -> Path:
        return self._paths.trash_dir

    # ---- ids and uploads

    def id_taken(self, doc_id: str) -> bool:
        """Taken in any of three places: a document, the trash, the counters. The counts of
        old ids are kept, and a new document must not start with the opens of an old one."""
        if (self.routes / doc_id).exists():
            return True
        with contextlib.suppress(OSError):
            if any(child.name.endswith(f"-{doc_id}") for child in self.trash.iterdir()):
                return True
        counters = Counters(self._paths.counters_file)
        counters.load()
        return doc_id in counters.snapshot()

    def new_id(self, title: str) -> str:
        readable = readable_part(title)
        while True:
            doc_id = f"{readable}-{''.join(secrets.choice(ALPHABET) for _ in range(4))}"
            if not self.id_taken(doc_id):
                return doc_id

    def new_part(self) -> Path:
        """Where an upload's bytes go while they arrive: `routes/.incoming/<random>.part`."""
        return self._paths.incoming_dir / f"{secrets.token_hex(16)}.part"

    def create(self, doc_id: str, part: Path, document: Document) -> None:
        """A new document: built whole in `.incoming/<id>/`, then one rename to `routes/<id>/`.
        The public process sees all of it or nothing."""
        if document.file is None:
            raise ChangeError("panel.error.form")
        building = self._paths.incoming_dir / doc_id
        _make_folder(building)
        try:
            target = building / document.file
            part.replace(target)
            target.chmod(FILE_MODE)
            _fsync(target)
            _write_yaml(building / ROUTE_FILE, document_data(document))
            building.rename(self.routes / doc_id)
        except OSError:
            shutil.rmtree(building, ignore_errors=True)
            raise
        _fsync(self.routes)

    def save(self, doc_id: str, document: Document) -> None:
        _write_yaml(self.routes / doc_id / ROUTE_FILE, document_data(document))

    # ---- the trash

    def _new_entry(self, doc_id: str, data: dict[str, Any]) -> Path:
        """A new folder in the trash. When its name is taken (the same document twice within a
        second), the time in the name moves one second on; `trash.yaml` keeps the true time."""
        if not self.trash.is_dir():
            _make_folder(self.trash)
        moment = self._now().astimezone(UTC)
        stamp = moment
        while True:
            entry = self.trash / f"{stamp.strftime(_STAMP)}-{doc_id}"
            try:
                _make_folder(entry)
                break
            except FileExistsError:
                stamp += timedelta(seconds=1)
        _write_yaml(entry / TRASH_FILE, {**data, "id": doc_id, "time": moment.strftime(_TIME)})
        return entry

    def delete(self, doc_id: str, keep: bool) -> None:
        """A document's whole folder moves into the trash in one rename; with `keep` false
        (trash_days: 0) it is then removed for good."""
        entry = self._new_entry(doc_id, {"kind": "document"})
        (self.routes / doc_id).rename(entry / DOCUMENT_DIR)
        _fsync(self.routes)
        if not keep:
            shutil.rmtree(entry)

    def replace_file(
        self, doc_id: str, stored: str, source: Path, keep: bool, reader_name: str | None
    ) -> None:
        """`source` takes the place of the document's file, under the same stored name, in one
        step: the address never answers "not found" in between. The old file is first linked
        into a trash entry; where the file system has no hard links it is moved there, which
        leaves a moment without the file."""
        target = self.routes / doc_id / stored
        if keep and target.is_file():
            entry = self._new_entry(
                doc_id, {"kind": "file", "file": stored, "filename": reader_name}
            )
            try:
                os.link(target, entry / stored)
            except OSError:
                target.rename(entry / stored)
        source.chmod(FILE_MODE)
        _fsync(source)
        source.replace(target)
        _fsync(target.parent)

    def entries(self) -> list[TrashEntry]:
        """What is in the trash, newest first. A folder that is not an entry is not shown."""
        found: list[TrashEntry] = []
        try:
            children = sorted(self.trash.iterdir(), reverse=True)
        except OSError:
            return []
        for child in children:
            entry = self.entry(child.name)
            if entry is not None:
                found.append(entry)
        return found

    def entry(self, name: str) -> TrashEntry | None:
        match = ENTRY_PATTERN.fullmatch(name)
        folder = self.trash / name
        if match is None or folder.is_symlink() or not folder.is_dir():
            return None
        doc_id = match.group(2)
        try:
            time = datetime.strptime(match.group(1), _STAMP).replace(tzinfo=UTC)
        except ValueError:
            return None  # fourteen digits that are no date: a folder made by hand, not an entry
        data: Any = None
        with contextlib.suppress(OSError, YamlError, UnicodeDecodeError):
            data = read_yaml((folder / TRASH_FILE).read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
        kind = data.get("kind")
        if kind == "document" and (folder / DOCUMENT_DIR).is_dir():
            parsed = read_document(folder / DOCUMENT_DIR)
            label = parsed.label if isinstance(parsed, Document) else doc_id
            return TrashEntry(name, "document", doc_id, time, label)
        stored = data.get("file")
        if kind == "file" and isinstance(stored, str) and (folder / stored).is_file():
            reader = data.get("filename")
            return TrashEntry(
                name,
                "file",
                doc_id,
                time,
                reader if isinstance(reader, str) else stored,
                file=stored,
                filename=reader if isinstance(reader, str) else None,
            )
        return TrashEntry(name, "unknown", doc_id, time, doc_id)

    def restore_document(self, entry: TrashEntry, switch_off: bool) -> None:
        """The folder moves back to `routes/<id>/`. When a switched-on document now has its
        address it comes back switched off, which takes no address away from anybody."""
        source = self.trash / entry.name / DOCUMENT_DIR
        target = self.routes / entry.doc_id
        if target.exists():
            raise ChangeError("panel.error.id_taken")
        if switch_off:
            parsed = read_document(source)
            if isinstance(parsed, Document):
                off = parsed.model_copy(update={"enabled": False})
                _write_yaml(source / ROUTE_FILE, document_data(off))
        source.rename(target)
        _fsync(self.routes)
        shutil.rmtree(self.trash / entry.name)

    def restore_file(self, entry: TrashEntry, keep: bool, reader_name: str | None) -> None:
        """The old file comes back and the current one goes to the trash, as a replacement
        does. `reader_name` is the name the reader sees now, kept with the file that leaves."""
        if entry.file is None:
            raise ChangeError("panel.error.form")
        self.replace_file(
            entry.doc_id, entry.file, self.trash / entry.name / entry.file, keep, reader_name
        )
        shutil.rmtree(self.trash / entry.name)

    def purge(self, name: str) -> None:
        if ENTRY_PATTERN.fullmatch(name) and not (self.trash / name).is_symlink():
            shutil.rmtree(self.trash / name)

    def purge_old(self, days: int) -> list[str]:
        """Remove the entries older than `days`. Returns their names."""
        horizon = self._now().astimezone(UTC) - timedelta(days=days)
        removed: list[str] = []
        for entry in self.entries():
            if entry.time <= horizon:
                self.purge(entry.name)
                removed.append(entry.name)
        return removed

    def clean_incoming(self, seconds: float = 3600) -> int:
        """Remove what an upload that never finished left in `.incoming/`, once it is older
        than an hour; with 0, everything: at the start nothing can be arriving yet. Returns
        how many things went."""
        horizon = self._now().timestamp() - seconds if seconds else float("inf")
        removed = 0
        try:
            children = list(self._paths.incoming_dir.iterdir())
        except OSError:
            return 0
        for child in children:
            try:
                if child.lstat().st_mtime > horizon:
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
                removed += 1
            except OSError:
                continue
        return removed
