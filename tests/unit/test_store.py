import logging
import os

import pytest

from pdftunnel.config.schema import AccessConfig, Config
from pdftunnel.store import ID_PATTERN, Documents, DocumentStore, read_document, utc_now
from tests.conftest import (
    HOST,
    OTHER,
    PDF,
    get_entry,
    replace_keeping_time_and_size,
    touch_change_time,
    write_document,
)

CONFIG = Config(hosts=[HOST, OTHER], access=AccessConfig(team_domain="t", audience="aud"))
GOOD = f"host: {HOST}\npath: /good\nfile: a.pdf\n"


def resolve(paths, config: Config = CONFIG) -> Documents:
    store = DocumentStore(paths.routes_dir)
    store.scan()
    return store.resolve(config, utc_now())


@pytest.mark.parametrize(
    "name", ["price-list-k3f9", "a-0000", "doc-abcd", "catalogue-2027", "a" * 41 + "-abcd"]
)
def test_good_ids(name):
    assert ID_PATTERN.fullmatch(name)


@pytest.mark.parametrize(
    "name",
    [
        "catalogue",
        "-abcd",
        "price-list-K3F9",
        "price-list-k3f",
        "price_list-k3f9",
        "a" * 42 + "-abcd",
        "price-list-k3f9 ",
        "price-list-k3f9\n",
        "abcd",
        "café-abcd",
    ],
)
def test_bad_ids(name):
    assert not ID_PATTERN.fullmatch(name)


def test_the_fixture_documents(paths):
    documents = resolve(paths)
    ids = [e.id for e in documents.entries]
    assert ids == sorted(ids) and "catalogue-k3f9" in ids
    assert {e.id for e in documents.broken} == set()
    off = documents.get("off-0ff1")
    assert off is not None and not off.served and not off.broken
    assert documents.get("nope-n0p3") is None
    assert documents.summary() == f"{len(ids) - 1} served, 1 off, 0 broken"


def test_ignored_folders_and_files(paths, caplog):
    write_document(paths, ".incoming", {"host": HOST, "path": "/x", "file": "a.pdf"})
    write_document(paths, ".trash", None, {"20261203T101200Z-doc-abcd/document/route.yaml": b""})
    write_document(paths, ".hidden-abcd", {"host": HOST, "path": "/x", "file": "a.pdf"})
    (paths.routes_dir / ".route.yaml.tmp").write_text("x")
    (paths.routes_dir / "loose.pdf").write_bytes(PDF)
    write_document(paths, "catalogue", {"host": HOST, "path": "/c", "file": "a.pdf"})
    write_document(paths, "Upper-ABCD", None)
    (paths.routes_dir / "a_link").symlink_to(paths.routes_dir / "catalogue")
    store = DocumentStore(paths.routes_dir)
    with caplog.at_level(logging.WARNING):
        store.scan()
        store.scan()
        os.utime(paths.routes_dir / "catalogue")
        store.scan()
    documents = store.resolve(CONFIG, utc_now())
    ids = {e.id for e in documents.entries}
    assert not ids & {".incoming", ".trash", ".hidden-abcd", "catalogue", "Upper-ABCD", "a_link"}
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    # one warning per name while the process runs, and none for dot folders or plain files
    assert sorted(w.split()[0] for w in warnings) == [
        "routes/Upper-ABCD",
        "routes/a_link",
        "routes/catalogue",
    ]


def test_a_dot_folder_with_a_route_yaml_is_never_a_document(paths):
    write_document(
        paths, ".trash-abcd", {"host": HOST, "path": "/t", "file": "a.pdf"}, {"a.pdf": PDF}
    )
    assert resolve(paths).get(".trash-abcd") is None


