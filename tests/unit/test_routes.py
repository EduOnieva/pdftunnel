import os
import shutil

import pytest

from pdftunnel.config.schema import AccessConfig, Config
from pdftunnel.serve.routes import FileMatch, ListingMatch, RouteTable, request_host, site_picture
from pdftunnel.store import DocumentStore
from tests.conftest import HOST, OTHER, PDF, get_entry, write_document

CONFIG = Config(hosts=[HOST, OTHER], access=AccessConfig(team_domain="t", audience="aud"))


def build(paths, config: Config = CONFIG) -> RouteTable:
    store = DocumentStore(paths.routes_dir)
    store.scan()
    return RouteTable(paths.routes_dir, config.hosts, store.resolve(config).entries)


def entry_of(paths, doc_id: str):
    store = DocumentStore(paths.routes_dir)
    store.scan()
    return get_entry(store.resolve(CONFIG), doc_id)


@pytest.fixture
def table(paths) -> RouteTable:
    return build(paths)


def test_file_document(table, paths):
    match = table.match(HOST, "/")
    assert isinstance(match, FileMatch)
    assert match.entry.id == "catalogue-k3f9"
    assert match.path == (paths.routes_dir / "catalogue-k3f9" / "catalogue.pdf").resolve()
    assert match.download_name == "Catálogo 2026.pdf" and match.relative == "catalogue.pdf"


def test_download_name_defaults_to_the_file(table):
    match = table.match(HOST, "/docs/a.pdf")
    assert isinstance(match, FileMatch) and match.download_name == "a.pdf"
    assert match.relative == "files/a.pdf" and match.entry.id == "docs-d0c5"


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        (HOST, HOST),
        ("Docs.Example.COM", HOST),
        (f"{HOST}:8080", HOST),
        (f" {HOST} ", HOST),
        ("localhost", "localhost"),
        ("127.0.0.1:8080", "127.0.0.1"),
        ("[::1]:8080", "[::1]"),
        (f"{HOST}:abc", f"{HOST}:abc"),
        ("", ""),
        (None, ""),
        ("dócs.example.com", ""),
    ],
)
def test_request_host(host, expected):
    assert request_host(host) == expected


def test_host_chooses_among_documents(table, paths):
    other = table.match(OTHER, "/")
    assert isinstance(other, FileMatch) and other.entry.id == "other-0th3"
    assert table.match(f"{OTHER}:443", "/") == other
    assert table.match(OTHER, "/download") is None  # another host name's document


@pytest.mark.parametrize(
    "host", ["nope.example.com", "", None, "example.com", "docs.example.com.", "docs", "*"]
)
def test_wrong_host(table, host):
    assert table.match(host, "/") is None
    assert table.match(host, "/docs/a.pdf") is None


@pytest.mark.parametrize(
    "url",
    [
        "/old.pdf",  # in a document's folder, not named by it
        "/catalogue.pdf",  # the file's real name is not an address
        "/route.yaml",
        "/catalogue-k3f9/catalogue.pdf",  # the folder's name is not an address either
        "/routes/catalogue-k3f9/catalogue.pdf",
        "/missing",  # its file is not there
        "/off",  # switched off
        "/escape",  # a link out of the folder
        "/sibling",  # a link to a sibling document
        "/docs/../old.pdf",
        "/docs/./a.pdf",
        "/docs//a.pdf",
        "/docs/.hidden",
        "/docs/sub",  # the folder itself, without a slash
        "/docs/nope.pdf",
        "/docs/up.txt",  # leaves files/ for the document's own folder
        "/docs/sibling.pdf",  # leaves the document for a sibling
        "/docs/escape.txt",  # leaves everything
        "/docs/notes.txt",  # beside files/, not in it
        "/docs/a.pdf\x00",
        "/docs/a.pdf\x00.txt",
        "/\x00",
        "/plain/",  # listing off
        "/nope",
        "/.trash",
        "/.incoming",
    ],
)
def test_not_found(table, url):
    assert table.match(HOST, url) is None


def test_nested_file_and_longest_prefix(paths):
    write_document(
        paths,
        "deeper-d33p",
        {"host": HOST, "path": "/docs/sub/", "dir": "inner"},
        {"inner/deep.pdf": PDF},
    )
    table = build(paths)
    match = table.match(HOST, "/docs/sub/deep.pdf")
    assert isinstance(match, FileMatch) and match.entry.id == "deeper-d33p"
    match = table.match(HOST, "/docs/sub")  # no slash: the shorter prefix's folder
    assert match is None


