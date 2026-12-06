"""`pdftunnel migrate`: from a 1.x `/config` folder to the 2.0 layout.

The plan is worked out first and printed; only `--no-dry-run` carries it out. The ids of the
plan are the ids of the real run: they come from the 1.x labels and paths, not from chance.
Only what 1.x would have served is copied, and `config.yaml` is written last: it is what makes
the folder a 2.0 folder, so a failure before it leaves 1.x working.
"""

import hashlib
import json
import re
import shutil
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from pdftunnel.config.loader import (
    YamlError,
    format_validation_errors,
    read_yaml,
    without_empty_values,
)
from pdftunnel.config.pages import Page
from pdftunnel.config.schema import ROUTE_FILE, Document, check_host_name
from pdftunnel.migrate import v1
from pdftunnel.paths import ConfigPaths

READABLE_LONGEST = 40
FILES_DIR = "files"  # what a folder route's folder is called in its document


class MigrateError(Exception):
    """A folder `migrate` refuses to touch. `problems` says why, one line each."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


class HalfDoneError(Exception):
    """`--no-dry-run` could not finish: the step it was at, and why. `config.yaml` is written
    last, so it is still the 1.x file and 1.x still works with the folder."""


def readable_part(label: str) -> str:
    """The readable part of an id: lower case, no accents, a-z0-9 and single hyphens, at most
    40 characters, `doc` when nothing is left."""
    plain = "".join(
        char
        for char in unicodedata.normalize("NFKD", label.lower())
        if not unicodedata.combining(char)
    )
    text = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
    return text[:READABLE_LONGEST].rstrip("-") or "doc"


@dataclass
class Copy:
    """One file to copy: what 1.x served, and where it goes inside the document's folder."""

    source: Path  # resolved, inside files/
    target: str  # relative to routes/<id>/


@dataclass
class PlannedDocument:
    route: v1.Route
    doc_id: str
    host: str
    route_yaml: dict[str, Any]
    copies: list[Copy] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Plan:
    documents: list[PlannedDocument]
    hosts: list[str]
    config_text: str
    pages_text: str | None  # None: no site/pages.yaml is written
    counters: dict[str, int] | None  # None: there are no counters to carry
    lines: list[str]


def _read_v1(paths: ConfigPaths) -> v1.Config:
    try:
        text = paths.config_file.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise MigrateError([f"no {paths.config_file}: there is nothing to migrate"]) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise MigrateError([f"cannot read {paths.config_file}: {exc}"]) from exc
    try:
        data: Any = read_yaml(text)
    except YamlError as exc:
        raise MigrateError([f"config.yaml: not valid YAML: {exc}"]) from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise MigrateError(["config.yaml: the top level must be a mapping"])
    if "hosts" in data:
        raise MigrateError(["config.yaml is already a 2.0 file (it has hosts:): nothing to do"])
    try:
        return v1.Config.model_validate(without_empty_values(data))
    except ValidationError as exc:
        problems = [f"config.yaml: {p}" for p in format_validation_errors(exc)]
        raise MigrateError(["config.yaml is not a valid 1.x file either:", *problems]) from exc


def _check_folder(paths: ConfigPaths) -> None:
    """Refuse a folder where a run would write over something: documents that are already
    under routes/, or a backup of an earlier run."""
    problems: list[str] = []
    try:
        taken = sorted(
            child.name
            for child in paths.routes_dir.iterdir()
            if not child.name.startswith(".") and child.is_dir()
        )
    except FileNotFoundError:
        taken = []
    if taken:
        problems.append(
            f"routes/ already holds {', '.join(taken)}. If an earlier migrate stopped "
            "half-way, remove routes/ (and, if state/counters.v1.json is there, rename it "
            "back to state/counters.json) before a new try"
        )
    if paths.config_backup.exists():
        problems.append(
            "config.v1.yaml is already there, and migrate never writes over a backup. Move it "
            "away first, or delete it if it is a copy of this config.yaml"
        )
    # After a run that stopped half-way this is the only copy of the 1.x counts
    if paths.counters_backup.exists() and paths.counters_file.exists():
        problems.append(
            "state/counters.v1.json is already there, and migrate never writes over a backup. "
            "If an earlier migrate stopped half-way, rename it back to state/counters.json; "
            "if not, move it away first"
        )
    if problems:
        raise MigrateError(problems)


