"""Command-line entry point.

`run` is what the container executes; the other subcommands help configure and check it, and
only read.
"""

import argparse
import asyncio
import getpass
import secrets
import string
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence

from pydantic import ValidationError

from pdftunnel import __version__
from pdftunnel.app import Application, WebStartError
from pdftunnel.colors import MINIMUM_CONTRAST, Look, looks
from pdftunnel.config import (
    EXAMPLE_TEXT,
    Config,
    ConfigError,
    EnvSettings,
    dump_config,
    ensure_config_files,
    format_validation_errors,
    load_config,
)
from pdftunnel.config.env import TunnelMode
from pdftunnel.config.pages import (
    EXAMPLE_PAGES,
    SOURCE,
    PageParts,
    Theme,
    check_blocks,
    missing_among,
    parts_of,
    read_pages_file,
    readable_parts,
)
from pdftunnel.logging_setup import configure_logging
from pdftunnel.migrate import HalfDoneError, MigrateError, carry_out, make_plan
from pdftunnel.panel import admin_refusals, run_admin
from pdftunnel.panel.password import hash_password
from pdftunnel.paths import ConfigPaths
from pdftunnel.serve import Counters, RouteTable, request_host, site_picture
from pdftunnel.store import Documents, DocumentStore, Entry
from pdftunnel.web.pages import card_entries, list_page_html

EXIT_FAILED = 1  # a command that began its work and could not finish it
EXIT_CONFIG_ERROR = 2
EXIT_START_ERROR = 3
TOKEN_ALPHABET = string.ascii_lowercase + string.digits


PRINTS_ADDRESSES = "Careful: it prints every address, the secret ones too."


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdftunnel",
        description="Publish PDFs and other files from a folder through a Cloudflare Tunnel.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser(
        "run", help="serve the documents and run the tunnel (the container default)"
    )
    commands.add_parser("admin", help="the panel: upload and manage documents with one password")
    commands.add_parser(
        "hash-password",
        help="make the line for PANEL_PASSWORD_HASH (asks for the password, or reads one line)",
    )
    check_help = f"validate config.yaml and every document, and list them. {PRINTS_ADDRESSES}"
    commands.add_parser("check-config", help=check_help, description=check_help)
    list_help = f"the documents as a table. {PRINTS_ADDRESSES}"
    commands.add_parser("list", help=list_help, description=list_help)
    commands.add_parser("print-config", help="print the general settings as YAML")
    commands.add_parser("print-example-config", help="print the commented example config.yaml")
    commands.add_parser(
        "print-example-pages", help="print an example site/pages.yaml with every key explained"
    )
    print_page = commands.add_parser(
        "print-page",
        help="print a host name's list page as one HTML file, to look at it before it is public",
    )
    print_page.add_argument("--host", required=True, help="the host name whose page is printed")
    commands.add_parser("healthcheck", help="exit 0 when the local server reports healthy")
    migrate = commands.add_parser(
        "migrate",
        help="turn a 1.x /config folder into the 2.0 layout (prints the plan; acts only with "
        "--no-dry-run)",
    )
    migrate.add_argument("--host", required=True, help="the host name every 1.x route moves to")
    migrate.add_argument(
        "--route",
        action="append",
        default=[],
        metavar="PATH=HOST",
        help="another host name for the route at PATH (repeatable)",
    )
    acting = migrate.add_mutually_exclusive_group()
    acting.add_argument(
        "--no-dry-run", dest="act", action="store_true", help="do it, instead of printing the plan"
    )
    acting.add_argument(
        "--dry-run", dest="act", action="store_false", help="print the plan only (the default)"
    )
    token = commands.add_parser("token", help="print a random token for a secret address")
    token.add_argument("--length", type=int, default=22, help="characters (default 22)")
    return parser


