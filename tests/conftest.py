from pathlib import Path
from typing import Any

import pytest
import yaml

from pdftunnel.paths import ConfigPaths
from pdftunnel.store import Documents, Entry

FAKES_BIN = Path(__file__).parent / "fakes" / "bin"
PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
HOST = "docs.example.com"
OTHER = "other.example.org"


def write_document(
    paths: ConfigPaths,
    doc_id: str,
    route: dict[str, Any] | str | None,
    files: dict[str, bytes] | None = None,
) -> Path:
    """A folder under routes/ with its route.yaml (None: none at all) and its files."""
    folder = paths.routes_dir / doc_id
    folder.mkdir(parents=True)
    if route is not None:
        text = route if isinstance(route, str) else yaml.safe_dump(route, allow_unicode=True)
        (folder / "route.yaml").write_text(text, encoding="utf-8")
    for name, data in (files or {}).items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return folder


def get_entry(documents: Documents, doc_id: str) -> Entry:
    """The document with this id, which the test expects to be there."""
    found = documents.get(doc_id)
    assert found is not None, f"{doc_id} is not among the documents"
    return found


@pytest.fixture
def paths(tmp_path: Path) -> ConfigPaths:
    """A 2.0 config folder. Under docs.example.com: a file at /, an attachment, a secret
    address, a folder with a listing and one without, an Access document, one whose file is
    missing, one switched off, and two whose file is a link that leaves the document. Under
    other.example.org: a file at /. Also a file outside the folder and links to it."""
    config = ConfigPaths(tmp_path / "config")
    config.routes_dir.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n")
    write_document(
        config,
        "catalogue-k3f9",
        {
            "host": HOST,
            "path": "/",
            "file": "catalogue.pdf",
            "filename": "Catálogo 2026.pdf",
            "listed": True,
        },
        {"catalogue.pdf": PDF, "old.pdf": PDF, ".secret.pdf": PDF},
    )
    write_document(
        config,
        "download-a1b2",
        {
            "host": HOST,
            "path": "/download",
            "file": "catalogue.pdf",
            "disposition": "attachment",
            "listed": True,
        },
        {"catalogue.pdf": PDF},
    )
    write_document(
        config,
        "secret-x9y8",
        {"host": HOST, "path": "/secret-k7f3q9x2", "file": "s.pdf"},
        {"s.pdf": PDF},
    )
    docs = write_document(
        config,
        "docs-d0c5",
        {
            "host": HOST,
            "path": "/docs/",
            "dir": "files",
            "listing": True,
            "title": "Documents",
            "listed": True,
        },
        {
            "files/a.pdf": PDF,
            "files/b.txt": b"hello\n",
            "files/.hidden": b"no\n",
            "files/sub/deep.pdf": PDF,
            "notes.txt": b"next to files/\n",
        },
    )
    (docs / "files" / "alias.pdf").symlink_to(docs / "files" / "a.pdf")
    (docs / "files" / "up.txt").symlink_to(docs / "notes.txt")
    (docs / "files" / "sibling.pdf").symlink_to(
        config.routes_dir / "catalogue-k3f9" / "catalogue.pdf"
    )
    (docs / "files" / "escape.txt").symlink_to(outside)
    write_document(
        config,
        "plain-p1a2",
        {"host": HOST, "path": "/plain/", "dir": "files"},
        {"files/a.pdf": PDF},
    )
    write_document(
        config,
        "private-pr1v",
        {"host": HOST, "path": "/private", "file": "p.pdf", "access": True},
        {"p.pdf": PDF},
    )
    write_document(config, "missing-m1ss", {"host": HOST, "path": "/missing", "file": "gone.pdf"})
    write_document(
        config,
        "off-0ff1",
        {"host": HOST, "path": "/off", "file": "o.pdf", "enabled": False},
        {"o.pdf": PDF},
    )
    escape = write_document(
        config, "escape-e5c4", {"host": HOST, "path": "/escape", "file": "link.pdf"}
    )
    (escape / "link.pdf").symlink_to(outside)
    sibling = write_document(
        config, "sibling-s1b1", {"host": HOST, "path": "/sibling", "file": "link.pdf"}
    )
    (sibling / "link.pdf").symlink_to(config.routes_dir / "catalogue-k3f9" / "catalogue.pdf")
    write_document(
        config, "other-0th3", {"host": OTHER, "path": "/", "file": "x.pdf"}, {"x.pdf": PDF}
    )
    return config


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(__import__("os").environ):
        if name.startswith("FILE__") or name in {
            "CONFIG_DIR",
            "TUNNEL_MODE",
            "TRUSTED_PROXIES",
            "CLIENT_IP_HEADER",
            "WEB_BIND",
            "WEB_PORT",
            "TUNNEL_TOKEN",
            "API_TOKEN",
            "PANEL_PASSWORD_HASH",
            "CLOUDFLARED_BIN",
            "RELOAD_SECONDS",
            "LOG_LEVEL",
            "TZ",
        }:
            monkeypatch.delenv(name, raising=False)
