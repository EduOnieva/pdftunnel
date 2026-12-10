"""From a request's host name and path to a file on disk, or to nothing.

The rules that keep the folders private: a request only ever reaches a file a switched-on
document names, under the host name that document belongs to; every candidate is resolved
(symlinks followed) and must still lie inside that document's own folder; dotfiles are
invisible, and only regular files are served. The rules about names hold for the resolved file
as well, so a link made by hand never leads to a dotfile or to a document's `route.yaml`. The
host name only chooses among documents; it never becomes part of a path. A folder inside a
folder document is listed under the same rules and never sent. The pictures of a list page
follow the same rules inside `site/`, and so do the fonts of the owner's stylesheet.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from pdftunnel.config.pages import is_font_name, is_picture_name
from pdftunnel.config.schema import ROUTE_FILE, Document
from pdftunnel.store import Entry


@dataclass(frozen=True)
class FileMatch:
    """A file to send."""

    entry: Entry
    document: Document
    path: Path
    relative: str  # the file's path inside the document's folder, for logs

    @property
    def download_name(self) -> str:
        # The name that was asked, not the name of what a link made by hand leads to: with
        # now.pdf -> v2.pdf the reader saves now.pdf, the one name the owner published
        return self.document.filename or self.relative.rpartition("/")[2]


@dataclass(frozen=True)
class ListingMatch:
    """A folder document asked at its own address, or at the address of a folder inside it,
    with listing on."""

    entry: Entry
    document: Document
    root: Path  # the document's folder of files, resolved
    directory: Path  # the folder to list, resolved: `root`, or a folder inside it
    inside: tuple[str, ...] = ()  # that folder's address under the document's, part by part

    @property
    def address(self) -> str:
        """The address this listing answers at; the addresses of what it shows start with it."""
        return self.document.path + "".join(f"{part}/" for part in self.inside)

    @property
    def above(self) -> str | None:
        """The address of the folder above; None at the document's own address."""
        if not self.inside:
            return None
        return self.document.path + "".join(f"{part}/" for part in self.inside[:-1])


Match = FileMatch | ListingMatch


def request_host(raw: str | None) -> str:
    """The `Host` header as a host name: lower case, port removed, and without the one dot a
    name written in full ends with (`docs.example.com.`). Empty when unusable."""
    if not raw or not raw.isascii():
        return ""
    host = raw.strip().lower()
    name, sep, port = host.rpartition(":")
    if sep and port.isdigit():
        host = name
    return host.removesuffix(".")


def _safe_segments(rest: str) -> list[str] | None:
    """The segments of a path under a folder document, or None when one is unsafe."""
    segments = rest.split("/")
    for segment in segments:
        if segment in ("", ".", "..") or segment.startswith(".") or "\x00" in segment:
            return None
    return segments


def _whole_characters(name: str) -> bool:
    """Whether a name on disk is valid UTF-8. One that is not reads as half characters: no
    address leads to it, and no page or header can carry it."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _visible_inside(root: Path, resolved: Path) -> bool:
    """Whether `resolved` lies strictly inside `root`, on a way without a dot name.

    Both are resolved already, so this is about what is really there, not about the name that
    was asked: a link made by hand is followed, and the rules about names hold for what it
    leads to. A link to a dotfile serves nothing.
    """
    if resolved == root or not resolved.is_relative_to(root):
        return False
    return all(
        not part.startswith(".") and _whole_characters(part)
        for part in resolved.relative_to(root).parts
    )


def _resolve_inside(root: Path, candidate: Path) -> Path | None:
    """`candidate` resolved, if it is a regular file inside `root` (already resolved) that the
    rules about names allow."""
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not _visible_inside(root, resolved) or not resolved.is_file():
        return None
    return resolved


def _resolve_folder_inside(root: Path, candidate: Path) -> Path | None:
    """`candidate` resolved, if it is a folder inside `root` (already resolved) that the rules
    about names allow. Never `root` itself: a link back to it would list the same files under
    one more address, without an end."""
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not _visible_inside(root, resolved) or not resolved.is_dir():
        return None
    return resolved


def _children(directory: Path) -> list[Path]:
    """What is in a folder, sorted by name; nothing when it cannot be read."""
    try:
        return sorted(directory.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []


def site_picture(site_dir: Path, name: str) -> Path | None:
    """A picture of `site/` for a list page: one plain picture name, a regular file whose
    resolved path stays inside `site/`. So `pages.yaml` and dotfiles are never served, and a
    link is followed only to another picture: never to `pages.yaml`."""
    return _site_file(site_dir, name, is_picture_name)


def site_font(site_dir: Path, name: str) -> Path | None:
    """A font of `site/` for the owner's stylesheet, under the rules of a picture. A link is
    followed only to another font: the answer's type is always the one the name promised."""
    return _site_file(site_dir, name, is_font_name)


def site_file(site_dir: Path, name: str) -> Path | None:
    """What `site/` serves under a name: a picture or a font, and nothing else."""
    return site_picture(site_dir, name) or site_font(site_dir, name)


