import os
import shutil

import pytest

from pdftunnel.config.schema import AccessConfig, Config
from pdftunnel.serve.routes import (
    FileMatch,
    ListingMatch,
    RouteTable,
    request_host,
    site_file,
    site_font,
    site_picture,
)
from pdftunnel.store import DocumentStore, utc_now
from tests.conftest import HOST, OTHER, PDF, get_entry, write_document

CONFIG = Config(hosts=[HOST, OTHER], access=AccessConfig(team_domain="t", audience="aud"))


def build(paths, config: Config = CONFIG) -> RouteTable:
    store = DocumentStore(paths.routes_dir)
    store.scan()
    return RouteTable(paths.routes_dir, config.hosts, store.resolve(config, utc_now()).entries)


def entry_of(paths, doc_id: str):
    store = DocumentStore(paths.routes_dir)
    store.scan()
    return get_entry(store.resolve(CONFIG, utc_now()), doc_id)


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
        (f"{HOST}.", HOST),  # the name written in full: the same name
        (f"{HOST}.:8080", HOST),
        ("Docs.Example.COM.", HOST),
        (f"{HOST}..", f"{HOST}."),  # one dot is dropped, not two
        (".", ""),
        ("", ""),
        (None, ""),
        ("dócs.example.com", ""),
    ],
)
def test_request_host(host, expected):
    assert request_host(host) == expected


def test_a_name_written_in_full_is_the_same_name(table):
    """`docs.example.com.`, with the dot at its end, is what a browser sends when the address
    was typed so. It chooses the same documents, and never another host name's."""
    plain = table.match(HOST, "/docs/a.pdf")
    assert plain is not None
    assert table.match(f"{HOST}.", "/docs/a.pdf") == plain
    assert table.match(f"{HOST}.:8080", "/docs/a.pdf") == plain
    assert table.match(f"{OTHER}.", "/") == table.match(OTHER, "/")
    assert table.match(f"{OTHER}.", "/docs/a.pdf") is None


def test_the_longest_address_owns_its_part_working_or_not(paths):
    """A folder document whose folder is missing answers "not found" for everything under its
    address. The shorter one is not tried: it would start answering for another document's
    part the moment that one's folder went missing, also for one that needs a login."""
    (paths.routes_dir / "docs-d0c5" / "files" / "private").mkdir()
    (paths.routes_dir / "docs-d0c5" / "files" / "private" / "x.pdf").write_bytes(PDF)
    longer = write_document(
        paths,
        "private-pr2v",
        {"host": HOST, "path": "/docs/private/", "dir": "files", "listing": True, "access": True},
    )
    table = build(paths)
    assert table.match(HOST, "/docs/private/x.pdf") is None
    assert table.match(HOST, "/docs/private/") is None
    (longer / "files").mkdir()  # its folder arrives: still its own part, with its own files
    assert table.match(HOST, "/docs/private/x.pdf") is None
    listing = table.match(HOST, "/docs/private/")
    assert isinstance(listing, ListingMatch) and listing.entry.id == "private-pr2v"


def test_host_chooses_among_documents(table, paths):
    other = table.match(OTHER, "/")
    assert isinstance(other, FileMatch) and other.entry.id == "other-0th3"
    assert table.match(f"{OTHER}:443", "/") == other
    assert table.match(OTHER, "/download") is None  # another host name's document


