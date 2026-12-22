import hashlib
import json
import logging
import os
from pathlib import Path

import pytest
import yaml

from pdftunnel.cli import EXIT_CONFIG_ERROR, EXIT_FAILED, main
from pdftunnel.config.loader import load_config
from pdftunnel.config.pages import SitePages
from pdftunnel.migrate import HalfDoneError, MigrateError, carry_out, make_plan
from pdftunnel.paths import ConfigPaths
from pdftunnel.serve import FileMatch, ListingMatch, RouteTable, site_picture
from pdftunnel.store import DocumentStore, readable_part, utc_now
from tests.conftest import PDF

pytestmark = pytest.mark.usefixtures("clean_env", "restore_logging")

HOST = "docs.example.com"
V1_CONFIG = """
routes:
  - path: /
    file: catalogue.pdf
    filename: "Catálogo 2026.pdf"
  - path: /download
    file: catalogue.pdf
    disposition: attachment
  - path: /secret-k7f3q9x2
    file: catalogue.pdf
    listed: false
  - path: /docs/
    dir: docs
    listing: true
    title: Documents
  - path: /escape
    file: escape.txt
  - path: /missing
    file: gone.pdf
site:
  title: My files
  index: true
cache:
  max_age: 120
access:
  team_domain: t
  audience: aud
"""


@pytest.fixture
def restore_logging():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.fixture
def old(tmp_path: Path) -> ConfigPaths:
    """A 1.x folder: the one 1.1's tests used, with routes and counters."""
    paths = ConfigPaths(tmp_path / "config")
    files = paths.files_dir
    files.mkdir(parents=True)
    (files / "catalogue.pdf").write_bytes(PDF)
    (files / "old.pdf").write_bytes(PDF)
    (files / ".secret.pdf").write_bytes(PDF)
    (files / "docs").mkdir()
    (files / "docs" / "a.pdf").write_bytes(PDF)
    (files / "docs" / "b.txt").write_text("hello\n")
    (files / "docs" / ".hidden").write_text("no\n")
    (files / "docs" / "sub").mkdir()
    (files / "docs" / "sub" / "deep.pdf").write_bytes(PDF)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n")
    (files / "escape.txt").symlink_to(outside)
    (files / "docs" / "alias.pdf").symlink_to(files / "catalogue.pdf")
    (files / "docs" / "away.txt").symlink_to(outside)
    paths.config_file.write_text(V1_CONFIG)
    paths.state_dir.mkdir()
    paths.counters_file.write_text(json.dumps({"/": 10, "/docs/": 4, "/gone-route": 2}))
    return paths


def snapshot(root: Path) -> dict[str, bytes | str]:
    tree: dict[str, bytes | str] = {}
    for path in sorted(root.rglob("*")):
        key = str(path.relative_to(root))
        if path.is_symlink():
            tree[key] = f"-> {path.readlink()}"
        elif path.is_file():
            tree[key] = path.read_bytes()
        else:
            tree[key] = "dir"
    return tree


def ids_of(plan) -> dict[str, str]:
    return {p.route.path: p.doc_id for p in plan.documents}


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Price list", "price-list"),
        ("Catálogo 2026.pdf", "catalogo-2026-pdf"),
        ("  --Hello,  World!--  ", "hello-world"),
        ("/docs/", "docs"),
        ("/", "doc"),
        ("¿¡!?", "doc"),
        ("Ñandú", "nandu"),
        ("a" * 39 + " b", "a" * 39),  # cut at 40 leaves a hyphen at the end: removed
        ("x" * 50, "x" * 40),
    ],
)
def test_readable_part(label, expected):
    assert readable_part(label) == expected


def test_the_plan_and_its_ids(old):
    plan = make_plan(old, HOST, [])
    ids = ids_of(plan)
    digest = hashlib.sha256(b"/").hexdigest()
    assert ids["/"] == f"catalogo-2026-pdf-{digest[:4]}"
    assert ids["/docs/"].startswith("documents-")
    assert ids["/download"].startswith("catalogue-pdf-")
    assert len(set(ids.values())) == len(ids)
    text = "\n".join(plan.lines)
    assert plan.lines[0].startswith("Stop the 1.x container first")
    assert "escape.txt is a link that leaves files/: not copied" in text
    assert "docs/away.txt is a link that leaves files/: not copied" in text
    assert "files/gone.pdf is missing" in text
    assert "Careful: documents marked listed: true" in text
    assert "a list page for docs.example.com titled 'My files'" in text
    assert "2 count(s) move to the new ids; 1 of addresses that are no longer routes" in text