def test_folder_without_route_yaml_is_broken(paths):
    write_document(paths, "empty-e0e0", None, {"a.pdf": PDF})
    entry = resolve(paths).get("empty-e0e0")
    assert entry is not None and entry.broken and entry.document is None
    assert entry.problem == "no route.yaml in the folder"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("host: [", "route.yaml: not valid YAML:"),
        ("", "route.yaml is empty"),
        ("- a\n- b\n", "route.yaml: the top level must be a mapping"),
        (f"host: {HOST}\npath: nope\nfile: a.pdf\n", "path: must start with /"),
        (
            f'host: {HOST}\npath: "/a\\nb"\nfile: a.pdf\n',
            "path: must not contain ?, # or control characters",
        ),
        (f"host: {HOST}\npath: /a\n", "needs exactly one of file: or dir:"),
        (f"host: {HOST}\npath: /a\nfile: a.pdf\nflie: x\n", "flie: Extra inputs"),
        ("path: /a\nfile: a.pdf\n", "host: Field required"),
        # What PyYAML raises no YAMLError for. Each one, uncaught, ended the reading of every
        # document: a day that does not exist, very deep nesting, half a character
        # After "not valid YAML:" come Python's own words, which 3.14 changed
        (GOOD + "created: 2026-02-30\n", "route.yaml: not valid YAML: day "),
        (GOOD + "created: 0000-01-01\n", "route.yaml: not valid YAML: year "),
        (GOOD + "title: " + "[" * 3000 + "]" * 3000 + "\n", "route.yaml: not valid YAML:"),
        (GOOD + 'title: "x\\uD800"\n', "route.yaml: not valid YAML: a text holds half a"),
        (GOOD + 'path: "/a\\uDCFF"\n', "route.yaml: not valid YAML: a text holds half a"),
        # A pin is a time, like `created`
        (GOOD + "pinned: yes\n", "pinned: must be a time such as"),
        (GOOD + "pinned: soon\n", "pinned: must be a time such as"),
        (GOOD + "pinned: 3\n", "pinned: must be a time such as"),
        # It loads, and then cannot be brought to UTC
        (GOOD + "created: 0001-01-01T00:00:00+23:00\n", "created: is outside the calendar"),
        (GOOD + 'updated: "9999-12-31T23:59:59-23:00"\n', "updated: is outside the calendar"),
    ],
)
def test_broken_route_yaml(paths, text, problem):
    write_document(paths, "broken-b4d1", text)
    entry = resolve(paths).get("broken-b4d1")
    assert entry is not None and entry.broken and entry.problem is not None
    assert entry.problem.startswith(problem)
    assert "\n" not in entry.problem


def test_unreadable_route_yaml(paths):
    write_document(paths, "binary-b1n4", None)
    (paths.routes_dir / "binary-b1n4" / "route.yaml").write_bytes(b"\xff\xfe\x00")
    entry = resolve(paths).get("binary-b1n4")
    assert entry is not None and entry.problem is not None
    assert entry.problem.startswith("cannot read route.yaml")
    (paths.routes_dir / "binary-b1n4" / "route.yaml").chmod(0)
    if os.geteuid() != 0:
        entry = resolve(paths).get("binary-b1n4")
        assert entry is not None and entry.problem == "cannot read route.yaml: Permission denied"


def test_a_broken_document_does_not_hide_the_others(paths):
    write_document(paths, "broken-b4d1", "host: [")
    documents = resolve(paths)
    assert len(documents.broken) == 1
    entry = documents.get("catalogue-k3f9")
    assert entry is not None and entry.served


def test_host_not_in_hosts_is_broken(paths):
    documents = resolve(paths, Config(hosts=[HOST]))
    entry = documents.get("other-0th3")
    assert entry is not None and entry.broken
    assert entry.problem == f"host: {OTHER} is not one of hosts: in config.yaml"


def test_access_document_without_access_settings_is_broken(paths):
    documents = resolve(paths, Config(hosts=[HOST, OTHER]))
    entry = documents.get("private-pr1v")
    assert entry is not None and entry.broken and entry.problem is not None
    assert "access.team_domain and access.audience" in entry.problem
    assert get_entry(documents, "catalogue-k3f9").served


def test_same_address_twice_the_first_id_wins(paths):
    write_document(paths, "aaa-1111", {"host": HOST, "path": "/download", "file": "a.pdf"})
    write_document(paths, "zzz-1111", {"host": HOST, "path": "/download/", "file": "a.pdf"})
    documents = resolve(paths)
    assert get_entry(documents, "aaa-1111").served
    for doc_id in ("download-a1b2", "zzz-1111"):
        entry = documents.get(doc_id)
        assert entry is not None and entry.problem == "address already used by aaa-1111"


def test_same_address_on_another_host_is_no_clash(paths):
    write_document(paths, "aaa-1111", {"host": OTHER, "path": "/download", "file": "a.pdf"})
    documents = resolve(paths)
    assert get_entry(documents, "aaa-1111").served and get_entry(documents, "download-a1b2").served


def test_a_switched_off_document_takes_no_address(paths):
    write_document(
        paths, "aaa-1111", {"host": HOST, "path": "/download", "file": "a.pdf", "enabled": False}
    )
    documents = resolve(paths)
    assert get_entry(documents, "download-a1b2").served
    entry = documents.get("aaa-1111")
    assert entry is not None and not entry.broken and not entry.served