@pytest.mark.parametrize(
    "host",
    [
        "nope.example.com",
        "",
        None,
        "example.com",
        "docs.example.com..",
        ".docs.example.com",
        "docs.example.com.evil.example.",
        ".",
        "..",
        "docs",
        "*",
    ],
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
    # The longest path owns the address, and it has no listing: never the folder `sub` of /docs/
    assert table.match(HOST, "/docs/sub/") is None


def test_symlink_inside_the_folder_is_fine(table, paths):
    match = table.match(HOST, "/docs/alias.pdf")
    assert isinstance(match, FileMatch)
    assert match.path == (paths.routes_dir / "docs-d0c5" / "files" / "a.pdf").resolve()
    assert match.download_name == "alias.pdf"  # the name that was asked, not the link's end


def test_file_link_inside_its_own_folder_is_fine(paths):
    folder = write_document(paths, "linked-l1nk", {"host": HOST, "path": "/l", "file": "now.pdf"})
    (folder / "v2.pdf").write_bytes(PDF)
    (folder / "now.pdf").symlink_to(folder / "v2.pdf")
    match = build(paths).match(HOST, "/l")
    assert isinstance(match, FileMatch) and match.path == (folder / "v2.pdf").resolve()
    # The reader saves the name the owner published, not the one the link leads to
    assert match.download_name == "now.pdf" and match.relative == "now.pdf"


def test_filename_wins_over_the_name_behind_a_link(paths):
    folder = write_document(
        paths,
        "linked-l1nk",
        {"host": HOST, "path": "/l", "file": "now.pdf", "filename": "Price list.pdf"},
        {"v2.pdf": PDF},
    )
    (folder / "now.pdf").symlink_to(folder / "v2.pdf")
    match = build(paths).match(HOST, "/l")
    assert isinstance(match, FileMatch) and match.download_name == "Price list.pdf"


def test_listing(table, paths):
    match = table.match(HOST, "/docs/")
    assert isinstance(match, ListingMatch)
    files = (paths.routes_dir / "docs-d0c5" / "files").resolve()
    assert (match.root, match.directory, match.inside) == (files, files, ())
    assert (match.address, match.above) == ("/docs/", None)
    # no dotfile, no link that leaves files/; the folder inside is a folder, not a file
    assert [p.name for p in table.listing(match.root, match.directory)] == [
        "a.pdf",
        "alias.pdf",
        "b.txt",
    ]
    assert [p.name for p in table.folders(match.root, match.directory)] == ["sub"]
    assert table.listing(match.root) == table.listing(match.root, match.directory)


def test_listing_of_unreadable_dir_is_empty(table, tmp_path):
    assert table.listing(tmp_path / "nowhere") == []
    assert table.folders(tmp_path / "nowhere", tmp_path / "nowhere") == []


class TestAFolderInside:
    """A folder inside a folder document has its own listing when the document has one, under
    the rules that hold for a file. Its address never sends a file."""

    def test_its_own_listing(self, table, paths):
        files = (paths.routes_dir / "docs-d0c5" / "files").resolve()
        match = table.match(HOST, "/docs/sub/")
        assert isinstance(match, ListingMatch) and match.entry.id == "docs-d0c5"
        assert (match.root, match.directory, match.inside) == (files, files / "sub", ("sub",))
        assert (match.address, match.above) == ("/docs/sub/", "/docs/")
        assert [p.name for p in table.listing(match.root, match.directory)] == ["deep.pdf"]
        assert table.folders(match.root, match.directory) == []

    def test_deeper(self, paths):
        files = paths.routes_dir / "docs-d0c5" / "files"
        (files / "sub" / "more" / "last").mkdir(parents=True)
        (files / "sub" / "more" / "x.pdf").write_bytes(PDF)
        table = build(paths)
        match = table.match(HOST, "/docs/sub/more/")
        assert isinstance(match, ListingMatch) and match.inside == ("sub", "more")
        assert (match.address, match.above) == ("/docs/sub/more/", "/docs/sub/")
        assert [p.name for p in table.folders(match.root, match.directory)] == ["last"]
        assert [p.name for p in table.listing(match.root, match.directory)] == ["x.pdf"]
        empty = table.match(HOST, "/docs/sub/more/last/")
        assert isinstance(empty, ListingMatch)
        assert table.listing(empty.root, empty.directory) == []
        file = table.match(HOST, "/docs/sub/more/x.pdf")
        assert isinstance(file, FileMatch) and file.download_name == "x.pdf"

    def test_not_without_a_listing(self, paths):
        """The files stay served, as they always were; no page shows them."""
        (paths.routes_dir / "plain-p1a2" / "files" / "sub").mkdir()
        (paths.routes_dir / "plain-p1a2" / "files" / "sub" / "x.pdf").write_bytes(PDF)
        table = build(paths)
        assert table.match(HOST, "/plain/") is None
        assert table.match(HOST, "/plain/sub/") is None
        assert isinstance(table.match(HOST, "/plain/sub/x.pdf"), FileMatch)

    @pytest.mark.parametrize(
        "url",
        [
            "/docs/sub",  # without its slash: not a file, and nothing is redirected
            "/docs/sub//",
            "/docs//",
            "/docs/./",
            "/docs/../",
            "/docs/sub/../",
            "/docs/sub/./",
            "/docs/sub/../sub/",
            "/docs/../docs/sub/",
            "/docs/.git/",  # a dot folder
            "/docs/.git/hooks/",
            "/docs/sub/.git/",
            "/docs/nope/",
            "/docs/sub/nope/",
            "/docs/a.pdf/",  # a file asked as a folder
            "/docs/sub/deep.pdf/",
            "/docs/alias.pdf/",
            "/docs/sub\x00/",
            "/docs/\x00/",
            "/docs/sub/\x00/",
            "/docs/sub/ /",
            "/docs/Sub/",  # another name
        ],
    )
    def test_not_found(self, paths, url):
        files = paths.routes_dir / "docs-d0c5" / "files"
        (files / ".git" / "hooks").mkdir(parents=True)
        (files / ".git" / "config").write_text("secret\n")
        (files / "sub" / ".git").mkdir()
        assert build(paths).match(HOST, url) is None

    def test_a_dot_folder_is_not_shown(self, paths):
        files = paths.routes_dir / "docs-d0c5" / "files"
        (files / ".git").mkdir()
        (files / "sub" / ".cache").mkdir()
        table = build(paths)
        root = files.resolve()
        assert [p.name for p in table.folders(root, root)] == ["sub"]
        assert table.folders(root, root / "sub") == []

    def test_links_made_by_hand(self, paths, tmp_path):
        """A link to a folder is followed only when what it leads to is a folder inside the
        document's folder of files, with no dot name on its way."""
        docs = paths.routes_dir / "docs-d0c5"
        files = docs / "files"
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        (outside / "a.pdf").write_bytes(PDF)
        (files / ".git").mkdir()
        (files / ".git" / "config").write_text("secret\n")
        (files / "out").symlink_to(outside)  # leaves everything
        (files / "sibling").symlink_to(paths.routes_dir / "plain-p1a2" / "files")
        (files / "own").symlink_to(docs)  # the document's own folder, where route.yaml is
        (files / "self").symlink_to(files)  # the folder of files itself
        (files / "dot").symlink_to(files / ".git")
        (files / "gone").symlink_to(files / "nowhere")
        (files / "loop").symlink_to(files / "loop")
        (files / "also").symlink_to(files / "sub")  # a folder inside: fine
        table = build(paths)
        root = files.resolve()
        for name in ("out", "sibling", "own", "self", "dot", "gone", "loop"):
            assert table.match(HOST, f"/docs/{name}/") is None, name
        for url in ("/docs/own/route.yaml", "/docs/out/a.pdf", "/docs/dot/config"):
            assert table.match(HOST, url) is None, url
        assert [p.name for p in table.folders(root, root)] == ["also", "sub"]
        match = table.match(HOST, "/docs/also/")
        assert isinstance(match, ListingMatch)
        assert (match.directory, match.inside) == (root / "sub", ("also",))
        assert (match.address, match.above) == ("/docs/also/", "/docs/")
        file = table.match(HOST, "/docs/also/deep.pdf")
        assert isinstance(file, FileMatch) and file.path == root / "sub" / "deep.pdf"

    def test_links_to_files_inside_a_folder(self, paths):
        """What the listing of a folder inside shows is what its addresses reach: a link that
        stays in the document's folder of files, never one that leaves it."""
        docs = paths.routes_dir / "docs-d0c5"
        sub = docs / "files" / "sub"
        (sub / "twin.pdf").symlink_to(docs / "files" / "a.pdf")  # leaves sub/, stays inside
        (sub / "notes.txt").symlink_to(docs / "notes.txt")  # leaves files/
        (sub / "hidden.txt").symlink_to(docs / "files" / ".hidden")
        table = build(paths)
        root = (docs / "files").resolve()
        assert [p.name for p in table.listing(root, root / "sub")] == ["deep.pdf", "twin.pdf"]
        twin = table.match(HOST, "/docs/sub/twin.pdf")
        assert isinstance(twin, FileMatch) and twin.download_name == "twin.pdf"
        assert twin.path == root / "a.pdf"
        assert table.match(HOST, "/docs/sub/notes.txt") is None
        assert table.match(HOST, "/docs/sub/hidden.txt") is None

    def test_a_folder_swapped_for_a_link_after_the_listing(self, paths, tmp_path):
        """Looked at again at every request: nothing is remembered about a folder."""
        table = build(paths)
        sub = paths.routes_dir / "docs-d0c5" / "files" / "sub"
        assert isinstance(table.match(HOST, "/docs/sub/"), ListingMatch)
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        (outside / "deep.pdf").write_bytes(PDF)
        shutil.rmtree(sub)
        sub.symlink_to(outside)
        assert table.match(HOST, "/docs/sub/") is None
        assert table.match(HOST, "/docs/sub/deep.pdf") is None

    def test_a_folder_name_that_is_not_utf8(self, paths):
        files = paths.routes_dir / "docs-d0c5" / "files"
        name = os.fsdecode(b"bad\xff")
        try:
            (files / name).mkdir()
        except OSError:
            pytest.skip("this file system takes only UTF-8 names")
        table = build(paths)
        root = files.resolve()
        assert [p.name for p in table.folders(root, root)] == ["sub"]
        assert table.match(HOST, f"/docs/{name}/") is None

    def test_under_another_host_name(self, table):
        assert table.match(OTHER, "/docs/sub/") is None
        assert table.match("nope.example.com", "/docs/sub/") is None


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
    documents = store.resolve(CONFIG, utc_now())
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


class TestSiteFont:
    """The fonts of the owner's stylesheet: the rules of a picture, kind by kind."""

    @pytest.fixture
    def site(self, paths, tmp_path):
        site = paths.site_dir
        site.mkdir()
        (site / "round.woff2").write_bytes(b"wOF2")
        (site / "UPPER.WOFF2").write_bytes(b"wOF2")
        (site / "logo.png").write_bytes(b"png")
        (site / "pages.yaml").write_text("x: {}")
        (site / "custom.css").write_text("h1{}")
        (site / ".hidden.woff2").write_bytes(b"wOF2")
        (site / "folder.woff2").mkdir()
        (tmp_path / "outside.woff2").write_bytes(b"wOF2")
        (site / "escape.woff2").symlink_to(tmp_path / "outside.woff2")
        (site / "alias.woff2").symlink_to(site / "round.woff2")
        (site / "to-route.woff2").symlink_to(paths.routes_dir / "catalogue-k3f9" / "catalogue.pdf")
        (site / "to-pages.woff2").symlink_to(site / "pages.yaml")
        (site / "to-css.woff2").symlink_to(site / "custom.css")
        (site / "to-hidden.woff2").symlink_to(site / ".hidden.woff2")
        (site / ".cache").mkdir()
        (site / ".cache" / "c.woff2").write_bytes(b"wOF2")
        (site / "to-dot-folder.woff2").symlink_to(site / ".cache" / "c.woff2")
        (site / "sub").mkdir()
        (site / "sub" / "deep.woff2").write_bytes(b"wOF2")
        (site / "to-deep.woff2").symlink_to(site / "sub" / "deep.woff2")
        # One kind never leads to the other: the type sent is the type that was asked
        (site / "to-picture.woff2").symlink_to(site / "logo.png")
        (site / "to-font.png").symlink_to(site / "round.woff2")
        (site / "old.woff").write_bytes(b"wOFF")
        (site / "old.ttf").write_bytes(b"ttf")
        return site

    def test_a_font(self, site):
        assert site_font(site, "round.woff2") == (site / "round.woff2").resolve()
        assert site_font(site, "UPPER.WOFF2") == (site / "UPPER.WOFF2").resolve()
        assert site_font(site, "alias.woff2") == (site / "round.woff2").resolve()
        assert site_font(site, "to-deep.woff2") == (site / "sub" / "deep.woff2").resolve()

    @pytest.mark.parametrize(
        "name",
        [
            "pages.yaml",
            "custom.css",
            ".hidden.woff2",
            "folder.woff2",
            "escape.woff2",
            "to-route.woff2",
            "to-pages.woff2",
            "to-css.woff2",
            "to-hidden.woff2",
            "to-dot-folder.woff2",
            "to-picture.woff2",
            "to-font.png",
            "missing.woff2",
            "../round.woff2",
            "..",
            "sub/deep.woff2",
            "round.woff2\x00",
            "round.woff2/",
            "",
            "old.woff",
            "old.ttf",
            "logo.png",  # a picture is no font
            "a" * 101 + ".woff2",
        ],
    )
    def test_refused(self, site, name):
        assert site_font(site, name) is None

    def test_a_picture_name_never_gets_a_font(self, site):
        assert site_picture(site, "round.woff2") is None
        assert site_picture(site, "to-font.png") is None

    def test_what_site_serves_is_a_picture_or_a_font(self, site):
        assert site_file(site, "logo.png") == (site / "logo.png").resolve()
        assert site_file(site, "round.woff2") == (site / "round.woff2").resolve()
        for name in ("pages.yaml", "custom.css", "to-picture.woff2", "to-font.png", "old.ttf"):
            assert site_file(site, name) is None

    def test_no_site_folder(self, tmp_path):
        assert site_font(tmp_path / "none", "round.woff2") is None
