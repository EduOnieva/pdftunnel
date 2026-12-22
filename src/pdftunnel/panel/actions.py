"""What was done in the panel: `panel/actions.log`, one JSON object per line.

The one file that grows in place: lines are added at its end. Past 1 MiB it becomes
`actions.log.1` (one old file is kept). The same lines go to stdout through the logger. Never
a password, never a cookie.
"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MAX_BYTES = 1024 * 1024
ACTIONS = (
    "login",
    "login_failed",
    "logout",
    "create",
    "update",
    "replace",
    "enable",
    "disable",
    "schedule",
    "delete",
    "restore",
    "purge",
    "pin",
    "unpin",
)


def _now() -> datetime:
    return datetime.now(UTC)


class ActionLog:
    def __init__(self, path: Path, now: Callable[[], datetime] = _now) -> None:
        self._path = path
        self._now = now
        self._warned = False

    @property
    def _old(self) -> Path:
        return self._path.with_name(f"{self._path.name}.1")

    def record(
        self, action: str, address: str, doc_id: str | None = None, detail: str | None = None
    ) -> None:
        entry: dict[str, Any] = {
            "time": self._now().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "action": action,
        }
        if doc_id is not None:
            entry["id"] = doc_id
        entry["address"] = address
        if detail:
            entry["detail"] = detail
        line = json.dumps(entry, ensure_ascii=False)
        log.info("%s", line)
        try:
            self._turn_over()
            new = not self._path.exists()
            with self._path.open("a", encoding="utf-8") as file:
                file.write(line + "\n")
            if new:
                self._path.chmod(0o644)
        except OSError as exc:
            # The action happened; losing its line must not undo it or fail the request
            if not self._warned:
                log.warning("Cannot write %s: %s", self._path, exc.strerror or exc)
            self._warned = True

    def _turn_over(self) -> None:
        try:
            size = self._path.stat().st_size
        except FileNotFoundError:
            return
        if size >= MAX_BYTES:
            self._path.replace(self._old)

    def latest(self, count: int = 200) -> list[dict[str, Any]]:
        """The last `count` lines, newest first, the old file included when the new one is
        short. A line that is not ours is left out."""
        entries: list[dict[str, Any]] = []
        for path in (self._path, self._old):
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict):
                    entries.append(entry)
                    if len(entries) == count:
                        return entries
        return entries
