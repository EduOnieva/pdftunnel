"""An upload is read as it arrives, and refused at the first byte that shows a problem."""

import pytest

from pdftunnel.panel.upload import UploadReader, UploadRefusedError, boundary_of
from tests.conftest import PDF

BOUNDARY = b"----boundary1234"


def text(name: str, value: str) -> bytes:
    return (
        b"--" + BOUNDARY + b"\r\n"
        b'Content-Disposition: form-data; name="'
        + name.encode()
        + b'"\r\n\r\n'
        + value.encode()
        + b"\r\n"
    )


def file_part(content: bytes, name: str = "file", filename: str = "a.pdf") -> bytes:
    return (
        b"--" + BOUNDARY + b"\r\n"
        b'Content-Disposition: form-data; name="'
        + name.encode()
        + b'"; filename="'
        + filename.encode()
        + b'"\r\nContent-Type: application/pdf\r\n\r\n'
        + content
        + b"\r\n"
    )


END = b"--" + BOUNDARY + b"--\r\n"


class Seen:
    def __init__(self) -> None:
        self.fields: dict[str, str] | None = None
        self.upload_name = ""
        self.refuse: UploadRefusedError | None = None

    def __call__(self, fields: dict[str, str], upload_name: str) -> None:
        self.fields, self.upload_name = fields, upload_name
        if self.refuse is not None:
            raise self.refuse


@pytest.fixture
def seen() -> Seen:
    return Seen()


@pytest.fixture
def reader(tmp_path, seen) -> UploadReader:
    return UploadReader(BOUNDARY, tmp_path / "x.part", 1000, lambda token: token == "good", seen)


def feed(reader: UploadReader, body: bytes, piece: int = 7) -> None:
    """In small pieces: nothing may depend on where a chunk ends."""
    for start in range(0, len(body), piece):
        reader.feed(body[start : start + piece])


def test_a_good_upload(reader, seen, tmp_path):
    feed(reader, text("csrf", "good") + text("title", "Año 2027") + file_part(PDF) + END)
    reader.finish()
    assert reader.fields == {"csrf": "good", "title": "Año 2027"}
    assert seen.fields == reader.fields and seen.upload_name == "a.pdf"
    assert (tmp_path / "x.part").read_bytes() == PDF and reader.size == len(PDF)


@pytest.mark.parametrize("piece", [1, 3, 64, 100000])
def test_whatever_the_size_of_the_pieces(tmp_path, seen, piece):
    reader = UploadReader(BOUNDARY, tmp_path / "x.part", 1000, lambda token: True, seen)
    feed(reader, text("csrf", "x") + file_part(PDF + b"\r\n--not the boundary\r\n") + END, piece)
    reader.finish()
    assert (tmp_path / "x.part").read_bytes() == PDF + b"\r\n--not the boundary\r\n"


def test_a_file_name_with_accents(reader, seen):
    feed(reader, text("csrf", "good") + file_part(PDF, filename="Catálogo año.pdf") + END)
    assert seen.upload_name == "Catálogo año.pdf"


class TestForgedRequests:
    def test_a_wrong_token_stops_the_read_when_it_arrives(self, reader, seen, tmp_path):
        with pytest.raises(UploadRefusedError) as info:
            feed(reader, text("csrf", "bad") + text("title", "T") + file_part(PDF) + END)
        assert info.value.status == 403 and seen.fields is None
        assert not (tmp_path / "x.part").exists()

    def test_a_file_before_the_token(self, reader, seen, tmp_path):
        with pytest.raises(UploadRefusedError) as info:
            feed(reader, text("title", "T") + file_part(PDF) + text("csrf", "good") + END)
        assert info.value.status == 403 and not (tmp_path / "x.part").exists()

    def test_no_token_at_all(self, reader, tmp_path):
        with pytest.raises(UploadRefusedError) as info:
            feed(reader, file_part(PDF) + END)
        assert info.value.status == 403 and not (tmp_path / "x.part").exists()

    def test_of_two_tokens_the_first_counts(self, reader):
        with pytest.raises(UploadRefusedError):
            feed(reader, text("csrf", "bad") + text("csrf", "good") + file_part(PDF) + END)