def test_the_same_readable_part_takes_the_next_four(old):
    old.config_file.write_text(
        "routes:\n  - path: /a\n    file: x.pdf\n    title: Same\n"
        "  - path: /b\n    file: x.pdf\n    title: Same\n"
    )
    ids = ids_of(make_plan(old, HOST, []))
    assert ids["/a"] != ids["/b"]
    assert all(doc_id.startswith("same-") for doc_id in ids.values())


def test_the_dry_run_changes_nothing(old, monkeypatch, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(old.config_dir))
    before = snapshot(old.config_dir)
    assert main(["migrate", "--host", HOST]) == 0
    assert main(["migrate", "--host", HOST, "--dry-run"]) == 0
    assert snapshot(old.config_dir) == before
    out = capsys.readouterr().out
    assert "Nothing was changed. Run again with --no-dry-run to do it." in out


def test_the_ids_of_the_plan_are_the_ids_of_the_real_run(old, monkeypatch, capsys):
    planned = ids_of(make_plan(old, HOST, []))
    monkeypatch.setenv("CONFIG_DIR", str(old.config_dir))
    assert main(["migrate", "--host", HOST, "--no-dry-run"]) == 0
    made = sorted(p.name for p in old.routes_dir.iterdir())
    assert made == sorted(planned.values())
    assert "files/ was left as it is" in capsys.readouterr().out


def test_the_migrated_folder_is_a_working_2_0_folder(old):
    plan = make_plan(old, HOST, [])
    ids = ids_of(plan)
    carry_out(plan, old)
    config = load_config(old)
    assert config.hosts == [HOST] and config.cache.max_age == 120
    assert config.access.team_domain == "t.cloudflareaccess.com"
    assert (old.config_dir / "config.v1.yaml").read_text() == V1_CONFIG
    store = DocumentStore(old.routes_dir)
    store.scan()
    documents = store.resolve(config, utc_now())
    assert documents.broken == []
    table = RouteTable(old.routes_dir, config.hosts, documents.entries)
    root = table.match(HOST, "/")
    assert isinstance(root, FileMatch) and root.download_name == "Catálogo 2026.pdf"
    assert root.entry.id == ids["/"] and root.document.listed  # written out
    secret = table.match(HOST, "/secret-k7f3q9x2")
    assert isinstance(secret, FileMatch) and not secret.document.listed
    download = table.match(HOST, "/download")
    assert isinstance(download, FileMatch) and download.document.disposition.value == "attachment"
    listing = table.match(HOST, "/docs/")
    assert isinstance(listing, ListingMatch) and listing.document.title == "Documents"
    assert [p.name for p in table.listing(listing.directory)] == ["a.pdf", "alias.pdf", "b.txt"]
    assert table.match(HOST, "/docs/sub/deep.pdf") is not None
    route = yaml.safe_load((old.routes_dir / ids["/"] / "route.yaml").read_text())
    assert "created" not in route and "updated" not in route


def test_only_what_1x_served_is_copied(old):
    plan = make_plan(old, HOST, [])
    ids = ids_of(plan)
    carry_out(plan, old)
    docs = old.routes_dir / ids["/docs/"] / "files"
    names = sorted(str(p.relative_to(docs)) for p in docs.rglob("*") if p.is_file())
    assert names == ["a.pdf", "alias.pdf", "b.txt", "sub/deep.pdf"]
    alias = docs / "alias.pdf"
    assert not alias.is_symlink() and alias.read_bytes() == PDF  # a copy, not a link
    escape = old.routes_dir / ids["/escape"]
    assert sorted(p.name for p in escape.iterdir()) == ["route.yaml"]  # the link left files/
    assert not list(old.routes_dir.rglob(".*"))  # no dotfile came along
    # Each route has its own copy of the one 1.x file
    assert (old.routes_dir / ids["/download"] / "catalogue.pdf").read_bytes() == PDF
    assert (old.files_dir / "docs" / "alias.pdf").is_symlink()  # files/ untouched


