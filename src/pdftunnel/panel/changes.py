"""The panel's pages that change something: upload, settings, file, switches, the trash.

Each change ends in one step under `deps.changes`: the look at the other documents (an address
that a switched-on document already has) and the renames. What the panel knows from its last
look at `routes/` is not trusted for a write: the folder is read again, inside the lock.
"""

import asyncio
import contextlib
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from starlette.requests import ClientDisconnect

from pdftunnel.config.schema import Document
from pdftunnel.panel.address import document_folder, trash_entry_name
from pdftunnel.panel.files import (
    ChangeError,
    TrashEntry,
    clean_file_name,
    stored_as_pdf,
)
from pdftunnel.panel.guard import FORM_KEY, SESSION_KEY, BodyStalledError
from pdftunnel.panel.pages import (
    PanelDeps,
    document_page,
    host_choices,
    not_found,
    on_list_page,
    pinned_on_page,
    render,
    trash_rows,
    upload_limit,
    words_of,
)
from pdftunnel.panel.settings import Settings, changed_fields, read_settings, start_mode
from pdftunnel.panel.timing import StartRefusedError, start_moment
from pdftunnel.panel.upload import UploadReader, UploadRefusedError, boundary_of
from pdftunnel.store import Documents, DocumentStore, Entry, read_document
from pdftunnel.web.middleware import client_ip

log = logging.getLogger(__name__)

MEBIBYTE = 1024 * 1024
# How many documents a list page may have pinned. A rule of the panel only: a hand-made file
# may pin more, and the page shows them all first
MAX_PINNED = 3
UPLOAD_PATH = re.compile(r"/new|/d/[^/]+/file")


def is_upload(path: str) -> bool:
    """The two addresses whose body is a file: the guard leaves it unread for them."""
    return UPLOAD_PATH.fullmatch(path) is not None


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _utc(moment: datetime) -> str:
    return f"{moment.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"


def _fresh(deps: PanelDeps) -> Documents:
    """`routes/` as it is on disk now."""
    store = DocumentStore(deps.paths.routes_dir)
    store.scan()
    return store.resolve(deps.source.config, deps.now())


def _holder(documents: Documents, host: str, path: str, but: str | None) -> Entry | None:
    """The switched-on document that has this address, other than `but`. One that waits for
    its `starts_on` holds its address too: nothing else may be switched on there meanwhile."""
    for entry in documents.entries:
        if not entry.holds:
            continue
        document = entry.document
        if (
            entry.id != but
            and document is not None
            and (document.host, document.path)
            == (
                host,
                path,
            )
        ):
            return entry
    return None


def _other_with(documents: Documents, host: str, path: str, but: str | None) -> Entry | None:
    """Any other document with this address, whatever its state: switched on or off, or broken
    with a route.yaml that can be read. An address that is typed belongs to one document."""
    for entry in documents.entries:
        document = entry.document
        if (
            entry.id != but
            and document is not None
            and (document.host, document.path)
            == (
                host,
                path,
            )
        ):
            return entry
    return None


def _label(entry: Entry) -> str:
    return entry.document.label if entry.document is not None else entry.id


def _to(address: str, done: str = "") -> Response:
    return Response(
        status_code=303, headers={"location": f"{address}?m={done}" if done else address}
    )


def _discard(part: Path) -> None:
    """An upload that will not become a document: its part file goes at once."""
    part.unlink(missing_ok=True)


def _keep(deps: PanelDeps) -> bool:
    """Whether what is deleted or replaced goes to the trash; `trash_days: 0` keeps nothing."""
    return deps.source.config.panel.trash_days > 0


class _Refused(Exception):  # noqa: N818 - an answer, not an error
    def __init__(self, response: Response) -> None:
        super().__init__()
        self.response = response


