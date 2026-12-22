import json
import os
import stat
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from pdftunnel.config.schema import Config, Document
from pdftunnel.panel.files import (
    ENTRY_PATTERN,
    ChangeError,
    Writer,
    clean_file_name,
    document_data,
)
from pdftunnel.serve.routes import FileMatch, RouteTable
from pdftunnel.store import ID_PATTERN, DocumentStore, read_document, utc_now
from tests.conftest import HOST, OTHER, PDF

CONFIG = Config(hosts=[HOST, OTHER])


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 3, 10, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def writer(paths, clock) -> Writer:
    paths.incoming_dir.mkdir()
    return Writer(paths, clock)


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def table(paths) -> RouteTable:
    store = DocumentStore(paths.routes_dir)
    store.scan()
    return RouteTable(paths.routes_dir, CONFIG.hosts, store.resolve(CONFIG, utc_now()).entries)


def new_document(**fields) -> Document:
    base = {"host": HOST, "path": "/new", "file": "new.pdf", "title": "New", "enabled": True}
    return Document(**{**base, **fields})


def upload(writer, content: bytes = PDF):
    part = writer.new_part()
    part.write_bytes(content)
    part.chmod(0o600)  # as a library's temporary file would be
    return part


class TestCleanFileName:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Price list.pdf", "Price list.pdf"),
            ("Catálogo año 2027.PDF", "Catálogo año 2027.pdf"),
            ("report", "report.pdf"),
            ("report.docx", "report.docx.pdf"),
            ("../../x.pdf", "x.pdf"),
            ("..\\..\\x.pdf", "x.pdf"),
            ("C:\\Users\\me\\Desktop\\x.pdf", "x.pdf"),
            ("a\x00b.pdf", "a-b.pdf"),
            ("a/b", "b.pdf"),
            (".hidden.pdf", "hidden.pdf"),
            ("...", "document.pdf"),
            ("....pdf", "document.pdf"),
            ("", "document.pdf"),
            ("   ", "document.pdf"),
            ("///", "document.pdf"),
            ("<script>.pdf", "-script-.pdf"),
            ("a\nb\t.pdf", "a-b-.pdf"),
            ("route.yaml", "route.yaml.pdf"),
            ("cafe\u0301.pdf", "caf\u00e9.pdf"),  # NFC
            ("a_b-c.d.pdf", "a_b-c.d.pdf"),
        ],
    )
    def test_cleaned(self, raw, expected):
        assert clean_file_name(raw) == expected

    def test_at_most_100_characters_and_always_a_pdf(self):
        name = clean_file_name("x" * 300 + ".pdf")
        assert len(name) == 100 and name.endswith(".pdf")
        assert len(clean_file_name("ñ" * 300)) == 100

    @pytest.mark.parametrize("raw", ["../../x.pdf", "a\x00b", "x" * 300, "...", ".a", "a/../b"])
    def test_whatever_comes_in_it_is_a_name_the_model_takes(self, raw):
        name = clean_file_name(raw)
        assert "/" not in name and "\x00" not in name and not name.startswith(".")
        assert Document(host=HOST, path="/a", file=name).file == name


class TestIds:
    def test_a_readable_part_and_four_random_characters(self, writer):
        doc_id = writer.new_id("Lista de precios 2027")
        assert ID_PATTERN.fullmatch(doc_id) and doc_id.startswith("lista-de-precios-2027-")
        assert writer.new_id("¿¡!?").startswith("doc-")
        assert len({writer.new_id("Same") for _ in range(20)}) == 20

    def test_free_in_three_places(self, writer, paths):
        """A document, the trash, the counters: a new document must not start with the opens
        of an old one."""
        assert writer.id_taken("catalogue-k3f9")
        assert not writer.id_taken("fresh-0000")
        (paths.trash_dir / "20261203T101200Z-gone-g0n3").mkdir(parents=True)
        assert writer.id_taken("gone-g0n3")
        paths.state_dir.mkdir()
        paths.counters_file.write_text(json.dumps({"counted-c0un": 3}))
        assert writer.id_taken("counted-c0un")

    def test_a_taken_id_is_not_given(self, writer, monkeypatch):
        picks = iter("k3f9" + "zzzz")
        monkeypatch.setattr("pdftunnel.panel.files.secrets.choice", lambda alphabet: next(picks))
        assert writer.new_id("catalogue") == "catalogue-zzzz"