def test_the_counters_are_carried(old):
    plan = make_plan(old, HOST, [])
    ids = ids_of(plan)
    carry_out(plan, old)
    assert json.loads(old.counters_file.read_text()) == {ids["/"]: 10, ids["/docs/"]: 4}
    v1 = json.loads((old.state_dir / "counters.v1.json").read_text())
    assert v1 == {"/": 10, "/docs/": 4, "/gone-route": 2}


def test_without_counters(old):
    old.counters_file.unlink()
    plan = make_plan(old, HOST, [])
    assert "none, nothing to carry over" in "\n".join(plan.lines)
    carry_out(plan, old)
    assert not old.counters_file.exists()


def test_an_index_page_becomes_a_list_page_that_loads(old):
    carry_out(make_plan(old, HOST, []), old)
    pages = SitePages(old.pages_file, old.site_dir, site_picture)
    pages.load(load_config(old))
    page = pages.get(HOST)
    assert page is not None and page.title == "My files"


def test_no_index_page_no_pages_file(old):
    old.config_file.write_text(V1_CONFIG.replace("index: true", "index: false"))
    plan = make_plan(old, HOST, [])
    assert "not written (the 1.x index page was off): no list pages" in "\n".join(plan.lines)
    carry_out(plan, old)
    assert not old.site_dir.exists()


def test_a_pages_file_that_is_there_is_left_alone(old):
    old.site_dir.mkdir()
    old.pages_file.write_text("mine\n")
    plan = make_plan(old, HOST, [])
    assert "already there, left as it is" in "\n".join(plan.lines)
    carry_out(plan, old)
    assert old.pages_file.read_text() == "mine\n"


def test_custom_css_is_mentioned(old):
    old.custom_css.write_text("main { color: red }")
    assert "custom.css: it was written for the 1.x pages" in "\n".join(
        make_plan(old, HOST, []).lines
    )


def test_a_route_with_another_host(old):
    plan = make_plan(old, HOST, ["/docs=catalogue.example.org", "/download/=other.example.org"])
    hosts = {p.route.path: p.host for p in plan.documents}
    assert hosts["/docs/"] == "catalogue.example.org"
    assert hosts["/download"] == "other.example.org" and hosts["/"] == HOST
    assert plan.hosts == [HOST, "other.example.org", "catalogue.example.org"]  # by route order
    carry_out(plan, old)
    assert load_config(old).hosts == plan.hosts


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        (["--host", "https://x"], "--host https://x: must be a host name"),
        (["--host", HOST, "--route", "/docs"], "--route /docs: write it PATH=HOST"),
        (["--host", HOST, "--route", "/nope=x.example"], "no 1.x route has the path /nope"),
        (["--host", HOST, "--route", "/docs/=bad host"], "--route /docs/=bad host: must be"),
    ],
)
def test_bad_options(old, monkeypatch, capsys, args, problem):
    monkeypatch.setenv("CONFIG_DIR", str(old.config_dir))
    assert main(["migrate", *args]) == EXIT_CONFIG_ERROR
    assert problem in capsys.readouterr().err


def test_both_flags_at_once_are_refused(old, monkeypatch, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(old.config_dir))
    with pytest.raises(SystemExit) as info:
        main(["migrate", "--host", HOST, "--dry-run", "--no-dry-run"])
    assert info.value.code == 2


def test_no_dry_run_twice_is_refused(old, monkeypatch, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(old.config_dir))
    assert main(["migrate", "--host", HOST, "--no-dry-run"]) == 0
    after = snapshot(old.config_dir)
    assert main(["migrate", "--host", HOST, "--no-dry-run"]) == EXIT_CONFIG_ERROR
    assert "already a 2.0 file" in capsys.readouterr().err
    assert snapshot(old.config_dir) == after


def test_a_half_done_migration_says_what_to_remove(old):
    (old.routes_dir / "something-abcd").mkdir(parents=True)
    with pytest.raises(MigrateError) as info:
        make_plan(old, HOST, [])
    assert "remove routes/" in info.value.problems[0]
    assert "counters.v1.json" in info.value.problems[0]


def test_dot_folders_under_routes_do_not_count(old):
    (old.routes_dir / ".trash").mkdir(parents=True)
    assert make_plan(old, HOST, []).documents


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (None, "there is nothing to migrate"),
        ("routes: [", "not valid YAML"),
        ("- a\n", "the top level must be a mapping"),
        ("routes: [{path: nope, file: a.pdf}]\n", "not a valid 1.x file either"),
    ],
)
def test_refused_folders(old, text, problem):
    if text is None:
        old.config_file.unlink()
    else:
        old.config_file.write_text(text)
    with pytest.raises(MigrateError) as info:
        make_plan(old, HOST, [])
    assert any(problem in line for line in info.value.problems)