async def _receive(request: Request, deps: PanelDeps, part: Path, on_fields: Any) -> UploadReader:
    """Read an upload into `part`. Raises `UploadRefusedError` with nothing left on disk."""
    limit = deps.source.config.panel.upload_max_mb * MEBIBYTE
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit + MEBIBYTE:
        raise UploadRefusedError(413, "panel.error.too_big")  # at once: not a byte is read
    boundary = boundary_of(request.headers.get("content-type"))
    if boundary is None:
        raise UploadRefusedError(400, "panel.error.form")
    session = request.scope.get(SESSION_KEY)
    reader = UploadReader(
        boundary,
        part,
        limit,
        lambda token: deps.sessions.csrf_matches(session, token),
        on_fields,
    )
    arrived = 0
    try:
        async for chunk in request.stream():
            # Every byte counts, not only the file's: what follows the form's end, or a text
            # field sent again and again, would otherwise be read without an end
            arrived += len(chunk)
            if arrived > limit + MEBIBYTE:
                raise UploadRefusedError(413, "panel.error.too_big")
            reader.feed(chunk)
        reader.finish()
    except OSError as exc:
        # The disk is full, or a folder is gone. Nothing stays behind: on a full disk the
        # leftovers would keep it full
        reader.close()
        _discard(part)
        raise _stored_nothing(exc) from exc
    except BodyStalledError as exc:
        # Nothing came for too long. Its part file goes at once, like every other leftover
        reader.close()
        _discard(part)
        raise UploadRefusedError(408, "panel.error.stalled") from exc
    except BaseException:  # a refusal, a client that went away, a stop that cut the upload
        reader.close()
        _discard(part)
        raise
    return reader


def _stored_nothing(exc: OSError) -> UploadRefusedError:
    """A write the disk refused, as an answer for the person and one line for the log."""
    log.error("Cannot store an upload: %s", exc.strerror or exc)
    return UploadRefusedError(500, "panel.error.store")