def hash_password_command() -> int:
    """Prints the hash line on stdout and nothing else there; prompts and problems go to
    stderr. With a terminal it asks twice, without showing what is typed. Without one it reads
    one line and asks nothing: a prompt would warn there, and show the password."""
    if sys.stdin.isatty():
        try:
            password = getpass.getpass("Password: ")
            again = getpass.getpass("Once more: ")
        except EOFError:
            print("\nError: no password was given", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        if again != password:
            print("Error: the two are not the same", file=sys.stderr)
            return EXIT_CONFIG_ERROR
    else:
        password = sys.stdin.readline().rstrip("\r\n")
    try:
        line = hash_password(password)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    print(line)
    return 0


def make_token(length: int) -> str:
    if length < 8:
        raise ValueError("a token shorter than 8 characters can be guessed")
    return "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(length))


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command is None:
        build_parser().print_help()
        return 0
    if args.command == "print-example-config":
        print(EXAMPLE_TEXT, end="")
        return 0
    if args.command == "print-example-pages":
        print(EXAMPLE_PAGES, end="")
        return 0
    if args.command == "token":
        try:
            print(make_token(args.length))
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        return 0
    if args.command == "hash-password":
        return hash_password_command()

    try:
        env = EnvSettings()
    except ValueError as exc:
        # Field problems arrive wrapped; a FILE__ variable pointing nowhere is a bare ValueError
        problems = format_validation_errors(exc) if isinstance(exc, ValidationError) else [str(exc)]
        return _report(ConfigError([f"environment: {p}" for p in problems]))
    if args.command == "healthcheck":
        return healthcheck(env.web_port)

    paths = ConfigPaths(config_dir=env.config_dir)
    if args.command == "print-page":
        # Before the log is set up: it writes to stdout, where only the page may go
        try:
            return print_page(paths, load_config(paths), args.host)
        except ConfigError as exc:
            return _report(exc)
    configure_logging(env.log_level)
    if args.command == "migrate":
        return migrate_folder(paths, args.host, args.route, act=args.act)
    if args.command == "admin":
        try:
            return asyncio.run(run_admin(env, paths))
        except ConfigError as exc:
            return _report(exc)
        except WebStartError as exc:
            print(f"Cannot start: {exc}", file=sys.stderr)
            return EXIT_START_ERROR
    if args.command == "run":
        # Only `run` writes: its state, and the example on a first start. The other commands read
        for problem in paths.ensure(paths.state_dir):
            print(f"Warning: {problem}", file=sys.stderr)
        ensure_config_files(paths)
    try:
        config = load_config(paths)
    except ConfigError as exc:
        return _report(exc)

    if args.command == "check-config":
        return check_config(env, paths, config)
    if args.command == "list":
        return list_documents(paths, config)
    if args.command == "print-config":
        print(dump_config(config), end="")
        return 0
    try:
        return asyncio.run(Application(env, paths).run())
    except ConfigError as exc:
        return _report(exc)
    except WebStartError as exc:
        print(f"Cannot start: {exc}", file=sys.stderr)
        return EXIT_START_ERROR


def _read_documents(paths: ConfigPaths, config: Config) -> tuple[Documents, RouteTable]:
    store = DocumentStore(paths.routes_dir)
    store.scan()
    documents = store.resolve(config)
    return documents, RouteTable(paths.routes_dir, config.hosts, documents.entries)


def _flags(entry: Entry, table: RouteTable) -> list[str]:
    document = entry.document
    if document is None:
        return [f"broken: {entry.problem}"]
    flags = [
        name
        for name, on in (
            ("off", not document.enabled),
            ("unlisted", not document.listed),
            ("access", document.access),
        )
        if on
    ]
    if document.is_dir:
        if table.folder_for(entry) is None:
            flags.append("folder missing")
        if document.listed and not document.listing:
            flags.append("warning: listed without listing, so it is on no list page")
    elif table.file_for(entry) is None:
        flags.append("file missing")
    if entry.problem is not None:
        flags.append(f"broken: {entry.problem}")
    return flags


def check_config(env: EnvSettings, paths: ConfigPaths, config: Config) -> int:
    """Exit 0 even with broken documents: they are listed, and `run` serves the others."""
    documents, table = _read_documents(paths, config)
    summary = (
        f"OK: {len(config.hosts)} host name(s), {len(documents.entries)} document(s): "
        f"{documents.summary()}"
    )
    if config.access.is_configured:
        summary += f", Cloudflare Access via {config.access.team_domain}"
    print(summary)
    if not config.hosts:
        print('  No host names in config.yaml: every request is "not found"')
    for entry in documents.entries:
        document = entry.document
        if document is None:
            line = f"  {entry.id}"
        else:
            target = f"{document.dir}/" if document.is_dir else document.file
            line = f"  {entry.id}  {document.host}{document.path}  ->  {target}"
        flags = _flags(entry, table)
        print(line + (f"  [{', '.join(flags)}]" if flags else ""))
    _check_pages(paths, config, documents, table)
    if paths.custom_css.is_file() and paths.site_custom_css.is_file():
        print("custom.css is in use; site/custom.css is there too and is not used")
    if env.tunnel_mode is TunnelMode.BUILTIN and env.tunnel_token is None:
        print("run would refuse to start: TUNNEL_TOKEN is not set")
    for problem in admin_refusals(env, paths, config):
        print(f"admin would refuse to start: {problem}")
    return 0


def _check_pages(
    paths: ConfigPaths, config: Config, documents: Documents, table: RouteTable
) -> None:
    """One line per list page, then the problems and the warnings. A block that is broken
    gets its warnings too, from what can still be read of it: one run shows everything."""
    blocks, file_problem = read_pages_file(paths.pages_file)
    result = check_blocks(blocks or {}, config)
    broken = len(result.broken) + (1 if file_problem else 0)
    print(f"List pages: {len(result.pages)} working, {broken} broken")
    for host, page in sorted(result.pages.items()):
        cards = len(card_entries(documents, table, host, page))
        print(f"  {host}: {cards} card(s)")
    problems = [file_problem] if file_problem else []
    for host in sorted(result.broken):
        problems += result.broken[host]
    parts = {host: parts_of(page) for host, page in result.pages.items()}
    for key, block in (blocks or {}).items():
        host = str(key).lower()
        if host in result.broken and isinstance(block, dict):
            parts[host] = readable_parts(block)
    for host in sorted(parts):
        problems += missing_among(host, parts[host].pictures, paths.site_dir, site_picture)
    for line in problems:
        print(f"  {line}")
    for host in sorted(parts):
        for look in _shown_looks(parts[host]):
            for what, ratio in look.low_contrast():
                print(
                    f"  warning: {host}, {look.name} look: {what} has a contrast of "
                    f"{ratio:.1f}, under {MINIMUM_CONTRAST}"
                )


def _shown_looks(parts: PageParts) -> list[Look]:
    """The looks a visitor can ever get: a fixed theme shows one, and the other one's colours
    are not worth a warning."""
    if parts.colors is None:
        return []
    dark_given = parts.colors_dark.given() if parts.colors_dark is not None else {}
    light, dark = looks(parts.colors.given(), dark_given)
    shown = [light] if parts.theme is not Theme.DARK else []
    if parts.theme is not Theme.LIGHT and parts.colors_dark is not None:
        shown.append(dark)
    return shown


def print_page(paths: ConfigPaths, config: Config, name: str) -> int:
    """The list page of one host name on stdout, as one file that stands alone. Without a
    working page: why, on stderr."""
    host = request_host(name)
    blocks, file_problem = read_pages_file(paths.pages_file)
    result = check_blocks(blocks or {}, config)
    page = result.pages.get(host)
    if page is None:
        if host not in config.host_set:
            reasons = [f"{host} is not one of hosts: in config.yaml"]
        elif file_problem:
            reasons = [file_problem]
        else:
            reasons = result.broken.get(host) or [f"{SOURCE}: no block for {host}"]
        print(f"No list page for {host}:", file=sys.stderr)
        for reason in reasons:
            print(f"  {reason}", file=sys.stderr)
        return EXIT_FAILED
    documents, table = _read_documents(paths, config)
    if table.match(host, "/") is not None:
        print(
            f"Note: a document lives at / under {host}. Visitors get it, not this page.",
            file=sys.stderr,
        )
    html = list_page_html(
        config,
        documents,
        table,
        paths.site_dir,
        host,
        page,
        custom_css=paths.stylesheet(),
        standalone=True,
    )
    print(html)
    return 0


def migrate_folder(paths: ConfigPaths, host: str, routes: list[str], *, act: bool) -> int:
    try:
        plan = make_plan(paths, host, routes)
    except MigrateError as exc:
        print("Cannot migrate:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  {problem}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    for line in plan.lines:
        print(line)
    print()
    if not act:
        print("Nothing was changed. Run again with --no-dry-run to do it.")
        return 0
    try:
        carry_out(plan, paths)
    except HalfDoneError as exc:
        print("Cannot finish:", file=sys.stderr)
        print(f"  {exc}", file=sys.stderr)
        print("  config.yaml was not replaced: 1.x still works with this folder.", file=sys.stderr)
        print(
            "  Before a new try: remove routes/; rename state/counters.v1.json back to "
            "state/counters.json if it is there; delete config.v1.yaml if it is there (it is a "
            "copy).",
            file=sys.stderr,
        )
        return EXIT_FAILED
    print(
        "Done. files/ was left as it is: delete it once the new layout is checked. "
        "The way back: stop the 2.0 container, rename config.v1.yaml to config.yaml and "
        "state/counters.v1.json to state/counters.json, start the 1.1 image."
    )
    return 0


def list_documents(paths: ConfigPaths, config: Config) -> int:
    documents, _ = _read_documents(paths, config)
    counters = Counters(paths.counters_file)
    counters.load()
    rows = [("ID", "ADDRESS", "STATE", "KIND", "OPENS")]
    for entry in documents.entries:
        document = entry.document
        if entry.broken:
            state = "broken"
        else:
            state = "on" if document is not None and document.enabled else "off"
        rows.append(
            (
                entry.id,
                f"{document.host}{document.path}" if document else "-",
                state,
                ("dir" if document.is_dir else "file") if document else "-",
                str(counters.get(entry.id)),
            )
        )
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    for row in rows:
        print(
            "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        )
    return 0


def healthcheck(port: int) -> int:
    url = f"http://127.0.0.1:{port}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=4) as response:
            body = response.read().decode("utf-8", "replace").strip()
    except urllib.error.HTTPError as exc:
        with exc:
            detail = exc.read().decode("utf-8", "replace").strip()
        print(f"unhealthy: {detail or exc.code}")
        return 1
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"unhealthy: {exc}")
        return 1
    print(body)
    return 0


def _report(exc: ConfigError) -> int:
    print("Configuration error:", file=sys.stderr)
    for problem in exc.problems:
        print(f"  - {problem}", file=sys.stderr)
    return EXIT_CONFIG_ERROR
