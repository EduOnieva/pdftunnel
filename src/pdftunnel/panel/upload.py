"""An upload, read as it arrives. It never sits in memory or in `/tmp`.

The body of the form is fed, piece by piece, to python-multipart's streaming parser. The text
fields come first and are small; the file's bytes go straight to a part file under
`routes/.incoming/`, counted as they arrive. Whatever is wrong is refused at the first byte
that shows it: a forged request before the file, a file that is not a PDF at its fifth byte, a
file that is too big at the byte that passes the limit. The size limit is this module's own
count: the parser's `max_size` cuts the data and goes on without an error.
"""

from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from python_multipart import MultipartParser
from python_multipart.exceptions import FormParserError
from python_multipart.multipart import parse_options_header

PDF_START = b"%PDF-"
MAX_FIELD_BYTES = 8 * 1024
MAX_FIELDS = 20
FILE_FIELD = "file"
CSRF_FIELD = "csrf"


class UploadRefusedError(Exception):
    """The upload stops here. `key` names the text that says why."""

    def __init__(self, status: int, key: str, errors: dict[str, str] | None = None) -> None:
        super().__init__(key)
        self.status = status
        self.key = key
        self.errors = errors or {}


def boundary_of(content_type: str | None) -> bytes | None:
    """The boundary of a `multipart/form-data` body, or None when it is something else."""
    kind, options = parse_options_header(content_type)
    boundary = options.get(b"boundary")
    return boundary if kind == b"multipart/form-data" and boundary else None


class UploadReader:
    """Feed it the body with `feed`, then call `finish`. `fields` are the text fields; the
    file is at `part` when `finish` returns."""

    def __init__(
        self,
        boundary: bytes,
        part: Path,
        max_bytes: int,
        csrf_ok: Callable[[str], bool],
        on_fields: Callable[[dict[str, str], str], None],
    ) -> None:
        self.fields: dict[str, str] = {}
        self.upload_name = ""
        self.size = 0
        self._part = part
        self._max_bytes = max_bytes
        self._csrf_ok = csrf_ok
        # Called once the text fields are in and the file is about to start: what it raises
        # is answered at once, and the file is not read
        self._on_fields = on_fields
        self._csrf_passed = False
        self._file_seen = False
        self._ended = False
        self._out: BinaryIO | None = None
        self._head = b""
        self._name: str | None = None
        self._value = bytearray()
        self._header_name = bytearray()
        self._header_value = bytearray()
        self._headers: dict[bytes, bytes] = {}
        try:
            self._parser = MultipartParser(
                boundary,
                {
                    "on_part_begin": self._part_begin,
                    "on_header_field": self._on_header_name,
                    "on_header_value": self._on_header_value,
                    "on_header_end": self._header_end,
                    "on_headers_finished": self._headers_finished,
                    "on_part_data": self._part_data,
                    "on_part_end": self._part_end,
                    "on_end": self._end,
                },
            )
        except FormParserError as exc:
            raise UploadRefusedError(400, "panel.error.form") from exc

    def feed(self, chunk: bytes) -> None:
        try:
            self._parser.write(chunk)
        except FormParserError as exc:
            self.close()
            raise UploadRefusedError(400, "panel.error.form") from exc
        except UploadRefusedError:
            self.close()  # a refusal leaves no open file behind
            raise

    def finish(self) -> None:
        """The body is over. An upload that was cut never counts as a whole one."""
        self.close()
        if not self._ended or not self._file_seen:
            raise UploadRefusedError(400, "panel.error.file")

    def close(self) -> None:
        if self._out is not None:
            self._out.close()
            self._out = None

    def _part_begin(self) -> None:
        self._headers = {}
        self._name = None
        self._value = bytearray()

    def _on_header_name(self, data: bytes, start: int, end: int) -> None:
        self._header_name += data[start:end]

    def _on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._header_value += data[start:end]

    def _header_end(self) -> None:
        self._headers[bytes(self._header_name).lower()] = bytes(self._header_value)
        self._header_name = bytearray()
        self._header_value = bytearray()

    def _headers_finished(self) -> None:
        kind, options = parse_options_header(self._headers.get(b"content-disposition"))
        if kind != b"form-data" or b"name" not in options:
            raise UploadRefusedError(400, "panel.error.form")
        name = options[b"name"].decode("utf-8", "replace")
        if b"filename" not in options:
            # The text fields come before the file, so the server has them, checked, before
            # the file's first byte
            if self._file_seen or len(self.fields) >= MAX_FIELDS:
                raise UploadRefusedError(400, "panel.error.form")
            self._name = name
            return
        if name != FILE_FIELD or self._file_seen:
            raise UploadRefusedError(400, "panel.error.form")
        if not self._csrf_passed:
            raise UploadRefusedError(403, "panel.error.forged")
        self._file_seen = True
        self.upload_name = options[b"filename"].decode("utf-8", "replace")
        if not self.upload_name:
            raise UploadRefusedError(400, "panel.error.file")  # no file was chosen
        self._on_fields(dict(self.fields), self.upload_name)
        self._out = self._part.open("wb")

    def _part_data(self, data: bytes, start: int, end: int) -> None:
        if self._out is None:
            self._value += data[start:end]
            if len(self._value) > MAX_FIELD_BYTES:
                raise UploadRefusedError(400, "panel.error.form")
            return
        chunk = data[start:end]
        if len(self._head) < len(PDF_START):
            # Checked as soon as the bytes are there, not when the last one is in
            self._head += chunk[: len(PDF_START) - len(self._head)]
            if not PDF_START.startswith(self._head):
                raise UploadRefusedError(400, "panel.error.not_pdf")
        self.size += len(chunk)
        if self.size > self._max_bytes:
            raise UploadRefusedError(413, "panel.error.too_big")
        self._out.write(chunk)

    def _part_end(self) -> None:
        if self._out is not None:
            self.close()
            if self._head != PDF_START:
                raise UploadRefusedError(400, "panel.error.not_pdf")
            return
        if self._name is None:
            return
        try:
            value = self._value.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UploadRefusedError(400, "panel.error.form") from exc
        if self._name == CSRF_FIELD and not self._csrf_passed:
            # Checked when it arrives: a wrong token stops the read
            if not self._csrf_ok(value):
                raise UploadRefusedError(403, "panel.error.forged")
            self._csrf_passed = True
        self.fields.setdefault(self._name, value)  # of a field given twice, the first value

    def _end(self) -> None:
        self._ended = True