class TestRouteYaml:
    def test_the_keys_in_their_order_and_times_in_quotes(self):
        moment = datetime(2026, 12, 3, 10, 12, tzinfo=UTC)
        document = new_document(
            filename="Price list 2027.pdf",
            description="Until June.",
            created=moment,
            updated=moment,
        )
        data = document_data(document)
        assert list(data) == [
            "host",
            "path",
            "file",
            "filename",
            "disposition",
            "title",
            "description",
            "listed",
            "enabled",
            "access",
            "created",
            "updated",
        ]
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
        assert "created: '2026-12-03T10:12:00Z'" in text
        assert "pinned" not in text  # no key: not pinned
        assert Document.model_validate(yaml.safe_load(text)) == document
        pinned = document.model_copy(update={"pinned": moment})
        text = yaml.safe_dump(document_data(pinned), sort_keys=False, allow_unicode=True)
        assert text.endswith("pinned: '2026-12-03T10:12:00Z'\n")  # the last key, like `created`
        assert Document.model_validate(yaml.safe_load(text)) == pinned

    def test_a_start_time_is_written_after_the_switch(self):
        moment = datetime(2027, 1, 7, 8, 0, 0, tzinfo=UTC)
        document = new_document(starts_on=moment)
        data = document_data(document)
        assert list(data)[list(data).index("enabled") + 1] == "starts_on"
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
        assert "starts_on: '2027-01-07T08:00:00Z'" in text
        assert Document.model_validate(yaml.safe_load(text)) == document

    def test_every_field_of_the_model_is_written(self):
        """A key that the writer does not know would be dropped at the next save, without a
        word: for `starts_on` that would open a document before its time."""
        moment = datetime(2027, 1, 7, 8, 0, 0, tzinfo=UTC)
        times = {"starts_on": moment, "created": moment, "updated": moment, "pinned": moment}
        file = new_document(filename="n.pdf", description="d", video="https://v.example/x", **times)
        folder = Document(host=HOST, path="/docs/", dir="files", listing=True)
        written = set(document_data(file)) | set(document_data(folder))
        assert written == set(Document.model_fields)

    def test_a_folder_document_keeps_its_folder_and_listing(self):
        document = Document(host=HOST, path="/docs/", dir="files", listing=True)
        data = document_data(document)
        assert data["dir"] == "files" and data["listing"] is True and "file" not in data
        assert Document.model_validate(data) == document

    def test_accents_are_written_as_they_are(self, writer, paths):
        writer.save("catalogue-k3f9", new_document(title="Catálogo año 2027"))
        text = (paths.routes_dir / "catalogue-k3f9" / "route.yaml").read_text()
        assert "title: Catálogo año 2027" in text


class TestCreate:
    def test_a_new_document_is_served_from_the_same_folder(self, writer, paths):
        writer.create("new-n3w1", upload(writer), new_document())
        folder = paths.routes_dir / "new-n3w1"
        assert sorted(p.name for p in folder.iterdir()) == ["new.pdf", "route.yaml"]
        match = table(paths).match(HOST, "/new")
        assert isinstance(match, FileMatch) and match.path.read_bytes() == PDF
        assert list(paths.incoming_dir.iterdir()) == []  # nothing is left behind

    def test_the_modes_are_set_not_left_to_a_library(self, writer, paths):
        writer.create("new-n3w1", upload(writer), new_document())
        folder = paths.routes_dir / "new-n3w1"
        assert mode(folder) == 0o755
        assert mode(folder / "new.pdf") == 0o644 and mode(folder / "route.yaml") == 0o644

    def test_it_appears_whole_or_not_at_all(self, writer, paths, monkeypatch):
        """Built in .incoming/<id>/ and moved in one rename: never a folder with half of it."""
        seen: list[list[str]] = []
        real = type(paths.routes_dir).rename

        def watching(self, target):
            seen.append(sorted(p.name for p in self.iterdir()))
            assert not (paths.routes_dir / "new-n3w1").exists()
            return real(self, target)

        monkeypatch.setattr(type(paths.routes_dir), "rename", watching)
        writer.create("new-n3w1", upload(writer), new_document())
        assert seen == [["new.pdf", "route.yaml"]]

    def test_a_failure_leaves_nothing(self, writer, paths):
        (paths.routes_dir / "taken-t4k3").mkdir()
        (paths.routes_dir / "taken-t4k3" / "x").write_text("x")
        with pytest.raises(OSError, match=r"not empty|exists"):
            writer.create("taken-t4k3", upload(writer), new_document())
        assert list(paths.incoming_dir.iterdir()) == []
        assert sorted(p.name for p in (paths.routes_dir / "taken-t4k3").iterdir()) == ["x"]

    def test_no_temporary_file_is_left_and_a_stray_one_is_nobodys(self, writer, paths):
        """A temporary name starts with a dot and ends in .tmp: nothing serves or reads it."""
        writer.create("new-n3w1", upload(writer), new_document())
        folder = paths.routes_dir / "new-n3w1"
        assert not any(p.name.endswith(".tmp") for p in folder.iterdir())
        (folder / ".route.yaml.tmp").write_text("host: x")
        assert read_document(folder) == new_document()
        assert table(paths).match(HOST, "/.route.yaml.tmp") is None