def test_a_broken_document_takes_no_address(paths):
    write_document(
        paths, "aaa-1111", {"host": "nope.example.net", "path": "/download", "file": "a.pdf"}
    )
    documents = resolve(paths)
    assert get_entry(documents, "download-a1b2").served and get_entry(documents, "aaa-1111").broken


def test_a_file_and_a_folder_address_differ(paths):
    write_document(paths, "aaa-1111", {"host": HOST, "path": "/docs", "file": "a.pdf"})
    documents = resolve(paths)
    assert get_entry(documents, "aaa-1111").served and get_entry(documents, "docs-d0c5").served


def test_missing_file_is_not_broken(paths):
    entry = resolve(paths).get("missing-m1ss")
    assert entry is not None and entry.served and not entry.broken


def test_document_folder_that_is_a_link_is_broken(paths, tmp_path):
    (paths.routes_dir / "linked-f0ld").symlink_to(paths.routes_dir / "catalogue-k3f9")
    entry = resolve(paths).get("linked-f0ld")
    assert entry is not None and entry.problem is not None and "symbolic link" in entry.problem


def test_missing_routes_folder_is_no_documents(tmp_path):
    store = DocumentStore(tmp_path / "nowhere")
    assert not store.scan()
    assert store.resolve(CONFIG, utc_now()).entries == ()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_unreadable_routes_folder_keeps_the_documents(paths, caplog):
    store = DocumentStore(paths.routes_dir)
    store.scan()
    before = store.resolve(CONFIG, utc_now())
    paths.routes_dir.chmod(0)
    try:
        with caplog.at_level(logging.WARNING):
            assert not store.scan()
            assert not store.scan()
    finally:
        paths.routes_dir.chmod(0o755)
    assert store.resolve(CONFIG, utc_now()) == before
    assert caplog.text.count("Cannot read") == 1
    assert not store.scan()  # readable again, nothing changed


class TestScan:
    def test_nothing_changed(self, paths):
        store = DocumentStore(paths.routes_dir)
        assert store.scan()
        assert not store.scan()

    def test_add_change_break_repair_remove(self, paths):
        store = DocumentStore(paths.routes_dir)
        store.scan()
        folder = write_document(
            paths, "new-n3w1", {"host": HOST, "path": "/new", "file": "a.pdf"}, {"a.pdf": PDF}
        )
        assert store.scan()
        assert get_entry(store.resolve(CONFIG, utc_now()), "new-n3w1").served
        _rewrite(folder, f"host: {HOST}\npath: /new\nfile: a.pdf\nenabled: false\n")
        assert store.scan()
        assert not get_entry(store.resolve(CONFIG, utc_now()), "new-n3w1").served
        _rewrite(folder, "host: [")
        assert store.scan()
        assert get_entry(store.resolve(CONFIG, utc_now()), "new-n3w1").broken
        _rewrite(folder, f"host: {HOST}\npath: /new\nfile: a.pdf\n")
        assert store.scan()
        assert get_entry(store.resolve(CONFIG, utc_now()), "new-n3w1").served
        (folder / "route.yaml").unlink()
        assert store.scan()
        assert (
            get_entry(store.resolve(CONFIG, utc_now()), "new-n3w1").problem
            == "no route.yaml in the folder"
        )
        (folder / "a.pdf").unlink()
        folder.rmdir()
        assert store.scan()
        assert store.resolve(CONFIG, utc_now()).get("new-n3w1") is None

    @pytest.mark.parametrize("in_place", [False, True])
    def test_replaced_by_a_file_of_the_same_time_and_size(self, paths, in_place):
        """`cp -p`, or a prepared route.yaml moved into place: the time and the size say
        nothing, and the document was not read again. The change time tells."""
        folder = write_document(
            paths, "same-s4m3", {"host": HOST, "path": "/one", "file": "a.pdf"}, {"a.pdf": PDF}
        )
        store = DocumentStore(paths.routes_dir)
        store.scan()
        before = get_entry(store.resolve(CONFIG, utc_now()), "same-s4m3").document
        assert before is not None and before.path == "/one"
        text = (folder / "route.yaml").read_text(encoding="utf-8").replace("/one", "/two")
        replace_keeping_time_and_size(folder / "route.yaml", text, in_place=in_place)
        assert store.scan()
        after = get_entry(store.resolve(CONFIG, utc_now()), "same-s4m3").document
        assert after is not None and after.path == "/two"
        assert not store.scan()

    def test_touched_and_not_changed_is_read_again_and_is_no_change(self, paths, monkeypatch):
        """A chmod, a chown, a backup that links the file: its change time moves. It is read
        again, and with nothing new in it there is nothing to reload or to say."""
        store = DocumentStore(paths.routes_dir)
        store.scan()
        before = store.resolve(CONFIG, utc_now())
        read: list[str] = []
        original = read_document

        def spy(folder):
            read.append(folder.name)
            return original(folder)

        monkeypatch.setattr("pdftunnel.store.read_document", spy)
        touch_change_time(paths.routes_dir / "secret-x9y8" / "route.yaml")
        assert not store.scan()
        assert read == ["secret-x9y8"] and store.resolve(CONFIG, utc_now()) == before
        assert not store.scan() and read == ["secret-x9y8"]  # and not once more
        # A broken one that is touched stays the same broken one
        folder = write_document(paths, "broken-b4d1", "host: [")
        assert store.scan()
        touch_change_time(folder / "route.yaml")
        assert not store.scan()

    def test_only_changed_documents_are_read_again(self, paths, monkeypatch):
        store = DocumentStore(paths.routes_dir)
        store.scan()
        read: list[str] = []
        original = read_document

        def spy(folder):
            read.append(folder.name)
            return original(folder)

        monkeypatch.setattr("pdftunnel.store.read_document", spy)
        _rewrite(paths.routes_dir / "secret-x9y8", f"host: {HOST}\npath: /s2\nfile: s.pdf\n")
        assert store.scan()
        assert read == ["secret-x9y8"]