def test_symlink_inside_the_folder_is_fine(table, paths):
    match = table.match(HOST, "/docs/alias.pdf")
    assert isinstance(match, FileMatch)
    assert match.path == (paths.routes_dir / "docs-d0c5" / "files" / "a.pdf").resolve()


def test_file_link_inside_its_own_folder_is_fine(paths):
    folder = write_document(paths, "linked-l1nk", {"host": HOST, "path": "/l", "file": "now.pdf"})
    (folder / "v2.pdf").write_bytes(PDF)
    (folder / "now.pdf").symlink_to(folder / "v2.pdf")
    match = build(paths).match(HOST, "/l")
    assert isinstance(match, FileMatch) and match.path == (folder / "v2.pdf").resolve()


def test_listing(table, paths):
    match = table.match(HOST, "/docs/")
    assert isinstance(match, ListingMatch)
    assert match.directory == (paths.routes_dir / "docs-d0c5" / "files").resolve()
    names = [p.name for p in table.listing(match.directory)]
    # no dotfile, no sub folder, no link that leaves files/
    assert names == ["a.pdf", "alias.pdf", "b.txt"]


def test_listing_of_unreadable_dir_is_empty(table, tmp_path):
    assert table.listing(tmp_path / "nowhere") == []


def test_folder_document_without_its_folder(paths):
    write_document(
        paths, "nodir-n0d1", {"host": HOST, "path": "/x/", "dir": "files", "listing": True}
    )
    table = build(paths)
    assert table.match(HOST, "/x/") is None
    assert table.match(HOST, "/x/a.pdf") is None


def test_dir_that_is_a_link_out_of_the_document(paths, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "a.pdf").write_bytes(PDF)
    folder = write_document(
        paths, "linkdir-l1d1", {"host": HOST, "path": "/x/", "dir": "files", "listing": True}
    )
    (folder / "files").symlink_to(outside)
    table = build(paths)
    assert table.match(HOST, "/x/") is None
    assert table.match(HOST, "/x/a.pdf") is None


def test_dir_that_is_a_link_inside_the_document_is_fine(paths):
    folder = write_document(
        paths,
        "linkdir-l1d2",
        {"host": HOST, "path": "/x/", "dir": "files", "listing": True},
        {"real/a.pdf": PDF},
    )
    (folder / "files").symlink_to(folder / "real")
    match = build(paths).match(HOST, "/x/a.pdf")
    assert isinstance(match, FileMatch)


def test_document_folder_that_is_a_link(paths, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "route.yaml").write_text(f"host: {HOST}\npath: /x\nfile: a.pdf\n")
    (elsewhere / "a.pdf").write_bytes(PDF)
    (paths.routes_dir / "linked-f0ld").symlink_to(elsewhere)
    assert build(paths).match(HOST, "/x") is None


def test_document_folder_swapped_for_a_link_after_the_scan(paths, tmp_path):
    table = build(paths)
    assert table.match(HOST, "/download") is not None
    elsewhere = tmp_path / "elsewhere"
    shutil.copytree(paths.routes_dir / "download-a1b2", elsewhere)
    shutil.rmtree(paths.routes_dir / "download-a1b2")
    (paths.routes_dir / "download-a1b2").symlink_to(elsewhere)
    assert table.match(HOST, "/download") is None


def test_routes_folder_gone(paths):
    table = build(paths)
    shutil.rmtree(paths.routes_dir)
    assert table.match(HOST, "/") is None


def test_file_replaced_by_a_folder(paths):
    table = build(paths)
    target = paths.routes_dir / "download-a1b2" / "catalogue.pdf"
    target.unlink()
    target.mkdir()
    assert table.match(HOST, "/download") is None


def test_link_loop(paths):
    folder = write_document(paths, "loop-l00p", {"host": HOST, "path": "/loop", "file": "a.pdf"})
    (folder / "a.pdf").symlink_to(folder / "b.pdf")
    (folder / "b.pdf").symlink_to(folder / "a.pdf")
    assert build(paths).match(HOST, "/loop") is None