def _hosts(main_host: str, overrides: list[str], routes: list[v1.Route]) -> dict[str, str]:
    """Each 1.x route's host name: `--host`, or the one `--route PATH=HOST` gives it."""
    problems: list[str] = []
    try:
        host = check_host_name(main_host)
    except ValueError as exc:
        raise MigrateError([f"--host {main_host}: {exc}"]) from exc
    chosen = {route.path: host for route in routes}
    for override in overrides:
        path, sep, name = override.partition("=")
        if not sep:
            problems.append(f"--route {override}: write it PATH=HOST")
            continue
        wanted = {path, path.rstrip("/") or "/", path.rstrip("/") + "/"}
        matches = [p for p in chosen if p in wanted]
        if not matches:
            problems.append(f"--route {override}: no 1.x route has the path {path}")
            continue
        try:
            chosen[matches[0]] = check_host_name(name)
        except ValueError as exc:
            problems.append(f"--route {override}: {exc}")
    if problems:
        raise MigrateError(problems)
    return chosen


def _ids(routes: list[v1.Route]) -> dict[str, str]:
    """Each route's id: its readable part, then the first four characters of the SHA-256 of
    its path; when two routes would get the same id, the later one takes the next four."""
    ids: dict[str, str] = {}
    taken: set[str] = set()
    for route in routes:
        digest = hashlib.sha256(route.path.encode("utf-8")).hexdigest()
        readable = readable_part(route.label)
        for start in range(0, len(digest) - 3, 4):
            doc_id = f"{readable}-{digest[start : start + 4]}"
            if doc_id not in taken:
                break
        taken.add(doc_id)
        ids[route.path] = doc_id
    return ids


def _served_file(files_dir: Path, candidate: Path) -> Path | None:
    """`candidate` resolved, when 1.x would serve it: a regular file that stays in files/."""
    try:
        resolved = candidate.resolve(strict=True)
        root = files_dir.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return resolved if resolved.is_relative_to(root) and resolved.is_file() else None


def _why_not_served(files_dir: Path, candidate: Path, kind: str = "regular file") -> str:
    """Why 1.x would not serve `candidate`, in the plan's words."""
    try:
        resolved = candidate.resolve(strict=True)
        root = files_dir.resolve(strict=True)
    except (OSError, RuntimeError):
        return "is a link to nothing" if candidate.is_symlink() else "is missing"
    if not resolved.is_relative_to(root):
        if candidate.is_symlink():
            return "is a link that leaves files/"
        return "lies behind a link that leaves files/"
    return f"is not a {kind}"


def _note(what: str, reason: str) -> str:
    """One problem line of the plan. What is missing may still arrive; the rest is left out."""
    return f"{what} {reason}: " + (
        "the document waits for it" if reason == "is missing" else "not copied"
    )


def _walk(
    folder: Path, files_dir: Path, relative: str, seen: set[Path]
) -> Iterator[tuple[str, Path | None]]:
    """What 1.x served under a folder route: (path inside the folder, resolved file or None
    when 1.x would not serve it: a link that leaves files/, or one to nothing). Dotfiles are
    skipped, as 1.x never served them."""
    try:
        children = sorted(folder.iterdir(), key=lambda p: p.name)
    except OSError:
        return
    for child in children:
        if child.name.startswith("."):
            continue
        name = f"{relative}/{child.name}" if relative else child.name
        if child.is_dir():
            resolved = _served_dir(files_dir, child)
            if resolved is None:
                yield name, None
            elif resolved not in seen:
                yield from _walk(child, files_dir, name, seen | {resolved})
            continue
        if child.is_file() or child.is_symlink():
            yield name, _served_file(files_dir, child)


def _served_dir(files_dir: Path, folder: Path) -> Path | None:
    try:
        resolved = folder.resolve(strict=True)
        root = files_dir.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return resolved if resolved.is_relative_to(root) else None