class TestReplace:
    def test_the_old_file_goes_to_the_trash_and_the_new_one_is_served(self, writer, paths):
        folder = paths.routes_dir / "download-a1b2"
        writer.replace_file(
            "download-a1b2", "catalogue.pdf", upload(writer, b"%PDF-new"), True, "c.pdf"
        )
        assert (folder / "catalogue.pdf").read_bytes() == b"%PDF-new"
        assert mode(folder / "catalogue.pdf") == 0o644
        (entry,) = writer.entries()
        assert entry.kind == "file" and entry.doc_id == "download-a1b2"
        assert (
            entry.file == "catalogue.pdf" and entry.filename == "c.pdf" and entry.label == "c.pdf"
        )
        assert (paths.trash_dir / entry.name / "catalogue.pdf").read_bytes() == PDF
        assert mode(paths.trash_dir) == 0o755 and mode(paths.trash_dir / entry.name) == 0o755

    def test_with_trash_days_zero_nothing_is_kept(self, writer, paths):
        writer.replace_file(
            "download-a1b2", "catalogue.pdf", upload(writer, b"%PDF-new"), False, None
        )
        assert writer.entries() == []

    def test_a_document_whose_file_was_missing(self, writer, paths):
        writer.replace_file("missing-m1ss", "gone.pdf", upload(writer), True, None)
        assert (paths.routes_dir / "missing-m1ss" / "gone.pdf").read_bytes() == PDF
        assert writer.entries() == []  # there was nothing to keep

    def test_the_address_never_answers_not_found_in_between(self, writer, paths, clock):
        """Hundreds of replacements while another thread keeps asking for the address."""
        routes = table(paths)
        stop = threading.Event()
        answers: list[bytes | None] = []

        def ask() -> None:
            while not stop.is_set():
                match = routes.match(HOST, "/download")
                try:
                    answers.append(
                        match.path.read_bytes() if isinstance(match, FileMatch) else None
                    )
                except FileNotFoundError:
                    answers.append(None)

        asker = threading.Thread(target=ask)
        asker.start()
        try:
            for number in range(150):
                clock.now += timedelta(seconds=1)
                content = b"%PDF-" + str(number).encode()
                asked = len(answers)
                writer.replace_file(
                    "download-a1b2", "catalogue.pdf", upload(writer, content), True, None
                )
                # Wait for the asker's next answer. Without this the count below was left to
                # how the two threads took turns, and now and then the asker got too few
                waited = time.monotonic() + 10
                while len(answers) == asked and time.monotonic() < waited:
                    time.sleep(0)
        finally:
            stop.set()
            asker.join()
        assert len(answers) >= 150 and None not in answers
        assert all(answer is not None and answer.startswith(b"%PDF-") for answer in answers)
        assert len(writer.entries()) == 150

    def test_without_hard_links_the_old_file_is_moved(self, writer, paths, monkeypatch):
        def no_links(source, target):
            raise OSError(95, "Operation not supported")

        monkeypatch.setattr(os, "link", no_links)
        writer.replace_file(
            "download-a1b2", "catalogue.pdf", upload(writer, b"%PDF-new"), True, None
        )
        (entry,) = writer.entries()
        assert (paths.trash_dir / entry.name / "catalogue.pdf").read_bytes() == PDF
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").read_bytes() == b"%PDF-new"