@pytest.mark.parametrize("name", ["café.pdf", "a b.pdf", "x%2e.pdf", "-.pdf", "a'b.pdf"])
def test_odd_file_names_in_a_folder(paths, name):
    (paths.routes_dir / "docs-d0c5" / "files" / name).write_bytes(PDF)
    match = build(paths).match(HOST, f"/docs/{name}")
    assert isinstance(match, FileMatch) and match.path.name == name


def test_disabled_and_broken_documents_are_not_in_the_table(paths):
    write_document(paths, "broken-b4d1", {"host": HOST, "path": "nope", "file": "a.pdf"})
    table = build(paths)
    assert table.match(HOST, "/off") is None
    assert table.match(HOST, "nope") is None


def test_host_not_in_hosts_matches_nothing(paths):
    table = build(paths, Config(hosts=[HOST]))
    assert table.match(OTHER, "/") is None
    assert table.match(HOST, "/") is not None


def test_no_hosts_matches_nothing(paths):
    table = build(paths, Config())
    assert table.match(HOST, "/") is None


def test_file_for_and_folder_for(table, paths):
    store = DocumentStore(paths.routes_dir)
    store.scan()
    documents = store.resolve(CONFIG)
    assert table.file_for(documents.get("catalogue-k3f9")) is not None
    assert table.file_for(documents.get("missing-m1ss")) is None
    assert table.file_for(documents.get("docs-d0c5")) is None
    assert table.file_for(documents.get("off-0ff1")) is not None  # not served, but there
    assert table.folder_for(documents.get("docs-d0c5")) is not None
    assert table.folder_for(documents.get("catalogue-k3f9")) is None


class TestTheFileThatIsReallySent:
    """A link made by hand is followed, so the rules about names are checked again on what it
    leads to. Only someone who writes into the folders can make such a link."""

    def test_a_link_to_a_dotfile_in_a_folder_document(self, paths):
        files = paths.routes_dir / "docs-d0c5" / "files"
        (files / "x.txt").symlink_to(files / ".hidden")
        table = build(paths)
        assert table.match(HOST, "/docs/x.txt") is None
        assert "x.txt" not in [p.name for p in table.listing(files.resolve())]

    def test_a_link_into_a_dot_folder(self, paths):
        files = paths.routes_dir / "docs-d0c5" / "files"
        (files / ".git").mkdir()
        (files / ".git" / "config").write_text("secret\n")
        (files / "c.txt").symlink_to(files / ".git" / "config")
        (files / "g").symlink_to(files / ".git")
        table = build(paths)
        assert table.match(HOST, "/docs/c.txt") is None
        assert table.match(HOST, "/docs/g/config") is None
        assert "c.txt" not in [p.name for p in table.listing(files.resolve())]

    def test_file_linked_to_a_dotfile(self, paths):
        folder = write_document(
            paths,
            "dotted-d0t1",
            {"host": HOST, "path": "/dotted", "file": "now.pdf"},
            {".old.pdf": PDF},
        )
        (folder / "now.pdf").symlink_to(folder / ".old.pdf")
        table = build(paths)
        assert table.match(HOST, "/dotted") is None
        assert table.file_for(entry_of(paths, "dotted-d0t1")) is None

    @pytest.mark.parametrize("chain", [False, True])
    def test_file_linked_to_route_yaml(self, paths, chain):
        folder = write_document(
            paths, "settings-s3t1", {"host": HOST, "path": "/settings", "file": "doc.pdf"}
        )
        if chain:
            (folder / "step.pdf").symlink_to("route.yaml")
            (folder / "doc.pdf").symlink_to("step.pdf")
        else:
            (folder / "doc.pdf").symlink_to(folder / "route.yaml")
        table = build(paths)
        assert table.match(HOST, "/settings") is None
        assert table.file_for(entry_of(paths, "settings-s3t1")) is None  # "file missing"

    def test_a_file_called_route_yaml_among_a_folders_files_is_just_a_file(self, paths):
        (paths.routes_dir / "docs-d0c5" / "files" / "route.yaml").write_text("x: 1\n")
        assert isinstance(build(paths).match(HOST, "/docs/route.yaml"), FileMatch)

    @pytest.mark.parametrize("target", [".", "../self-s3lf"])
    def test_dir_linked_to_the_documents_own_folder(self, paths, target):
        """It would publish route.yaml and everything else in the folder."""
        folder = write_document(
            paths,
            "self-s3lf",
            {"host": HOST, "path": "/self/", "dir": "files", "listing": True},
            {"a.pdf": PDF},
        )
        (folder / "files").symlink_to(target)
        table = build(paths)
        for url in ("/self/", "/self/route.yaml", "/self/a.pdf"):
            assert table.match(HOST, url) is None
        assert table.folder_for(entry_of(paths, "self-s3lf")) is None  # "folder missing"

    def test_dir_linked_to_a_dot_folder(self, paths):
        folder = write_document(
            paths,
            "hidden-h1d3",
            {"host": HOST, "path": "/h/", "dir": "files", "listing": True},
            {".old/a.pdf": PDF},
        )
        (folder / "files").symlink_to(folder / ".old")
        table = build(paths)
        assert table.match(HOST, "/h/") is None and table.match(HOST, "/h/a.pdf") is None

    def test_a_name_that_is_not_utf8(self, paths):
        """No address leads to it and no page or header can carry it: it is not listed, and a
        link to it serves nothing."""
        files = paths.routes_dir / "docs-d0c5" / "files"
        odd = os.fsdecode(b"bad\xff.pdf")
        try:
            (files / odd).write_bytes(PDF)
        except OSError:
            pytest.skip("this file system takes only UTF-8 names")
        (files / "ok.pdf").symlink_to(files / odd)
        (files / os.fsdecode(b"link\xff.pdf")).symlink_to(files / "a.pdf")
        table = build(paths)
        assert [p.name for p in table.listing(files.resolve())] == ["a.pdf", "alias.pdf", "b.txt"]
        assert table.match(HOST, "/docs/ok.pdf") is None
        assert table.match(HOST, f"/docs/{odd}") is None