class TestTheFile:
    def test_not_a_pdf_is_refused_at_its_first_bytes(self, reader, tmp_path):
        """Checked as soon as the bytes are there, not when the last one is in."""
        body = text("csrf", "good") + file_part(b"%PK\x03\x04" + b"x" * 500)
        third = body.index(b"%PK") + 2
        feed(reader, body[:third])  # up to "%P": so far it could be a PDF
        with pytest.raises(UploadRefusedError) as info:
            reader.feed(body[third : third + 1])  # the third byte: not "%PD"
        assert info.value.status == 400 and info.value.key == "panel.error.not_pdf"

    @pytest.mark.parametrize("content", [b"", b"%PDF", b"%PD", b"hello", b"<html>", b" %PDF-1.4"])
    def test_what_is_not_a_pdf(self, reader, content):
        with pytest.raises(UploadRefusedError) as info:
            feed(reader, text("csrf", "good") + file_part(content) + END)
            reader.finish()
        assert info.value.key == "panel.error.not_pdf"

    def test_too_big_is_refused_at_the_byte_that_passes_the_limit(self, reader, tmp_path):
        body = text("csrf", "good") + file_part(b"%PDF-" + b"x" * 2000) + END
        fed = 0
        with pytest.raises(UploadRefusedError) as info:
            for start in range(0, len(body), 50):
                reader.feed(body[start : start + 50])
                fed = start
        assert info.value.status == 413 and info.value.key == "panel.error.too_big"
        assert fed < 1300  # stopped there, not at the end
        assert (tmp_path / "x.part").stat().st_size <= 1000  # never more than the limit on disk

    def test_exactly_the_limit_is_fine(self, reader):
        feed(reader, text("csrf", "good") + file_part(b"%PDF-" + b"x" * 995) + END)
        reader.finish()
        assert reader.size == 1000

    def test_an_upload_that_was_cut_is_never_a_whole_one(self, reader, tmp_path):
        body = text("csrf", "good") + file_part(PDF) + END
        feed(reader, body[: -len(END) - 10])  # the connection ends inside the file
        with pytest.raises(UploadRefusedError) as info:
            reader.finish()
        assert info.value.key == "panel.error.file"

    def test_cut_before_the_last_boundary(self, reader):
        feed(reader, text("csrf", "good") + file_part(PDF))
        with pytest.raises(UploadRefusedError):
            reader.finish()

    def test_no_file_part(self, reader):
        feed(reader, text("csrf", "good") + text("title", "T") + END)
        with pytest.raises(UploadRefusedError) as info:
            reader.finish()
        assert info.value.key == "panel.error.file"

    def test_no_file_was_chosen(self, reader):
        with pytest.raises(UploadRefusedError) as info:
            feed(reader, text("csrf", "good") + file_part(b"", filename="") + END)
        assert info.value.key == "panel.error.file"

    def test_two_files(self, reader):
        with pytest.raises(UploadRefusedError):
            feed(reader, text("csrf", "good") + file_part(PDF) + file_part(PDF) + END)

    def test_a_file_under_another_name(self, reader):
        with pytest.raises(UploadRefusedError):
            feed(reader, text("csrf", "good") + file_part(PDF, name="other") + END)


class TestTheTextFields:
    def test_a_refused_field_does_not_read_the_file(self, reader, seen, tmp_path):
        """A mistake in the address must not cost an upload of 100 MB."""
        seen.refuse = UploadRefusedError(400, "panel.error.check", {"address": "x"})
        body = text("csrf", "good") + text("address", "/api/x") + file_part(b"%PDF-" + b"x" * 900)
        headers_end = body.index(b"application/pdf\r\n\r\n") + len(b"application/pdf\r\n\r\n")
        with pytest.raises(UploadRefusedError) as info:
            feed(reader, body[:headers_end], 1)  # not one byte of the file was given yet
        assert info.value.errors == {"address": "x"}
        assert not (tmp_path / "x.part").exists()

    def test_a_text_field_after_the_file(self, reader):
        with pytest.raises(UploadRefusedError):
            feed(reader, text("csrf", "good") + file_part(PDF) + text("title", "late") + END)

    def test_a_field_over_8_kib(self, reader):
        with pytest.raises(UploadRefusedError):
            feed(reader, text("csrf", "good") + text("title", "x" * 9000) + file_part(PDF) + END)

    def test_more_than_20_fields(self, reader):
        many = b"".join(text(f"f{n}", "v") for n in range(21))
        with pytest.raises(UploadRefusedError):
            feed(reader, text("csrf", "good") + many + file_part(PDF) + END)

    def test_a_field_that_is_not_utf8(self, reader):
        body = text("csrf", "good") + text("title", "x").replace(b"x\r\n", b"\xff\xfe\r\n")
        with pytest.raises(UploadRefusedError):
            feed(reader, body + file_part(PDF) + END)

    def test_a_part_without_a_name(self, reader):
        body = b"--" + BOUNDARY + b"\r\nContent-Type: text/plain\r\n\r\nx\r\n"
        with pytest.raises(UploadRefusedError):
            feed(reader, body + END)

    def test_garbage(self, reader):
        with pytest.raises(UploadRefusedError):
            feed(reader, b"this is not multipart at all" * 20)


@pytest.mark.parametrize(
    ("content_type", "boundary"),
    [
        ("multipart/form-data; boundary=abc", b"abc"),
        ('multipart/form-data; boundary="a b"', b"a b"),
        ("Multipart/Form-Data; boundary=abc", b"abc"),
        ("multipart/form-data", None),
        ("application/x-www-form-urlencoded", None),
        ("multipart/mixed; boundary=abc", None),
        ("", None),
        (None, None),
    ],
)
def test_boundary_of(content_type, boundary):
    assert boundary_of(content_type) == boundary


def test_a_boundary_that_is_too_long(tmp_path, seen):
    with pytest.raises(UploadRefusedError):
        UploadReader(b"x" * 300, tmp_path / "x.part", 1000, lambda token: True, seen)