class TestTrash:
    def test_a_deleted_document_moves_whole(self, writer, paths):
        before = sorted(p.name for p in (paths.routes_dir / "docs-d0c5").rglob("*"))
        writer.delete("docs-d0c5", keep=True)
        assert not (paths.routes_dir / "docs-d0c5").exists()
        (entry,) = writer.entries()
        assert entry.name == "20261203T101200Z-docs-d0c5" and ENTRY_PATTERN.fullmatch(entry.name)
        assert entry.kind == "document" and entry.label == "Documents"
        moved = paths.trash_dir / entry.name / "document"
        assert sorted(p.name for p in moved.rglob("*")) == before
        note = yaml.safe_load((paths.trash_dir / entry.name / "trash.yaml").read_text())
        assert note == {"kind": "document", "id": "docs-d0c5", "time": "2026-12-03T10:12:00Z"}
        assert table(paths).match(HOST, "/docs/a.pdf") is None

    def test_the_public_process_never_serves_the_trash(self, writer, paths):
        writer.delete("download-a1b2", keep=True)
        store = DocumentStore(paths.routes_dir)
        store.scan()
        assert store.resolve(CONFIG, utc_now()).get("download-a1b2") is None
        assert table(paths).match(HOST, "/download") is None

    def test_a_taken_name_moves_one_second_on(self, writer, paths):
        """The same document twice within a second; trash.yaml keeps the true time."""
        for _ in range(3):
            writer.replace_file("download-a1b2", "catalogue.pdf", upload(writer), True, None)
        names = sorted(entry.name for entry in writer.entries())
        assert names == [
            "20261203T101200Z-download-a1b2",
            "20261203T101201Z-download-a1b2",
            "20261203T101202Z-download-a1b2",
        ]
        for name in names:
            note = yaml.safe_load((paths.trash_dir / name / "trash.yaml").read_text())
            assert note["time"] == "2026-12-03T10:12:00Z"

    def test_delete_at_once_with_trash_days_zero(self, writer, paths):
        writer.delete("download-a1b2", keep=False)
        assert not (paths.routes_dir / "download-a1b2").exists() and writer.entries() == []

    def test_a_broken_document_can_go_too(self, writer, paths):
        (paths.routes_dir / "broken-b4d1").mkdir()
        writer.delete("broken-b4d1", keep=True)
        (entry,) = writer.entries()
        assert entry.kind == "document" and entry.label == "broken-b4d1"

    def test_restore_a_document(self, writer, paths):
        writer.delete("download-a1b2", keep=True)
        (entry,) = writer.entries()
        writer.restore_document(entry, switch_off=False)
        assert isinstance(table(paths).match(HOST, "/download"), FileMatch)
        assert writer.entries() == [] and list(paths.trash_dir.iterdir()) == []

    def test_restore_switched_off(self, writer, paths):
        writer.delete("download-a1b2", keep=True)
        (entry,) = writer.entries()
        writer.restore_document(entry, switch_off=True)
        document = read_document(paths.routes_dir / "download-a1b2")
        assert isinstance(document, Document) and not document.enabled
        assert document.disposition.value == "attachment"  # the rest is as it was

    def test_restore_onto_a_folder_that_is_there_is_refused(self, writer, paths):
        writer.delete("download-a1b2", keep=True)
        (entry,) = writer.entries()
        (paths.routes_dir / "download-a1b2").mkdir()
        with pytest.raises(ChangeError):
            writer.restore_document(entry, switch_off=False)
        assert writer.entries() == [entry]  # still in the trash

    def test_restore_a_file(self, writer, paths, clock):
        writer.replace_file(
            "download-a1b2", "catalogue.pdf", upload(writer, b"%PDF-v2"), True, "v1.pdf"
        )
        (old,) = writer.entries()
        clock.now += timedelta(minutes=5)
        writer.restore_file(old, keep=True, reader_name="v2.pdf")
        assert (paths.routes_dir / "download-a1b2" / "catalogue.pdf").read_bytes() == PDF
        (now_in_trash,) = writer.entries()  # the file that left took the old one's place
        assert now_in_trash.filename == "v2.pdf" and now_in_trash.name != old.name
        assert (paths.trash_dir / now_in_trash.name / "catalogue.pdf").read_bytes() == b"%PDF-v2"

    def test_purge_by_age(self, writer, paths, clock):
        writer.delete("download-a1b2", keep=True)
        clock.now += timedelta(days=29)
        writer.delete("secret-x9y8", keep=True)
        clock.now += timedelta(days=1, seconds=-1)
        assert writer.purge_old(30) == []
        clock.now += timedelta(seconds=1)
        assert writer.purge_old(30) == ["20261203T101200Z-download-a1b2"]
        assert [entry.doc_id for entry in writer.entries()] == ["secret-x9y8"]
        assert writer.purge_old(0) == ["20270101T101200Z-secret-x9y8"]

    def test_what_is_not_an_entry_is_left_alone(self, writer, paths, tmp_path):
        paths.trash_dir.mkdir()
        (paths.trash_dir / "notes.txt").write_text("mine")
        (paths.trash_dir / "20261203T101200Z-Bad_Name").mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep")
        (paths.trash_dir / "20261203T101200Z-link-l1nk").symlink_to(outside)
        assert writer.entries() == []
        assert writer.entry("20261203T101200Z-link-l1nk") is None
        writer.purge("20261203T101200Z-link-l1nk")
        writer.purge("notes.txt")
        writer.purge("../download-a1b2")
        assert writer.purge_old(0) == []
        assert (outside / "keep.txt").exists() and (paths.trash_dir / "notes.txt").exists()
        assert (paths.routes_dir / "download-a1b2").exists()

    def test_an_entry_without_its_note_can_only_be_removed(self, writer, paths):
        entry = paths.trash_dir / "20261203T101200Z-odd-0dd1"
        entry.mkdir(parents=True)
        (entry / "trash.yaml").write_text("kind: [")
        found = writer.entry(entry.name)
        assert found is not None and found.kind == "unknown"
        writer.purge(entry.name)
        assert not entry.exists()

    def test_no_trash_folder_yet(self, writer):
        assert writer.entries() == [] and writer.purge_old(0) == []