def register_changes(app: FastAPI, deps: PanelDeps) -> None:
    writer = deps.writer

    def address_of(request: Request) -> str:
        return client_ip(request.scope, deps.rule)

    def error_text(request: Request, refusal: UploadRefusedError) -> str:
        megabytes = deps.source.config.panel.upload_max_mb
        return words_of(request, deps)[refusal.key].format(megabytes=megabytes)

    def field_texts(request: Request, errors: dict[str, str], **values: str) -> dict[str, str]:
        texts = words_of(request, deps)
        return {name: texts[key].format(**values) for name, key in errors.items()}

    # ---- a new document

    def new_page(
        request: Request,
        status: int = 200,
        values: dict[str, Any] | None = None,
        errors: dict[str, str] | None = None,
        problem: str = "",
    ) -> HTMLResponse:
        choices = host_choices(deps)
        first = choices[0] if choices else {"name": "", "listed": False}
        shown = {
            "title": "",
            "host": first["name"],
            "address": "",
            "filename": "",
            "disposition": "inline",
            "description": "",
            "video": "",
            "listed": first["listed"],
            "start_mode": "now",
            "start_day": "",
            "start_time": "",
            **(values or {}),
        }
        return render(
            request,
            deps,
            "new.html",
            "panel.new.title",
            status,
            values=shown,
            errors=errors or {},
            problem=problem,
            hosts=choices,
            **upload_limit(deps, words_of(request, deps)),
        )

    def typed_values(form: dict[str, str]) -> dict[str, Any]:
        """What the person typed, to show the form again without making them type it twice."""
        values: dict[str, Any] = {
            name: form.get(name, "")
            for name in ("title", "host", "address", "filename", "description", "video")
        }
        values["disposition"] = form.get("disposition", "inline")
        values["listed"] = "listed" in form
        values["start_mode"] = start_mode(form)
        values["start_day"] = form.get("start_day", "")
        values["start_time"] = form.get("start_time", "")
        return values

    @app.api_route("/new", methods=["GET", "HEAD"], include_in_schema=False)
    async def new(request: Request) -> Response:
        return new_page(request)

    @app.post("/new", include_in_schema=False)
    async def create(request: Request) -> Response:
        hosts = list(deps.source.config.hosts)
        chosen: list[Settings] = []
        seen: dict[str, str] = {}
        named: dict[str, str] = {}  # what the sentence of a refused start time names

        def on_fields(fields: dict[str, str], upload_name: str) -> None:
            # The text fields are in and the file is about to start: a mistake here is
            # answered at once, and the file is not read
            seen.update(fields)
            settings = read_settings(fields, hosts, upload_name=upload_name, now=deps.now())
            named.update(settings.values)
            if settings.errors:
                raise UploadRefusedError(400, "panel.error.check", settings.errors)
            wanted = settings.document()
            if _other_with(_fresh(deps), wanted.host, wanted.path, None) is not None:
                raise UploadRefusedError(
                    400, "panel.error.check", {"address": "panel.error.address_used"}
                )
            chosen.append(settings)

        part = writer.new_part()
        try:
            await _receive(request, deps, part, on_fields)
        except ClientDisconnect:
            return Response(status_code=400)
        except UploadRefusedError as refusal:
            others = _fresh(deps)
            holder = _other_with(others, seen.get("host", ""), _typed_path(seen), None)
            errors = field_texts(
                request, refusal.errors, other=_label(holder) if holder else "", **named
            )
            problem = error_text(request, refusal)
            if refusal.key in (
                "panel.error.file",
                "panel.error.not_pdf",
                "panel.error.too_big",
                "panel.error.stalled",
            ):
                errors["file"], problem = problem, ""
            return new_page(request, refusal.status, typed_values(seen), errors, problem)
        settings = chosen[0]
        now = _now()
        document = settings.document(created=now, updated=now)
        async with deps.changes:
            # Again, now that the file is here: another upload may have taken the address
            holder = _other_with(_fresh(deps), document.host, document.path, None)
            if holder is not None:
                _discard(part)
                errors = field_texts(
                    request, {"address": "panel.error.address_used"}, other=_label(holder)
                )
                return new_page(request, 400, typed_values(seen), errors)
            doc_id = await asyncio.to_thread(writer.new_id, document.label)
            try:
                await asyncio.to_thread(writer.create, doc_id, part, document)
            except OSError as exc:
                _discard(part)
                problem = error_text(request, _stored_nothing(exc))
                return new_page(request, 500, typed_values(seen), problem=problem)
            deps.refresh()
        detail = f"{document.host}"
        if document.starts_on is not None:
            detail += f", starts_on {_utc(document.starts_on)}"
        deps.actions.record("create", address_of(request), doc_id, detail)
        return _to(f"/d/{doc_id}", "created" if document.starts_on is None else "created_timed")

    # ---- one document

    def current(raw_id: str) -> Entry:
        """The document of an address as it is on disk now, checked against the others.
        Raises `_Refused` when the address is not a document's."""
        folder = document_folder(deps.paths.routes_dir, raw_id)
        if folder is None or folder.is_symlink() or not folder.is_dir():
            raise _Refused(not_found())
        entry = _fresh(deps).get(raw_id)
        if entry is None:
            raise _Refused(not_found())
        return entry

    def whole(raw_id: str) -> tuple[str, Document]:
        """As `current`, for a document that is not broken. A broken one has one button, the
        trash: also when its route.yaml can be read."""
        entry = current(raw_id)
        if entry.broken or entry.document is None:
            raise _Refused(not_found())
        return entry.id, entry.document

    def editable(raw_id: str) -> tuple[str, Document]:
        """As `whole`, for what only a document with a file of its own can do: a folder
        document is made by hand."""
        doc_id, document = whole(raw_id)
        if document.is_dir or document.file is None:
            raise _Refused(not_found())
        return doc_id, document

    def replaceable(raw_id: str) -> tuple[str, Document]:
        """As `editable`, for a file stored under a PDF's name. The new file takes the stored
        name, and the panel only takes PDFs: any other file was put there by hand, and is
        replaced by hand."""
        doc_id, document = editable(raw_id)
        if not stored_as_pdf(document.file):
            raise _Refused(not_found())
        return doc_id, document

    def shown(request: Request, doc_id: str, **more: Any) -> Response:
        """The document's page with a problem on it, from the panel's own view of it."""
        entry = deps.source.documents.get(doc_id) or _fresh(deps).get(doc_id)
        if entry is None:
            return not_found()
        return document_page(request, deps, entry, **more)

    @app.post("/d/{raw_id}", include_in_schema=False)
    async def save(request: Request, raw_id: str) -> Response:
        form: dict[str, str] = request.scope.get(FORM_KEY, {})
        try:
            async with deps.changes:
                doc_id, before = editable(raw_id)
                settings = read_settings(form, list(deps.source.config.hosts), current=before)
                holder = None
                if not settings.errors:
                    wanted = settings.document()
                    # Asked only when the address moves: documents that shared one before this
                    # rule keep working, and their other settings can still be saved
                    if (wanted.host, wanted.path) != (before.host, before.path):
                        holder = _other_with(_fresh(deps), wanted.host, wanted.path, doc_id)
                    if holder is not None:
                        settings.errors["address"] = "panel.error.address_used"
                if settings.errors:
                    errors = field_texts(
                        request, settings.errors, other=_label(holder) if holder else ""
                    )
                    values = {**typed_values(form), "address": form.get("address", "")}
                    return shown(request, doc_id, status=400, values=values, errors=errors)
                after = settings.document(updated=_now())
                await asyncio.to_thread(writer.save, doc_id, after)
                deps.refresh()
        except _Refused as refused:
            return refused.response
        changed = changed_fields(before, after)
        deps.actions.record("update", address_of(request), doc_id, ", ".join(changed) or "-")
        return _to(f"/d/{doc_id}", "saved")

    @app.post("/d/{raw_id}/file", include_in_schema=False)
    async def replace(request: Request, raw_id: str) -> Response:
        try:
            doc_id, _ = replaceable(raw_id)  # before a byte of the body is read
        except _Refused as refused:
            return refused.response
        names: list[str] = []

        def on_fields(fields: dict[str, str], upload_name: str) -> None:
            name = fields.get("filename", "").strip() or clean_file_name(upload_name)
            try:
                Document(host="x.example", path="/x", file="x.pdf", filename=name)
            except ValueError as exc:
                raise UploadRefusedError(
                    400, "panel.error.check", {"file": "panel.error.filename"}
                ) from exc
            names.append(name)

        part = writer.new_part()
        try:
            await _receive(request, deps, part, on_fields)
        except ClientDisconnect:
            return Response(status_code=400)
        except UploadRefusedError as refusal:
            errors = field_texts(request, refusal.errors) or {"file": error_text(request, refusal)}
            return shown(request, doc_id, status=refusal.status, errors=errors)
        try:
            async with deps.changes:
                doc_id, before = replaceable(raw_id)  # again: it may have changed meanwhile
                stored = before.file or ""
                reader_name = before.filename or stored
                await asyncio.to_thread(
                    writer.replace_file, doc_id, stored, part, _keep(deps), reader_name
                )
                after = before.model_copy(update={"filename": names[0], "updated": _now()})
                await asyncio.to_thread(writer.save, doc_id, after)
                deps.refresh()
        except _Refused as refused:
            _discard(part)
            return refused.response
        except OSError as exc:
            _discard(part)
            errors = {"file": error_text(request, _stored_nothing(exc))}
            return shown(request, doc_id, status=500, errors=errors)
        deps.actions.record("replace", address_of(request), doc_id, "file")
        return _to(f"/d/{doc_id}", "replaced")

    async def switch(request: Request, raw_id: str, on: bool) -> Response:
        try:
            async with deps.changes:
                doc_id, before = whole(raw_id)  # a broken document can only go to the trash
                if on:
                    holder = _holder(_fresh(deps), before.host, before.path, doc_id)
                    if holder is not None:
                        # Refused while a switched-on document has the address; say which one
                        text = words_of(request, deps)["panel.error.address_taken"]
                        return shown(
                            request, doc_id, status=409, problem=text.format(other=_label(holder))
                        )
                # Either way a start time goes: "on" is on now, and "off" is off for good
                after = before.model_copy(
                    update={"enabled": on, "starts_on": None, "updated": _now()}
                )
                await asyncio.to_thread(writer.save, doc_id, after)
                deps.refresh()
        except _Refused as refused:
            return refused.response
        deps.actions.record("enable" if on else "disable", address_of(request), doc_id)
        return _to(f"/d/{doc_id}", "enabled" if on else "disabled")

    @app.post("/d/{raw_id}/enable", include_in_schema=False)
    async def enable(request: Request, raw_id: str) -> Response:
        return await switch(request, raw_id, on=True)

    @app.post("/d/{raw_id}/disable", include_in_schema=False)
    async def disable(request: Request, raw_id: str) -> Response:
        return await switch(request, raw_id, on=False)

    @app.post("/d/{raw_id}/start", include_in_schema=False)
    async def start_at(request: Request, raw_id: str) -> Response:
        """Switch a document on at a time: it is switched on now, with `starts_on` ahead."""
        form: dict[str, str] = request.scope.get(FORM_KEY, {})
        texts = words_of(request, deps)
        typed = {"day": form.get("start_day", ""), "time": form.get("start_time", "")}
        try:
            async with deps.changes:
                doc_id, before = whole(raw_id)
                try:
                    moment = start_moment(
                        typed["day"], typed["time"], form.get("zone", ""), deps.now()
                    )
                except StartRefusedError as refusal:
                    text = texts[refusal.key].format(**refusal.values)
                    return shown(request, doc_id, status=400, errors={"start": text}, start=typed)
                holder = _holder(_fresh(deps), before.host, before.path, doc_id)
                if holder is not None:
                    text = texts["panel.error.address_taken"].format(other=_label(holder))
                    return shown(request, doc_id, status=409, problem=text, start=typed)
                after = before.model_copy(
                    update={"enabled": True, "starts_on": moment, "updated": _now()}
                )
                await asyncio.to_thread(writer.save, doc_id, after)
                deps.refresh()
        except _Refused as refused:
            return refused.response
        deps.actions.record("schedule", address_of(request), doc_id, _utc(moment))
        return _to(f"/d/{doc_id}", "timed")

    @app.post("/d/{raw_id}/pin", include_in_schema=False)
    async def pin(request: Request, raw_id: str) -> Response:
        texts = words_of(request, deps)
        try:
            async with deps.changes:
                doc_id, before = whole(raw_id)
                if before.pinned is not None:
                    return _to(f"/d/{doc_id}")  # a second tap changes nothing
                documents = _fresh(deps)
                entry = documents.get(doc_id)
                if entry is None or not on_list_page(deps, entry):
                    # Its button is not shown there; a page opened earlier can still send it
                    return shown(
                        request, doc_id, status=409, problem=texts["panel.error.pin_off_page"]
                    )
                others = pinned_on_page(deps, documents.entries, before.host)
                if len(others) >= MAX_PINNED:
                    # Nothing is unpinned by itself: the owner chooses which one goes
                    text = texts["panel.error.pin_limit"].format(
                        limit=MAX_PINNED, titles=", ".join(_label(other) for other in others)
                    )
                    return shown(request, doc_id, status=409, problem=text)
                now = _now()
                after = before.model_copy(update={"pinned": now, "updated": now})
                await asyncio.to_thread(writer.save, doc_id, after)
                deps.refresh()
        except _Refused as refused:
            return refused.response
        deps.actions.record("pin", address_of(request), doc_id)
        return _to(f"/d/{doc_id}", "pinned")

    @app.post("/d/{raw_id}/unpin", include_in_schema=False)
    async def unpin(request: Request, raw_id: str) -> Response:
        try:
            async with deps.changes:
                doc_id, before = whole(raw_id)
                if before.pinned is None:
                    return _to(f"/d/{doc_id}")
                after = before.model_copy(update={"pinned": None, "updated": _now()})
                await asyncio.to_thread(writer.save, doc_id, after)
                deps.refresh()
        except _Refused as refused:
            return refused.response
        deps.actions.record("unpin", address_of(request), doc_id)
        return _to(f"/d/{doc_id}", "unpinned")

    @app.post("/d/{raw_id}/delete", include_in_schema=False)
    async def delete(request: Request, raw_id: str) -> Response:
        try:
            async with deps.changes:
                doc_id = current(raw_id).id
                await asyncio.to_thread(writer.delete, doc_id, _keep(deps))
                deps.refresh()
        except _Refused as refused:
            return refused.response
        deps.actions.record("delete", address_of(request), doc_id)
        return _to("/trash" if _keep(deps) else "/", "deleted")

    # ---- the trash

    def entry_of(raw: str) -> TrashEntry:
        name = trash_entry_name(raw)
        entry = writer.entry(name) if name is not None else None
        if entry is None:
            raise _Refused(not_found())
        return entry

    def trash_problem(request: Request, key: str) -> Response:
        """Back to the trash page, with what went wrong on it."""
        texts = words_of(request, deps)
        return render(
            request,
            deps,
            "trash.html",
            "panel.nav.trash",
            409,
            entries=trash_rows(deps, texts),
            problem=texts[key],
        )

    @app.post("/trash/{raw}/restore", include_in_schema=False)
    async def restore(request: Request, raw: str) -> Response:
        done = "restored"
        try:
            async with deps.changes:
                entry = entry_of(raw)
                if entry.kind == "document":
                    parsed = read_document(writer.trash / entry.name / "document")
                    clash = (
                        isinstance(parsed, Document)
                        and parsed.enabled
                        and _holder(_fresh(deps), parsed.host, parsed.path, entry.doc_id)
                        is not None
                    )
                    await asyncio.to_thread(writer.restore_document, entry, clash)
                    done = "restored_off" if clash else "restored"
                elif entry.kind == "file":
                    folder = document_folder(deps.paths.routes_dir, entry.doc_id)
                    document = read_document(folder) if folder is not None else ""
                    if isinstance(document, str) or document.file != entry.file:
                        # Its document is gone: it can only be removed, or brought back
                        # after its document
                        return trash_problem(request, "panel.error.no_document")
                    reader_name = document.filename or document.file
                    await asyncio.to_thread(writer.restore_file, entry, _keep(deps), reader_name)
                    after = document.model_copy(
                        update={"filename": entry.filename or document.filename, "updated": _now()}
                    )
                    await asyncio.to_thread(writer.save, entry.doc_id, after)
                else:
                    return not_found()
                deps.refresh()
        except _Refused as refused:
            return refused.response
        except ChangeError as error:
            return trash_problem(request, error.key)
        deps.actions.record("restore", address_of(request), entry.doc_id, entry.kind)
        return _to(f"/d/{entry.doc_id}", done)

    @app.post("/trash/{raw}/delete", include_in_schema=False)
    async def purge(request: Request, raw: str) -> Response:
        try:
            async with deps.changes:
                entry = entry_of(raw)
                await asyncio.to_thread(writer.purge, entry.name)
        except _Refused as refused:
            return refused.response
        deps.actions.record("purge", address_of(request), entry.doc_id, entry.kind)
        return _to("/trash", "purged")


def _typed_path(form: dict[str, str]) -> str:
    """The address of a refused form as its document would have it, to name who holds it."""
    typed = form.get("address", "").strip().rstrip("/")
    return typed if typed.startswith("/") else f"/{typed}"


async def housekeeping(deps: PanelDeps, start: bool = False) -> None:
    """At the start and then once a day: empty the trash of what is older than
    `panel.trash_days`, and remove what unfinished uploads left behind: at the start all of
    it, since nothing can be arriving yet, later what is an hour old or more.
    In a thread: removing a big folder is slow, and `/healthz` must keep answering."""
    with contextlib.suppress(OSError):
        days = deps.source.config.panel.trash_days
        async with deps.changes:
            removed = await asyncio.to_thread(deps.writer.purge_old, days)
        for name in removed:
            deps.actions.record("purge", "-", name.partition("-")[2], "older than trash_days")
        await asyncio.to_thread(deps.writer.clean_incoming, 0 if start else 3600)