def test_an_unreadable_counters_file_is_refused(old):
    old.counters_file.write_text("{nope")
    with pytest.raises(MigrateError, match="cannot read"):
        make_plan(old, HOST, [])
    old.counters_file.write_text("[1, 2]")
    with pytest.raises(MigrateError, match="not a set of counters"):
        make_plan(old, HOST, [])


def test_a_title_2_0_refuses_is_named_in_the_plan(old):
    old.config_file.write_text(
        "routes:\n  - path: /a\n    file: catalogue.pdf\n    title: '" + "x" * 130 + "'\n"
    )
    text = "\n".join(make_plan(old, HOST, []).lines)
    assert "route.yaml will be broken: title: must have 1 to 120 characters" in text


def test_an_empty_1x_file(old):
    old.config_file.write_text("")
    plan = make_plan(old, HOST, [])
    assert plan.documents == [] and "0 route(s)" in plan.lines[2]


def test_linked_folders_inside_and_outside_files(old, tmp_path):
    docs = old.files_dir / "docs"
    (old.files_dir / "shared").mkdir()
    (old.files_dir / "shared" / "s.pdf").write_bytes(PDF)
    (docs / "shared").symlink_to(old.files_dir / "shared")  # stays in files/: 1.x served it
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "e.pdf").write_bytes(PDF)
    (docs / "elsewhere").symlink_to(elsewhere)  # leaves files/: 1.x refused it
    (docs / "loop").symlink_to(docs)  # back to itself: copied once, not forever
    (docs / "dangling.pdf").symlink_to(old.files_dir / "nothing.pdf")
    plan = make_plan(old, HOST, [])
    text = "\n".join(plan.lines)
    assert "files/docs/elsewhere is a link that leaves files/: not copied" in text
    assert "files/docs/dangling.pdf is a link to nothing: not copied" in text
    ids = ids_of(plan)
    carry_out(plan, old)
    copied = old.routes_dir / ids["/docs/"] / "files"
    names = sorted(str(p.relative_to(copied)) for p in copied.rglob("*") if p.is_file())
    assert names == ["a.pdf", "alias.pdf", "b.txt", "shared/s.pdf", "sub/deep.pdf"]


def test_a_folder_route_whose_folder_is_missing(old):
    old.config_file.write_text("routes:\n  - path: /x/\n    dir: nowhere\n")
    plan = make_plan(old, HOST, [])
    assert "files/nowhere/ is missing" in "\n".join(plan.lines)
    carry_out(plan, old)
    folder = old.routes_dir / plan.documents[0].doc_id
    assert sorted(p.name for p in folder.iterdir()) == ["route.yaml"]


def test_a_file_called_route_yaml(old):
    (old.files_dir / "route.yaml").write_text("x")
    old.config_file.write_text("routes:\n  - path: /x\n    file: route.yaml\n")
    text = "\n".join(make_plan(old, HOST, []).lines)
    assert "its file is called route.yaml: rename it after migrating" in text


def test_an_unreadable_config_file(old):
    old.config_file.write_bytes(b"routes: [\xff]")
    with pytest.raises(MigrateError, match="cannot read"):
        make_plan(old, HOST, [])


def plan_text(old: ConfigPaths) -> str:
    return "\n".join(make_plan(old, HOST, []).lines)


