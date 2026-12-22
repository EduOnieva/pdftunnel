"""The panel's pages that show: the sign-in, the documents, one document, the trash, the log.
Server-rendered, made for a phone first, and every one of them works without the small script.
What changes something is in `changes.py`."""

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape

from pdftunnel.config.pages import Page
from pdftunnel.config.schema import Config, Language
from pdftunnel.i18n import words
from pdftunnel.panel.actions import ActionLog
from pdftunnel.panel.address import document_folder
from pdftunnel.panel.files import Writer, stored_as_pdf
from pdftunnel.panel.guard import BODY_SECONDS, FORM_KEY, SESSION_KEY
from pdftunnel.panel.limiter import SignInLimit
from pdftunnel.panel.password import PasswordChecker, Verdict
from pdftunnel.panel.session import Session, Sessions, language_cookie, session_cookie
from pdftunnel.paths import ConfigPaths
from pdftunnel.serve import Counters, RouteTable
from pdftunnel.store import Documents, Entry, utc_now
from pdftunnel.web.middleware import AddressRule, client_ip
from pdftunnel.web.pages import encoded_address, human_size

TEMPLATES = Path(__file__).parent / "templates"
STATIC = Path(__file__).parent / "static"
_DAY = 86400

_env = Environment(
    loader=FileSystemLoader(TEMPLATES),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


class PanelSource(Protocol):
    """The configuration and the documents as they are now; they change under hot reload."""

    @property
    def config(self) -> Config: ...
    @property
    def documents(self) -> Documents: ...
    @property
    def routes(self) -> RouteTable: ...
    def page_hosts(self) -> list[str]: ...
    def page(self, host: str) -> Page | None: ...


def _nothing() -> None:
    return None


@dataclass
class PanelDeps:
    source: PanelSource
    paths: ConfigPaths
    sessions: Sessions
    checker: PasswordChecker
    limit: SignInLimit
    actions: ActionLog
    rule: AddressRule
    version: str
    writer: Writer
    # Called after a change, so the pages show it at once and not at the next check
    refresh: Callable[[], object] = _nothing
    # Around the last step of every change: the checks that look at other documents, and the
    # renames. Never around an upload: a slow one must not hold up a switch on another document
    changes: asyncio.Lock = field(default_factory=asyncio.Lock)
    # How long the body of a POST may stay away before its request ends (the guard says how)
    body_seconds: float = BODY_SECONDS
    # The clock that says whether a document's `starts_on` has come
    now: Callable[[], datetime] = utc_now


def _language(request: Request, deps: PanelDeps) -> tuple[Language, bool]:
    """The page's language, and whether the address asked for it (`?lang=`): then the answer
    also sets the cookie. Another value is ignored."""
    known = {language.value: language for language in Language}
    if request.method in ("GET", "HEAD"):
        asked = known.get(request.query_params.get("lang", ""))
        if asked is not None:
            return asked, True
    kept = known.get(request.cookies.get("lang", ""))
    return (kept or deps.source.config.panel.language), False


def render(
    request: Request, deps: PanelDeps, template: str, title: str, status: int = 200, **context: Any
) -> HTMLResponse:
    language, asked = _language(request, deps)
    texts = words(language)
    session: Session | None = request.scope.get(SESSION_KEY)
    context.setdefault("done", _done(request, deps, texts))
    html = _env.get_template(template).render(
        here=_tab(request.url.path),
        language=language.value,
        other_language=(Language.EN if language is Language.ES else Language.ES).value,
        words=texts,
        title=texts.get(title, title),
        csrf=deps.sessions.csrf_token(session) if session is not None else "",
        **context,
    )
    response = HTMLResponse(html, status_code=status)
    if asked:
        response.headers.append("set-cookie", language_cookie(language.value))
    return response


def _tab(path: str) -> str:
    """The menu's tab a page belongs to; a document's own page belongs to the documents."""
    if path == "/" or path.startswith("/d/"):
        return "documents"
    return path.strip("/")


def _done(request: Request, deps: PanelDeps, texts: dict[str, str]) -> str:
    """What a change left to say on the page it leads to: `?m=saved`. Only the name of a text
    travels in the address, never the text."""
    text = texts.get(f"panel.done.{request.query_params.get('m', '')}", "")
    minutes = -(-deps.source.config.cache.max_age // 60)
    return text.format(minutes=minutes) if text else ""


def words_of(request: Request, deps: PanelDeps) -> dict[str, str]:
    return words(_language(request, deps)[0])


def host_choices(deps: PanelDeps) -> list[dict[str, Any]]:
    """The public names to choose from, each with where the tick "On the list page" starts:
    as that host name's list page says, and unticked for a host name without one."""
    choices = []
    for host in deps.source.config.hosts:
        page = deps.source.page(host)
        choices.append({"name": host, "listed": page.listed_by_default if page else False})
    return choices


def on_list_page(deps: PanelDeps, entry: Entry) -> bool:
    """Whether the document has a place on a list page: listed, switched on with its time
    come, not broken, and its host name has a page. Only such a document can be pinned, and
    only its pin counts."""
    document = entry.document
    return (
        document is not None
        and entry.served
        and document.listed
        and deps.source.page(document.host) is not None
    )


def pinned_on_page(deps: PanelDeps, entries: Iterable[Entry], host: str) -> list[Entry]:
    """The pinned documents of a host name's list page, as the page shows them: the one pinned
    last first."""
    pinned = [
        (entry.document.pinned, entry.document.label.casefold(), entry)
        for entry in entries
        if entry.document is not None
        and entry.document.host == host
        and entry.document.pinned is not None
        and on_list_page(deps, entry)
    ]
    # As on the page: two pins of one second follow each other by title, then by id
    pinned.sort(key=lambda item: (item[1], item[2].id))
    pinned.sort(key=lambda item: item[0], reverse=True)
    return [entry for _, _, entry in pinned]


def upload_limit(deps: PanelDeps, texts: dict[str, str]) -> dict[str, Any]:
    megabytes = deps.source.config.panel.upload_max_mb
    return {
        "megabytes": megabytes,
        "limit": texts["panel.field.pdf.limit"].format(megabytes=megabytes),
    }


def document_page(
    request: Request,
    deps: PanelDeps,
    entry: Entry,
    *,
    status: int = 200,
    values: dict[str, Any] | None = None,
    errors: dict[str, str] | None = None,
    problem: str = "",
    start: dict[str, str] | None = None,
) -> HTMLResponse:
    """One document: its link, its settings as a form, its file, its switches. A folder
    document is made by hand and has no form; a broken one can only go to the trash. A file
    that is not stored under a PDF's name is replaced by hand, not here."""
    texts = words_of(request, deps)
    document = entry.document
    # A broken document has one button, the trash: also when its route.yaml can be read (its
    # host name left hosts:, its address is taken). Its form would offer only the valid host
    # names, and a plain Save would move it to the first of them
    whole = document is not None and not entry.broken
    editable = whole and document is not None and not document.is_dir
    if values is None and document is not None:
        values = {
            "title": document.title or "",
            "host": document.host,
            "address": document.path,
            "filename": document.filename or "",
            "disposition": document.disposition.value,
            "description": document.description or "",
            "video": document.video or "",
            "listed": document.listed,
        }
    return render(
        request,
        deps,
        "document.html",
        document.label if document is not None else entry.id,
        status,
        id=entry.id,
        link=public_link(entry) if not entry.broken else "",
        # With a form on the page the facts say only what the form does not
        facts=_facts(entry, deps, texts, brief=editable),
        state=_state(entry),
        opens=_counts(deps.paths).get(entry.id, 0),
        meaning=texts["panel.opens.meaning"].format(seconds=deps.source.config.cache.max_age),
        editable=editable,
        replaceable=editable and document is not None and stored_as_pdf(document.file),
        switchable=whole,
        # A time can be set, or set again, for a document that is not open: off, or waiting
        timeable=whole and not entry.served,
        start=start or {"day": "", "time": ""},
        **_start_of(entry),
        # A pin can always be taken away; it can be set only where it would show
        pinned=whole and document is not None and document.pinned is not None,
        pinnable=whole and on_list_page(deps, entry),
        values=values or {},
        errors=errors or {},
        problem=problem,
        hosts=host_choices(deps),
        **upload_limit(deps, texts),
    )


def trash_rows(deps: PanelDeps, texts: dict[str, str]) -> list[dict[str, Any]]:
    """What the trash page lists, newest first."""
    days = deps.source.config.panel.trash_days
    ids = {entry.id for entry in deps.source.documents.entries}
    rows = []
    for item in deps.writer.entries():
        # A file comes back into its document; without it, it can only be removed
        orphan = item.kind == "file" and item.doc_id not in ids
        try:
            removed_on = (item.time + timedelta(days=days)).strftime("%Y-%m-%d")
        except OverflowError:  # a folder made by hand, named for the end of the calendar
            removed_on = ""
        rows.append(
            {
                "name": item.name,
                "kind": item.kind,
                "id": item.doc_id,
                "label": item.label,
                "deleted": item.time.strftime("%Y-%m-%d %H:%M UTC"),
                "removed_on": removed_on,
                "restorable": item.kind in ("document", "file") and not orphan,
                "note": texts["panel.error.no_document"] if orphan else "",
            }
        )
    return rows


def not_found() -> Response:
    return PlainTextResponse("Not found\n", status_code=404)


def _date(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%d")


def _file_facts(entry: Entry, routes: RouteTable) -> tuple[bool, str, str]:
    """Whether the document's file (or folder) is there, and a file's size and date."""
    document = entry.document
    if document is None:
        return False, "", ""
    if document.is_dir:
        return routes.folder_for(entry) is not None, "", ""
    file = routes.file_for(entry)
    try:
        stat = file.stat() if file is not None else None
    except OSError:
        stat = None
    if stat is None:
        return False, "", ""
    return True, human_size(stat.st_size), _date(stat.st_mtime)


def public_link(entry: Entry) -> str:
    """The full link of a document, written so that it stays one link when it is pasted."""
    document = entry.document
    return f"https://{document.host}{encoded_address(document.path)}" if document else ""


def _state(entry: Entry) -> str:
    if entry.broken:
        return "broken"
    if entry.waiting:
        return "timed"
    return "on" if entry.document is not None and entry.document.enabled else "off"


def _start_of(entry: Entry) -> dict[str, str]:
    """The moment a waiting document opens, twice: as a machine reads it, for the small script
    to write in the browser's own time zone, and in UTC for a page without the script."""
    document = entry.document
    if entry.broken or not entry.waiting or document is None or document.starts_on is None:
        return {"starts_on": "", "starts_text": ""}
    moment = document.starts_on.astimezone(UTC)
    return {
        "starts_on": f"{moment:%Y-%m-%dT%H:%M:%SZ}",
        "starts_text": f"{moment:%Y-%m-%d %H:%M} UTC",
    }


def _row(entry: Entry, deps: PanelDeps, counts: dict[str, int]) -> dict[str, Any]:
    document = entry.document
    there, size, date = _file_facts(entry, deps.source.routes)
    marks: list[str] = []
    if document is not None:
        marks.append("panel.listed" if document.listed else "panel.unlisted")
        if document.is_dir:
            marks.append("panel.by_hand")
        if document.access:
            marks.append("panel.access")
        if not there:
            marks.append("panel.file_missing")
        if document.pinned is not None and on_list_page(deps, entry):
            marks.append("panel.pinned")
    created = document.created if document is not None else None
    return {
        "id": entry.id,
        "created": created.timestamp() if created is not None else float("-inf"),
        "label": document.label if document is not None else entry.id,
        "link": public_link(entry),
        "state": _state(entry),
        **_start_of(entry),
        "problem": entry.problem or "",
        "marks": marks,
        "size": size,
        "date": date,
        "opens": counts.get(entry.id, 0),
    }


def _counts(paths: ConfigPaths) -> dict[str, int]:
    """The opens, as `run` last wrote them. The panel only reads `state/`."""
    counters = Counters(paths.counters_file)
    counters.load()
    return counters.snapshot()


def _groups(deps: PanelDeps, problems_title: str) -> list[dict[str, Any]]:
    """The documents by host name, in the order of `hosts:`; what has no host name to show
    (a route.yaml that cannot be read) comes last."""
    source = deps.source
    counts = _counts(deps.paths)
    by_host: dict[str, list[dict[str, Any]]] = {host: [] for host in source.config.hosts}
    unreadable: list[dict[str, Any]] = []
    for entry in source.documents.entries:
        row = _row(entry, deps, counts)
        if entry.document is None:
            unreadable.append(row)
        else:
            by_host.setdefault(entry.document.host, []).append(row)
    for rows in (*by_host.values(), unreadable):
        # Newest first: what was just uploaded is on top. What has no time of its own (made by
        # hand) follows, by title
        rows.sort(key=lambda row: (row["label"].casefold(), row["id"]))
        rows.sort(key=lambda row: row["created"], reverse=True)
    pages = set(source.page_hosts())
    groups = [
        {"name": host, "page": f"https://{host}/" if host in pages else "", "rows": rows}
        for host, rows in by_host.items()
        if rows or host in pages
    ]
    if unreadable:
        groups.append({"name": problems_title, "page": "", "rows": unreadable})
    return groups


def _facts(
    entry: Entry, deps: PanelDeps, texts: dict[str, str], *, brief: bool = False
) -> list[tuple[str, str]]:
    """What the page says about a document, line by line. `brief` is for a document whose
    settings are in a form on the same page: only what that form does not show."""
    document = entry.document
    facts: list[tuple[str, str]] = []
    if entry.problem:
        facts.append(("panel.field.problem", entry.problem))
    if document is None:
        return facts
    yes_no = {True: texts["panel.yes"], False: texts["panel.no"]}
    there, size, date = _file_facts(entry, deps.source.routes)
    # A file that is not there is said on the file's own line
    missing = "" if there else f" · {texts['panel.file_missing']}"
    if not brief:
        facts += [("panel.field.host", document.host), ("panel.field.address", document.path)]
        if not entry.broken:
            # A broken document is not served, whatever its switch says
            facts.append(("panel.field.enabled", yes_no[document.enabled]))
        facts.append(("panel.field.listed", yes_no[document.listed]))
    if document.is_dir:
        by_hand = f"{document.dir}/ · {texts['panel.by_hand']}{missing}"
        facts.append(("panel.field.folder", by_hand))
    else:
        facts.append(("panel.field.file", f"{document.file or ''}{missing}"))
        if not brief:
            facts.append(("panel.field.filename", document.filename or document.file or ""))
            facts.append(
                ("panel.field.disposition", texts[f"panel.field.{document.disposition.value}"])
            )
    if size:
        facts += [("panel.field.size", size), ("panel.field.date", date)]
    if not brief:
        if document.description:
            facts.append(("panel.field.description", document.description))
        if document.video:
            facts.append(("panel.field.video", document.video))
    if document.access:
        facts.append(("panel.field.problem", texts["panel.access"]))
    for name, moment in (("created", document.created), ("updated", document.updated)):
        if moment is not None:
            facts.append((f"panel.field.{name}", moment.strftime("%Y-%m-%d %H:%M UTC")))
    return facts


def _when(raw: str) -> str:
    """A time of the action log as the trash page writes times; what is not one, as it is."""
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw
    if moment.tzinfo is None:
        return raw
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _log_entries(deps: PanelDeps, texts: dict[str, str]) -> list[dict[str, str]]:
    """The action log as the page shows it: what was done in the page's language, and the
    document by its title. The log is a file, and files can be edited: every piece is text
    that the page escapes, and an id is only looked at when it can be a document's."""
    entries: list[dict[str, str]] = []
    for raw in deps.actions.latest(200):
        fields = {
            name: value
            for name in ("time", "action", "address", "detail")
            if isinstance(value := raw.get(name), str)
        }
        action = fields.get("action", "")
        entry = {
            "what": texts.get(f"panel.log.action.{action}", action),
            "when": _when(fields.get("time", "")),
            "address": fields.get("address", ""),
            "detail": fields.get("detail", ""),
        }
        doc_id = raw.get("id")
        if isinstance(doc_id, str) and document_folder(deps.paths.routes_dir, doc_id) is not None:
            there = deps.source.documents.get(doc_id)
            # Its title and a link while it is there; its id when it is gone
            entry["title"] = _label_of(there) if there is not None else doc_id
            if there is not None:
                entry["id"] = doc_id
        entries.append(entry)
    return entries


def _label_of(entry: Entry) -> str:
    return entry.document.label if entry.document is not None else entry.id


def register_pages(app: FastAPI, deps: PanelDeps) -> None:
    def login_page(request: Request, status: int = 200, **context: Any) -> HTMLResponse:
        return render(request, deps, "login.html", "panel.login.title", status, **context)

    @app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
    async def healthz() -> PlainTextResponse:
        return PlainTextResponse("ok\n")

    @app.api_route("/login", methods=["GET", "HEAD"], include_in_schema=False)
    async def login(request: Request) -> Response:
        return login_page(request)

    @app.post("/login", include_in_schema=False)
    async def sign_in(request: Request) -> Response:
        form: dict[str, str] = request.scope.get(FORM_KEY, {})
        address = client_ip(request.scope, deps.rule)
        language, _ = _language(request, deps)
        texts = words(language)

        def wait_page(seconds: float) -> Response:
            minutes = max(1, round(seconds / 60))
            response = login_page(
                request,
                429,
                waiting=True,
                message=texts["panel.login.wait"].format(minutes=minutes),
            )
            response.headers["retry-after"] = str(int(seconds) + 1)
            return response

        # Asked again once the check's turn has come: tries that waited in line are counted
        verdict = await deps.checker.check(
            form.get("password", ""), allowed=lambda: deps.limit.wait_seconds(address) == 0
        )
        if verdict is Verdict.BUSY:
            busy = login_page(request, 503, message=texts["panel.login.busy"])
            busy.headers["retry-after"] = "5"
            return busy
        if verdict is Verdict.LIMITED:
            return wait_page(deps.limit.wait_seconds(address))
        if verdict is Verdict.WRONG:
            deps.limit.failed(address)
            deps.actions.record("login_failed", address)
            return login_page(request, 403, message=texts["panel.login.wrong"])
        deps.limit.succeeded(address)
        days = deps.source.config.panel.session_days
        value, _session = deps.sessions.issue(days)
        deps.actions.record("login", address)
        # Always to /: no "next page" in the address could send a browser somewhere else
        response = Response(status_code=303, headers={"location": "/"})
        response.headers.append("set-cookie", session_cookie(value, days * _DAY))
        return response

    @app.post("/logout", include_in_schema=False)
    async def sign_out(request: Request) -> Response:
        deps.actions.record("logout", client_ip(request.scope, deps.rule))
        response = Response(status_code=303, headers={"location": "/login"})
        response.headers.append("set-cookie", session_cookie("", 0))
        return response

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def documents(request: Request) -> Response:
        language, _ = _language(request, deps)
        groups = _groups(deps, words(language)["panel.documents.problems"])
        return render(request, deps, "documents.html", "panel.nav.documents", groups=groups)

    @app.api_route("/d/{raw_id}", methods=["GET", "HEAD"], include_in_schema=False)
    async def document(request: Request, raw_id: str) -> Response:
        if document_folder(deps.paths.routes_dir, raw_id) is None:
            return not_found()
        entry = deps.source.documents.get(raw_id)
        if entry is None:
            return not_found()
        return document_page(request, deps, entry)

    @app.api_route("/trash", methods=["GET", "HEAD"], include_in_schema=False)
    async def trash(request: Request) -> Response:
        rows = await asyncio.to_thread(trash_rows, deps, words_of(request, deps))
        return render(request, deps, "trash.html", "panel.nav.trash", entries=rows)

    @app.api_route("/log", methods=["GET", "HEAD"], include_in_schema=False)
    async def action_log(request: Request) -> Response:
        entries = _log_entries(deps, words_of(request, deps))
        return render(request, deps, "log.html", "panel.log.title", entries=entries)

    @app.api_route("/_pdftunnel/panel.css", methods=["GET", "HEAD"], include_in_schema=False)
    async def stylesheet() -> Response:
        return FileResponse(STATIC / "panel.css", media_type="text/css")

    @app.api_route("/_pdftunnel/panel.js", methods=["GET", "HEAD"], include_in_schema=False)
    async def script() -> Response:
        return FileResponse(STATIC / "panel.js", media_type="text/javascript")