class TestIncoming:
    def test_leftovers_older_than_an_hour_go(self, writer, paths, clock):
        old_part = paths.incoming_dir / "aaaa.part"
        old_part.write_bytes(b"cut")
        old_folder = paths.incoming_dir / "half-h4lf"
        old_folder.mkdir()
        (old_folder / "x.pdf").write_bytes(PDF)
        fresh = paths.incoming_dir / "bbbb.part"
        fresh.write_bytes(b"arriving")
        long_ago = clock.now.timestamp() - 3601
        for path in (old_part, old_folder):
            os.utime(path, (long_ago, long_ago))
        os.utime(fresh, (clock.now.timestamp() - 3599, clock.now.timestamp() - 3599))
        assert writer.clean_incoming() == 2
        assert sorted(p.name for p in paths.incoming_dir.iterdir()) == ["bbbb.part"]

    def test_no_incoming_folder(self, paths, clock):
        assert Writer(paths, clock).clean_incoming() == 0


class TestWhatTheThirdReviewFound:
    @pytest.mark.parametrize(
        "name",
        [
            "20261399T101200Z-odd-0dd1",  # month 13, day 99
            "20260230T101200Z-odd-0dd1",  # a day that does not exist
            "20261203T256199Z-odd-0dd1",  # hour 25
            "00000101T000000Z-odd-0dd1",  # year 0
        ],
    )
    def test_fourteen_digits_that_are_no_date_are_not_an_entry(self, writer, paths, name):
        """One such folder made the trash page answer 500 and ended the daily clean-up."""
        (paths.trash_dir / name).mkdir(parents=True)
        writer.delete("download-a1b2", keep=True)
        assert writer.entry(name) is None
        assert [entry.doc_id for entry in writer.entries()] == ["download-a1b2"]
        assert writer.purge_old(0) == ["20261203T101200Z-download-a1b2"]
        assert (paths.trash_dir / name).is_dir()  # left alone: the panel did not make it

    def test_a_name_at_the_end_of_the_calendar_is_an_entry_like_any_other(self, writer, paths):
        (paths.trash_dir / "99991231T235959Z-edge-3dg3").mkdir(parents=True)
        (entry,) = writer.entries()
        assert entry.kind == "unknown" and entry.time.year == 9999
        assert writer.purge_old(30) == []

    @pytest.mark.parametrize(
        ("letter", "bytes_each"), [("x", 1), ("ñ", 2), ("漢", 3), ("\U00020000", 4)]
    )
    def test_a_stored_name_fits_a_file_system(self, writer, paths, letter, bytes_each):
        """100 characters at most, and 240 bytes at most: 96 Chinese letters are 288 bytes,
        and a file system takes 255."""
        assert letter.isalnum() and len(letter.encode()) == bytes_each
        name = clean_file_name(letter * 300 + ".pdf")
        assert len(name) <= 100 and len(name.encode()) <= 240 and name.endswith(".pdf")
        assert name.startswith(letter * 50)  # cut, not thrown away
        writer.create("long-l0ng", upload(writer), new_document(file=name))
        assert (paths.routes_dir / "long-l0ng" / name).read_bytes() == PDF

    def test_at_the_start_everything_in_incoming_goes(self, writer, paths):
        """Nothing can be arriving yet, and there is one writer: what a stop or a crash cut
        is a leftover whatever its age."""
        fresh = paths.incoming_dir / "just-now.part"
        fresh.write_bytes(b"cut by a stop a second ago")
        half = paths.incoming_dir / "half-h4lf"
        half.mkdir()
        (half / "x.pdf").write_bytes(PDF)
        assert writer.clean_incoming() == 0  # the daily run leaves what is under an hour old
        assert writer.clean_incoming(0) == 2
        assert list(paths.incoming_dir.iterdir()) == []