class TestWhyAFileIsNotCopied:
    """The plan says what is wrong in the right words: a link to nothing does not "leave files/"."""

    def test_a_file_route(self, old, tmp_path):
        files = old.files_dir
        (files / "dangling.pdf").symlink_to(files / "nothing.pdf")
        (files / "loop.pdf").symlink_to(files / "loop.pdf")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "e.pdf").write_bytes(PDF)
        (files / "out").symlink_to(elsewhere)
        (files / "to-folder.pdf").symlink_to(files / "docs")
        old.config_file.write_text(
            "routes:\n"
            "  - {path: /a, file: dangling.pdf}\n"
            "  - {path: /b, file: loop.pdf}\n"
            "  - {path: /c, file: out/e.pdf}\n"
            "  - {path: /d, file: to-folder.pdf}\n"
            "  - {path: /e, file: escape.txt}\n"
            "  - {path: /f, file: gone.pdf}\n"
        )
        text = plan_text(old)
        assert "files/dangling.pdf is a link to nothing: not copied" in text
        assert "files/loop.pdf is a link to nothing: not copied" in text
        assert "files/out/e.pdf lies behind a link that leaves files/: not copied" in text
        assert "files/to-folder.pdf is not a regular file: not copied" in text
        assert "files/escape.txt is a link that leaves files/: not copied" in text
        assert "files/gone.pdf is missing: the document waits for it" in text

    def test_a_folder_route(self, old, tmp_path):
        files = old.files_dir
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (files / "out").symlink_to(elsewhere)
        (files / "nowhere-link").symlink_to(files / "nothing")
        old.config_file.write_text(
            "routes:\n"
            "  - {path: /a/, dir: out}\n"
            "  - {path: /b/, dir: nowhere-link}\n"
            "  - {path: /c/, dir: catalogue.pdf}\n"
            "  - {path: /d/, dir: nowhere}\n"
        )
        text = plan_text(old)
        assert "files/out/ is a link that leaves files/: not copied" in text
        assert "files/nowhere-link/ is a link to nothing: not copied" in text
        assert "files/catalogue.pdf/ is not a folder: not copied" in text
        assert "files/nowhere/ is missing: the document waits for it" in text


class TestBackupsAreNeverWrittenOver:
    def test_a_config_backup_that_is_there(self, old):
        old.config_backup.write_text("an older backup\n")
        with pytest.raises(MigrateError) as info:
            make_plan(old, HOST, [])
        assert "config.v1.yaml is already there" in info.value.problems[0]
        assert old.config_backup.read_text() == "an older backup\n"

    def test_a_counters_backup_that_is_there(self, old):
        """After a run that stopped half-way it is the only copy of the 1.x counts."""
        old.counters_backup.write_text('{"/": 10}')
        with pytest.raises(MigrateError) as info:
            make_plan(old, HOST, [])
        problem = info.value.problems[0]
        assert "state/counters.v1.json is already there" in problem
        assert "rename it back to state/counters.json" in problem

    def test_both_at_once_are_both_named(self, old):
        old.config_backup.write_text("x")
        old.counters_backup.write_text("{}")
        (old.routes_dir / "something-abcd").mkdir(parents=True)
        with pytest.raises(MigrateError) as info:
            make_plan(old, HOST, [])
        assert len(info.value.problems) == 3

    def test_a_counters_backup_without_counters_to_carry_is_left_alone(self, old):
        old.counters_file.rename(old.counters_backup)
        before = old.counters_backup.read_text()
        carry_out(make_plan(old, HOST, []), old)
        assert old.counters_backup.read_text() == before and not old.counters_file.exists()

    def test_a_backup_that_appears_after_the_plan(self, old):
        plan = make_plan(old, HOST, [])
        old.config_backup.write_text("mine\n")
        with pytest.raises(HalfDoneError, match=r"replacing config\.yaml: File exists"):
            carry_out(plan, old)
        assert old.config_backup.read_text() == "mine\n"
        assert old.config_file.read_text() == V1_CONFIG  # still the 1.x file

    def test_the_cli_refuses_and_changes_nothing(self, old, monkeypatch, capsys):
        monkeypatch.setenv("CONFIG_DIR", str(old.config_dir))
        old.config_backup.write_text("an older backup\n")
        before = snapshot(old.config_dir)
        assert main(["migrate", "--host", HOST, "--no-dry-run"]) == EXIT_CONFIG_ERROR
        assert "never writes over a backup" in capsys.readouterr().err
        assert snapshot(old.config_dir) == before


def test_the_backups_are_copies_and_nothing_is_left_behind(old):
    carry_out(make_plan(old, HOST, []), old)
    assert old.config_backup.read_text() == V1_CONFIG
    assert json.loads(old.counters_backup.read_text())["/gone-route"] == 2
    leftovers = [p.name for p in old.config_dir.rglob("*.tmp")]
    assert leftovers == []