class TestSitePicture:
    @pytest.fixture
    def site(self, paths, tmp_path):
        site = paths.site_dir
        site.mkdir()
        (site / "logo.png").write_bytes(b"png")
        (site / "pages.yaml").write_text("x: {}")
        (site / ".hidden.png").write_bytes(b"png")
        (site / "folder.png").mkdir()
        (tmp_path / "outside.png").write_bytes(b"png")
        (site / "escape.png").symlink_to(tmp_path / "outside.png")
        (site / "alias.png").symlink_to(site / "logo.png")
        (site / "to-route.png").symlink_to(paths.routes_dir / "catalogue-k3f9" / "catalogue.pdf")
        # Links that stay inside site/: what they lead to must be a picture by its own name
        (site / "to-pages.png").symlink_to(site / "pages.yaml")
        (site / "to-hidden.png").symlink_to(site / ".hidden.png")
        (site / "notes.txt").write_text("notes")
        (site / "to-notes.png").symlink_to(site / "notes.txt")
        (site / ".cache").mkdir()
        (site / ".cache" / "c.png").write_bytes(b"png")
        (site / "to-dot-folder.png").symlink_to(site / ".cache" / "c.png")
        (site / "sub").mkdir()
        (site / "sub" / "deep.png").write_bytes(b"png")
        (site / "to-deep.png").symlink_to(site / "sub" / "deep.png")
        (site / "icon.svg").write_bytes(b"<svg/>")
        (site / "to-svg.png").symlink_to(site / "icon.svg")
        return site

    def test_a_picture(self, site):
        assert site_picture(site, "logo.png") == (site / "logo.png").resolve()
        assert site_picture(site, "alias.png") == (site / "logo.png").resolve()

    def test_a_link_to_another_picture_is_followed(self, site):
        assert site_picture(site, "to-deep.png") == (site / "sub" / "deep.png").resolve()
        # The answer's type comes from the file that is sent: here an SVG, with its sandbox
        assert site_picture(site, "to-svg.png") == (site / "icon.svg").resolve()

    @pytest.mark.parametrize(
        "name",
        [
            "pages.yaml",
            ".hidden.png",
            "folder.png",
            "escape.png",
            "to-route.png",
            "to-pages.png",  # a picture name that leads to pages.yaml
            "to-hidden.png",
            "to-notes.png",
            "to-dot-folder.png",
            "missing.png",
            "../logo.png",
            "..",
            "sub/logo.png",
            "logo.png\x00",
            "logo.png/",
            "",
            "logo.gif",
            "a" * 101 + ".png",
        ],
    )
    def test_refused(self, site, name):
        assert site_picture(site, name) is None

    def test_no_site_folder(self, tmp_path):
        assert site_picture(tmp_path / "none", "logo.png") is None
