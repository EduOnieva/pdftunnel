"""The one place in the panel that turns a piece of an address into a folder.

`<id>` in `/d/<id>` and `<entry>` in `/trash/<entry>` come from whoever asks. Each becomes a
path only when it matches its pattern: lower-case letters, digits and hyphens (and, for an
entry, the letters of its time), so never a dot, a slash or a NUL.
"""

from pathlib import Path

from pdftunnel.panel.files import ENTRY_PATTERN
from pdftunnel.store import ID_PATTERN


def document_folder(routes_dir: Path, raw: str) -> Path | None:
    """`routes/<id>` for the `<id>` of an address, or None when it is not a document id."""
    if not ID_PATTERN.fullmatch(raw):
        return None
    return routes_dir / raw


def trash_entry_name(raw: str) -> str | None:
    """The `<entry>` of a trash address, or None when it is not the name of a trash entry:
    a UTC time, a hyphen and a document id, so never a dot, a slash or a NUL either."""
    return raw if ENTRY_PATTERN.fullmatch(raw) else None