def _site_file(site_dir: Path, name: str, of_its_kind: Callable[[str], bool]) -> Path | None:
    """`name` in `site/`, when both the name and the file it leads to are of one kind."""
    if "\x00" in name or not of_its_kind(name):
        return None
    try:
        root = site_dir.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    path = _resolve_inside(root, root / name)
    if path is None or not of_its_kind(path.name):
        return None
    return path


class RouteTable:
    """The switched-on documents of one moment, ready to answer requests."""

    def __init__(self, routes_dir: Path, hosts: Iterable[str], entries: Iterable[Entry]) -> None:
        self._routes_dir = routes_dir
        self._files: dict[str, dict[str, Entry]] = {host: {} for host in hosts}
        self._dirs: dict[str, list[Entry]] = {host: [] for host in self._files}
        for entry in entries:
            document = entry.document
            if not entry.served or document is None or document.host not in self._files:
                continue
            if document.is_dir:
                self._dirs[document.host].append(entry)
            else:
                self._files[document.host][document.path] = entry
        # Longest prefix first, so /docs/manuals/ wins over /docs/
        for folders in self._dirs.values():
            folders.sort(key=lambda e: len(e.document.path if e.document else ""), reverse=True)

    def _document_root(self, entry: Entry) -> Path | None:
        """The document's folder, resolved. None unless it is the real folder `routes/<id>`:
        a folder swapped for a symbolic link after the scan is refused here too."""
        try:
            root = entry.folder.resolve(strict=True)
            expected = self._routes_dir.resolve(strict=True) / entry.id
        except (OSError, RuntimeError):
            return None
        return root if root == expected and root.is_dir() else None

    def _dir_root(self, entry: Entry) -> Path | None:
        """A folder document's folder of files, resolved, if it lies inside the document: never
        the document's own folder (`files -> .`), where its route.yaml is."""
        document_root = self._document_root(entry)
        if document_root is None or entry.document is None or entry.document.dir is None:
            return None
        try:
            root = (document_root / entry.document.dir).resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        if not _visible_inside(document_root, root) or not root.is_dir():
            return None
        return root

    def match(self, host: str | None, url_path: str) -> Match | None:
        if "\x00" in url_path:
            return None
        name = request_host(host)
        files = self._files.get(name)
        if files is None:
            return None
        entry = files.get(url_path)
        if entry is not None:
            return self._file_match(entry)
        for entry in self._dirs[name]:
            document = entry.document
            if document is None or not url_path.startswith(document.path):
                continue
            rest = url_path.removeprefix(document.path)
            root = self._dir_root(entry)
            if root is None:
                return None
            if rest == "":
                return ListingMatch(entry, document, root, root) if document.listing else None
            if rest.endswith("/"):
                return self._folder_inside(entry, document, root, rest.removesuffix("/"))
            segments = _safe_segments(rest)
            if segments is None:
                return None
            path = _resolve_inside(root, root.joinpath(*segments))
            if path is None:
                return None
            return FileMatch(entry, document, path, f"{document.dir}/{'/'.join(segments)}")
        return None

    @staticmethod
    def _folder_inside(
        entry: Entry, document: Document, root: Path, rest: str
    ) -> ListingMatch | None:
        """An address that ends with a slash, under a folder document: the listing of a folder
        inside it, or nothing. Never a file: `a.pdf/` is not `a.pdf`."""
        segments = _safe_segments(rest)
        if segments is None or not document.listing:
            return None
        directory = _resolve_folder_inside(root, root.joinpath(*segments))
        if directory is None:
            return None
        return ListingMatch(entry, document, root, directory, tuple(segments))

    def _file_match(self, entry: Entry) -> FileMatch | None:
        path = self.file_for(entry)
        if path is None or entry.document is None or entry.document.file is None:
            return None
        return FileMatch(entry, entry.document, path, entry.document.file)

    def file_for(self, entry: Entry) -> Path | None:
        """The file a file document serves, or None when it is missing. Also for documents
        that are not served: the status API and `check-config` say whether the file is there."""
        document_root = self._document_root(entry)
        if document_root is None or entry.document is None or entry.document.file is None:
            return None
        path = _resolve_inside(document_root, document_root / entry.document.file)
        # The settings file is not a document's file, under any name that leads to it
        if path is None or path == document_root / ROUTE_FILE:
            return None
        return path

    def folder_for(self, entry: Entry) -> Path | None:
        """A folder document's folder of files, or None when it is missing."""
        return self._dir_root(entry)

    def listing(self, root: Path, directory: Path | None = None) -> list[Path]:
        """The files a listing shows: what an address would reach. Regular files, no dotfiles,
        sorted by name. `root` is a document's folder of files, resolved, from a ListingMatch
        or `folder_for`; `directory` is the folder to list, `root` itself when not given."""
        return [
            p
            for p in _children(directory or root)
            if not p.name.startswith(".")
            and _whole_characters(p.name)
            and _resolve_inside(root, p) is not None
        ]

    def folders(self, root: Path, directory: Path) -> list[Path]:
        """The folders a listing shows: the ones whose own address would answer with a listing.
        The same rules as for the files, and the same two folders from a ListingMatch."""
        return [
            p
            for p in _children(directory)
            if not p.name.startswith(".")
            and _whole_characters(p.name)
            and _resolve_folder_inside(root, p) is not None
        ]