def test_report_once_and_when_the_problem_changes(paths, caplog):
    store = DocumentStore(paths.routes_dir)
    folder = write_document(paths, "broken-b4d1", "host: [")
    with caplog.at_level(logging.INFO):
        store.scan()
        store.report(store.resolve(CONFIG, utc_now()))
        store.report(store.resolve(CONFIG, utc_now()))
        _rewrite(folder, f"host: {HOST}\npath: nope\nfile: a.pdf\n")
        store.scan()
        store.report(store.resolve(CONFIG, utc_now()))
        _rewrite(folder, f"host: {HOST}\npath: /fixed\nfile: a.pdf\n")
        store.scan()
        store.report(store.resolve(CONFIG, utc_now()))
        store.report(store.resolve(CONFIG, utc_now()))
    lines = [r.getMessage() for r in caplog.records if "broken-b4d1" in r.getMessage()]
    assert len(lines) == 3
    assert "not valid YAML" in lines[0] and "must start with /" in lines[1]
    assert lines[2] == "routes/broken-b4d1 works again"


def test_a_file_yaml_cannot_load_breaks_one_document_and_the_scan_goes_on(paths):
    store = DocumentStore(paths.routes_dir)
    store.scan()
    write_document(paths, "dated-d4t3", GOOD + "created: 2026-02-30\n")
    assert store.scan()
    write_document(
        paths, "later-l4t3", {"host": HOST, "path": "/later", "file": "a.pdf"}, {"a.pdf": PDF}
    )
    assert store.scan()  # the scan still works: what comes later is seen
    documents = store.resolve(CONFIG, utc_now())
    assert get_entry(documents, "dated-d4t3").broken
    assert get_entry(documents, "later-l4t3").served
    assert get_entry(documents, "catalogue-k3f9").served


def test_a_day_alone_with_and_without_quotes(paths):
    write_document(paths, "dated-d4y1", GOOD + 'created: 2026-12-03\nupdated: "2026-12-04"\n')
    document = get_entry(resolve(paths), "dated-d4y1").document
    assert document is not None and document.created is not None and document.updated is not None
    assert document.created.isoformat() == "2026-12-03T00:00:00+00:00"
    assert document.updated.isoformat() == "2026-12-04T00:00:00+00:00"


def test_times_with_and_without_quotes(paths):
    write_document(
        paths,
        "timed-t1m3",
        f"host: {HOST}\npath: /t\nfile: a.pdf\n"
        'created: 2026-12-03T10:12:00Z\nupdated: "2026-12-04T10:12:00Z"\n',
    )
    entry = resolve(paths).get("timed-t1m3")
    assert entry is not None and entry.document is not None
    created, updated = entry.document.created, entry.document.updated
    assert created is not None and created.isoformat() == "2026-12-03T10:12:00+00:00"
    assert updated is not None and updated.isoformat() == "2026-12-04T10:12:00+00:00"


def _rewrite(folder, text: str) -> None:
    """Write route.yaml and move its time on, so a scan sees the change within one second."""
    file = folder / "route.yaml"
    file.write_text(text)
    stat = file.stat()
    os.utime(file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
