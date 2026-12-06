"""The one place in the panel that turns a piece of an address into a folder.

`<id>` in `/d/<id>` comes from whoever asks. It becomes a path only when it is a document id as
the store defines one: lower-case letters, digits and hyphens, so never a dot, a slash or a NUL.
"""

from pathlib import Path

from pdftunnel.store import ID_PATTERN


def document_folder(routes_dir: Path, raw: str) -> Path | None:
    """`routes/<id>` for the `<id>` of an address, or None when it is not a document id."""
    if not ID_PATTERN.fullmatch(raw):
        return None
    return routes_dir / raw