def _plan_document(paths: ConfigPaths, route: v1.Route, doc_id: str, host: str) -> PlannedDocument:
    data: dict[str, Any] = {"host": host, "path": route.path}
    planned = PlannedDocument(route, doc_id, host, data)
    if route.file is not None:
        name = Path(route.file).name
        data["file"] = name
        if name == ROUTE_FILE:
            planned.notes.append(f"its file is called {ROUTE_FILE}: rename it after migrating")
        source = paths.files_dir / route.file
        served = _served_file(paths.files_dir, source)
        if served is not None:
            planned.copies.append(Copy(served, name))
        else:
            reason = _why_not_served(paths.files_dir, source)
            planned.notes.append(_note(f"files/{route.file}", reason))
    else:
        data["dir"] = FILES_DIR
        data["listing"] = route.listing
        folder = paths.files_dir / (route.dir or "")
        root = _served_dir(paths.files_dir, folder) if folder.is_dir() else None
        if root is None:
            reason = _why_not_served(paths.files_dir, folder, "folder")
            planned.notes.append(_note(f"files/{route.dir}/", reason))
        else:
            for name, served in _walk(folder, paths.files_dir, "", {root}):
                if served is None:
                    reason = _why_not_served(paths.files_dir, folder / name)
                    planned.notes.append(_note(f"files/{route.dir}/{name}", reason))
                else:
                    planned.copies.append(Copy(served, f"{FILES_DIR}/{name}"))
    if route.filename is not None:
        data["filename"] = route.filename
    data["disposition"] = route.disposition.value
    if route.title is not None:
        data["title"] = route.title
    # Written out: in 1.x it was true by default
    data["listed"] = route.listed
    data["access"] = route.access
    try:
        Document.model_validate(data)
    except ValidationError as exc:
        for problem in format_validation_errors(exc):
            planned.notes.append(f"route.yaml will be broken: {problem}; fix it after migrating")
    return planned