def test_files_are_copied_in_pieces_not_through_memory(old, monkeypatch):
    plan = make_plan(old, HOST, [])
    ids = ids_of(plan)

    def read_whole(self):
        raise AssertionError(f"{self} was read whole into memory")

    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_bytes", read_whole)
        carry_out(plan, old)
    assert (old.routes_dir / ids["/download"] / "catalogue.pdf").read_bytes() == PDF
    assert (old.routes_dir / ids["/docs/"] / "files" / "sub" / "deep.pdf").read_bytes() == PDF


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
class TestAFailureHalfWay:
    def test_it_is_said_in_plain_words(self, old, monkeypatch, capsys):
        monkeypatch.setenv("CONFIG_DIR", str(old.config_dir))
        old.state_dir.chmod(0o555)  # the counters cannot be written
        try:
            assert main(["migrate", "--host", HOST, "--no-dry-run"]) == EXIT_FAILED
        finally:
            old.state_dir.chmod(0o755)
        err = capsys.readouterr().err
        assert "Traceback" not in err
        assert "Cannot finish:" in err
        assert "carrying the counters over in state/: Permission denied" in err
        assert "config.yaml was not replaced: 1.x still works with this folder." in err
        assert "Before a new try: remove routes/" in err
        # 1.x still works: its files are as they were
        assert old.config_file.read_text() == V1_CONFIG and not old.config_backup.exists()
        assert json.loads(old.counters_file.read_text())["/"] == 10

    def test_the_next_try_says_what_to_remove(self, old, monkeypatch, capsys):
        monkeypatch.setenv("CONFIG_DIR", str(old.config_dir))
        old.state_dir.chmod(0o555)
        try:
            main(["migrate", "--host", HOST, "--no-dry-run"])
        finally:
            old.state_dir.chmod(0o755)
        capsys.readouterr()
        assert main(["migrate", "--host", HOST, "--no-dry-run"]) == EXIT_CONFIG_ERROR
        assert "remove routes/" in capsys.readouterr().err

    def test_a_folder_that_cannot_be_written_at_all(self, old):
        plan = make_plan(old, HOST, [])
        old.config_dir.chmod(0o555)
        try:
            with pytest.raises(HalfDoneError, match=r"writing routes/.*: Permission denied"):
                carry_out(plan, old)
        finally:
            old.config_dir.chmod(0o755)
        assert old.config_file.read_text() == V1_CONFIG


class TestTheOldTitleAndTheListPage:
    """1.x had no rule for its title; a list page has some."""

    @pytest.mark.parametrize(
        ("title", "problem"),
        [
            ("x" * 81, "title: must have 1 to 80 characters"),
            ("two\\nlines", "title: must be one line without control characters"),
            ("", "title: must have 1 to 80 characters"),
        ],
    )
    def test_a_title_the_list_page_refuses_is_named_in_the_plan(self, old, title, problem):
        old.config_file.write_text(f'site:\n  index: true\n  title: "{title}"\n')
        text = plan_text(old)
        assert f"problem: site/pages.yaml will be broken: {problem}; fix it after migrating" in (
            text
        )

    def test_the_file_is_written_as_it_is_and_reported_broken(self, old):
        old.config_file.write_text(f'site:\n  index: true\n  title: "{"x" * 81}"\n')
        carry_out(make_plan(old, HOST, []), old)
        pages = SitePages(old.pages_file, old.site_dir, site_picture)
        pages.load(load_config(old))
        assert pages.get(HOST) is None
        assert pages.problems() == [f"site/pages.yaml: {HOST}: title: must have 1 to 80 characters"]

    def test_a_good_title_has_no_problem_line(self, old):
        assert "site/pages.yaml will be broken" not in plan_text(old)


@pytest.mark.parametrize("text", ["since: 2026-02-30\n", 'site: {title: "x\\uD800"}\n'])
def test_a_1x_file_yaml_cannot_load_is_refused_in_one_line(old, text):
    old.config_file.write_text(text)
    with pytest.raises(MigrateError, match="not valid YAML"):
        make_plan(old, HOST, [])


def test_a_1x_path_with_a_control_character_is_named_in_the_plan(old):
    """1.x only refused NUL in a path; 2.0 refuses every control character."""
    old.config_file.write_text('routes:\n  - path: "/a\\tb"\n    file: catalogue.pdf\n')
    assert (
        "route.yaml will be broken: path: must not contain ?, # or control characters; "
        "fix it after migrating"
    ) in plan_text(old)
