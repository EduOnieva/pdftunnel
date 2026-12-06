"""The panel's pages. Server-rendered, made for a phone first, and every one of them works
without the small script. In this phase they only show: the documents, one document, the log."""

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape

from pdftunnel.config.schema import Config, Language
from pdftunnel.i18n import words
from pdftunnel.panel.actions import ActionLog
from pdftunnel.panel.address import document_folder
from pdftunnel.panel.guard import FORM_KEY, SESSION_KEY, Guard
from pdftunnel.panel.limiter import SignInLimit
from pdftunnel.panel.password import PasswordChecker
from pdftunnel.panel.session import Session, Sessions, language_cookie, session_cookie
from pdftunnel.paths import ConfigPaths
from pdftunnel.serve import Counters, RouteTable
from pdftunnel.store import Documents, Entry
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
    html = _env.get_template(template).render(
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
    return "on" if entry.document is not None and entry.document.enabled else "off"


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
    return {
        "id": entry.id,
        "label": document.label if document is not None else entry.id,
        "link": public_link(entry),
        "state": _state(entry),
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
    pages = set(source.page_hosts())
    groups = [
        {"name": host, "page": f"https://{host}/" if host in pages else "", "rows": rows}
        for host, rows in by_host.items()
        if rows or host in pages
    ]
    if unreadable:
        groups.append({"name": problems_title, "page": "", "rows": unreadable})
    return groups


def _facts(entry: Entry, deps: PanelDeps, texts: dict[str, str]) -> list[tuple[str, str]]:
    document = entry.document
    facts: list[tuple[str, str]] = []
    if entry.problem:
        facts.append(("panel.field.problem", entry.problem))
    if document is None:
        return facts
    yes_no = {True: texts["panel.yes"], False: texts["panel.no"]}
    there, size, date = _file_facts(entry, deps.source.routes)
    facts += [
        ("panel.field.host", document.host),
        ("panel.field.address", document.path),
        ("panel.field.enabled", yes_no[document.enabled]),
        ("panel.field.listed", yes_no[document.listed]),
    ]
    if document.is_dir:
        facts.append(("panel.field.folder", f"{document.dir}/ · {texts['panel.by_hand']}"))
    else:
        facts.append(("panel.field.file", document.file or ""))
        facts.append(("panel.field.filename", document.filename or document.file or ""))
        facts.append(
            ("panel.field.disposition", texts[f"panel.field.{document.disposition.value}"])
        )
    if not there:
        facts.append(("panel.field.problem", texts["panel.file_missing"]))
    if size:
        facts += [("panel.field.size", size), ("panel.field.date", date)]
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


def _log_entries(deps: PanelDeps) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for raw in deps.actions.latest(200):
        entry = {
            name: value
            for name in ("time", "action", "address", "detail")
            if isinstance(value := raw.get(name), str)
        }
        doc_id = raw.get("id")
        # A link only for what can be a document: the log is a file, and files can be edited
        if isinstance(doc_id, str) and document_folder(deps.paths.routes_dir, doc_id) is not None:
            entry["id"] = doc_id
        entries.append(entry)
    return entries


def create_panel_app(deps: PanelDeps) -> FastAPI:
    app = FastAPI(
        title="pdftunnel panel",
        version=deps.version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        # Starlette's slash redirect is an absolute address built from the request as the
        # panel sees it: http:// behind an HTTPS proxy
        redirect_slashes=False,
    )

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
        correct = await deps.checker.check(
            form.get("password", ""), allowed=lambda: deps.limit.wait_seconds(address) == 0
        )
        if correct is None:
            return wait_page(deps.limit.wait_seconds(address))
        if not correct:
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
        language, _ = _language(request, deps)
        texts = words(language)
        seconds = deps.source.config.cache.max_age
        return render(
            request,
            deps,
            "document.html",
            entry.document.label if entry.document is not None else entry.id,
            link=public_link(entry) if not entry.broken else "",
            facts=_facts(entry, deps, texts),
            opens=_counts(deps.paths).get(entry.id, 0),
            meaning=texts["panel.opens.meaning"].format(seconds=seconds),
        )

    @app.api_route("/log", methods=["GET", "HEAD"], include_in_schema=False)
    async def action_log(request: Request) -> Response:
        return render(request, deps, "log.html", "panel.log.title", entries=_log_entries(deps))

    @app.api_route("/_pdftunnel/panel.css", methods=["GET", "HEAD"], include_in_schema=False)
    async def stylesheet() -> Response:
        return FileResponse(STATIC / "panel.css", media_type="text/css")

    @app.api_route("/_pdftunnel/panel.js", methods=["GET", "HEAD"], include_in_schema=False)
    async def script() -> Response:
        return FileResponse(STATIC / "panel.js", media_type="text/javascript")

    @app.exception_handler(404)
    async def no_route(_request: Request, _exc: Exception) -> Response:
        return not_found()

    @app.exception_handler(405)
    async def wrong_method(_request: Request, _exc: Exception) -> Response:
        return PlainTextResponse("Method not allowed\n", status_code=405)

    app.add_middleware(
        Guard,
        panel_host=lambda: deps.source.config.panel.host,
        sessions=deps.sessions,
        rule=deps.rule,
    )
    return app