def _config_text(old: v1.Config, hosts: list[str]) -> str:
    data: dict[str, Any] = {"hosts": hosts, "cache": {"max_age": old.cache.max_age}}
    if old.access.team_domain is not None or old.access.audience is not None:
        data["access"] = {"team_domain": old.access.team_domain, "audience": old.access.audience}
    header = "# Written by pdftunnel migrate. The 1.x file is config.v1.yaml.\n"
    return header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def _read_counters(paths: ConfigPaths) -> dict[str, int] | None:
    try:
        data = json.loads(paths.counters_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise MigrateError([f"cannot read {paths.counters_file}: {exc}"]) from exc
    if not isinstance(data, dict):
        raise MigrateError([f"{paths.counters_file} is not a set of counters"])
    return {str(k): v for k, v in data.items() if isinstance(v, int) and not isinstance(v, bool)}


def make_plan(paths: ConfigPaths, main_host: str, overrides: list[str]) -> Plan:
    """Everything `--no-dry-run` would do, and every problem seen. Changes nothing."""
    old = _read_v1(paths)
    _check_folder(paths)
    hosts_by_path = _hosts(main_host, overrides, old.routes)
    ids = _ids(old.routes)
    hosts = list(dict.fromkeys([check_host_name(main_host), *hosts_by_path.values()]))
    documents = [
        _plan_document(paths, route, ids[route.path], hosts_by_path[route.path])
        for route in old.routes
    ]
    lines = [
        "Stop the 1.x container first: while it runs, it writes state/counters.json again "
        "with its own keys.",
        "",
        f"{len(documents)} route(s) become documents under routes/:",
    ]
    for planned in documents:
        target = "files/" if planned.route.is_dir else planned.route_yaml["file"]
        lines.append(
            f"  {planned.route.path}  ->  routes/{planned.doc_id}/  "
            f"{planned.host}{planned.route.path}  ({target}, {len(planned.copies)} file(s))"
        )
        lines += [f"    problem: {note}" for note in planned.notes]
    if any(planned.route.listed for planned in documents):
        lines.append(
            "  Careful: documents marked listed: true (the 1.x default, which only meant "
            '"on the index page") will be on their host name\'s list page from the day it has '
            "one, secret addresses among them, and open to search engines. Set listed: false "
            "in their route.yaml where that is not wanted."
        )
    lines += [
        "",
        f"config.yaml is kept as config.v1.yaml; the new config.yaml has hosts: {', '.join(hosts)}"
        ", and the 1.x cache and access settings.",
    ]
    pages_text: str | None = None
    if not old.site.index:
        lines.append("site/pages.yaml: not written (the 1.x index page was off): no list pages.")
    elif paths.pages_file.exists():
        lines.append("site/pages.yaml: already there, left as it is.")
    else:
        main = check_host_name(main_host)
        pages_text = yaml.safe_dump(
            {main: {"title": old.site.title}}, sort_keys=False, allow_unicode=True
        )
        lines.append(
            f"site/pages.yaml: written, with a list page for {main} titled {old.site.title!r}: "
            "the 1.x index page lives on there."
        )
        # 1.x had no rule for its title; a list page has some
        try:
            Page.model_validate({"title": old.site.title})
        except ValidationError as exc:
            lines += [
                f"  problem: site/pages.yaml will be broken: {problem}; fix it after migrating"
                for problem in format_validation_errors(exc)
            ]
    if paths.custom_css.exists():
        lines.append(
            "custom.css: it was written for the 1.x pages; it now also lands on the list "
            "pages, whose markup and variables differ. Check it."
        )
    counts = _read_counters(paths)
    new_counts: dict[str, int] | None = None
    if counts is None:
        lines.append("state/counters.json: none, nothing to carry over.")
    else:
        new_counts = {
            planned.doc_id: counts[planned.route.path]
            for planned in documents
            if planned.route.path in counts
        }
        left = len(counts) - len(new_counts)
        lines.append(
            f"state/counters.json is kept as counters.v1.json; {len(new_counts)} count(s) move "
            "to the new ids"
            + (f"; {left} of addresses that are no longer routes stay there only." if left else ".")
        )
    return Plan(documents, hosts, _config_text(old, hosts), pages_text, new_counts, lines)


def _write_new(path: Path, text: str) -> None:
    """Written under a temporary name, then renamed: a reader never meets half a file."""
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _back_up(source: Path, backup: Path) -> None:
    """A copy under the backup's name, which must be free: migrate never writes over one. The
    file itself stays where it is until its replacement is renamed over it, so there is no
    moment without it."""
    with source.open("rb") as old, backup.open("xb") as new:
        shutil.copyfileobj(old, new)


def carry_out(plan: Plan, paths: ConfigPaths) -> None:
    """The documents, then the counters, and config.yaml last. A step that fails raises
    HalfDoneError; config.yaml is then still the 1.x file."""
    step = "making routes/"
    try:
        for planned in plan.documents:
            step = f"writing routes/{planned.doc_id}/"
            folder = paths.routes_dir / planned.doc_id
            folder.mkdir(parents=True)
            for copy in planned.copies:
                target = folder / copy.target
                target.parent.mkdir(parents=True, exist_ok=True)
                # The bytes of what 1.x served, as a regular file: a link is never copied as a
                # link. In pieces: a document can be larger than the memory at hand
                shutil.copyfile(copy.source, target)
            _write_new(
                folder / ROUTE_FILE,
                yaml.safe_dump(planned.route_yaml, sort_keys=False, allow_unicode=True),
            )
        if plan.pages_text is not None:
            step = "writing site/pages.yaml"
            paths.site_dir.mkdir(exist_ok=True)
            _write_new(paths.pages_file, plan.pages_text)
        if plan.counters is not None:
            step = "carrying the counters over in state/"
            _back_up(paths.counters_file, paths.counters_backup)
            _write_new(paths.counters_file, json.dumps(plan.counters, sort_keys=True, indent=1))
        step = "replacing config.yaml"
        _back_up(paths.config_file, paths.config_backup)
        _write_new(paths.config_file, plan.config_text)
    except OSError as exc:
        where = f" ({exc.filename})" if exc.filename else ""
        raise HalfDoneError(f"{step}: {exc.strerror or exc}{where}") from exc
