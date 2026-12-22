"""The settings of one document, as a form of the panel gives them.

The rules are the ones of `route.yaml`: the form's values go through the same model, and each
problem is given back under its field, as the name of a text.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from pdftunnel.config.schema import Document
from pdftunnel.panel.files import clean_file_name
from pdftunnel.panel.timing import StartRefusedError, start_moment

# A field of the model -> the field of the form that the problem is shown at
_FIELD_OF = {
    "title": "title",
    "host": "host",
    "path": "address",
    "disposition": "disposition",
    "description": "description",
    "video": "video",
}

LONGEST_ADDRESS = 200
# Small letters, digits, hyphens, dots and underscores, in parts with one slash between them. No
# part starts with a dot. Written out as ASCII: `\w` and `\d` would take other alphabets
_TYPED_ADDRESS = re.compile(r"/|(?:/[a-z0-9][a-z0-9._-]*)+/?")


def typed_address(raw: str) -> str | None:
    """An address as a person types it into a form, or None when the panel does not take it.

    A rule of the panel's forms, stricter than the one of `route.yaml`: what is typed here is
    the link as it will be printed, said and typed again, so it holds nothing that a browser
    would write another way (a space, an accent, a capital letter, a `%`), and nothing that
    cannot be seen. A document that is there keeps the address it has: `read_settings` only
    asks for an address that is new."""
    text = raw.strip()
    if text and not text.startswith("/"):
        text = f"/{text}"  # a person types "price-list" as often as "/price-list"
    if len(text) > LONGEST_ADDRESS or _TYPED_ADDRESS.fullmatch(text) is None:
        return None
    return text


@dataclass
class Settings:
    data: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)  # form field -> text key
    values: dict[str, str] = field(default_factory=dict)  # what those texts name

    def document(self, **more: Any) -> Document:
        return Document.model_validate({**self.data, **more})


def read_settings(
    form: dict[str, str],
    hosts: list[str],
    *,
    current: Document | None = None,
    upload_name: str | None = None,
    now: datetime | None = None,
) -> Settings:
    """`current` is the document being changed; None for a new one, whose file is then called
    `upload_name`, and which may start at a time: `now` says what is still ahead."""
    settings = Settings()
    data = settings.data
    data["title"] = form.get("title", "")
    data["host"] = form.get("host", "")
    if data["host"] not in hosts:
        settings.errors["host"] = "panel.error.host"
    typed = form.get("address", "").strip()
    # A person types "price-list" as often as "/price-list"
    data["path"] = typed if typed.startswith("/") or not typed else f"/{typed}"
    # The address a document has stays good, whatever it is: it may be older than this rule, or
    # made by hand. Only one that is typed new must pass
    if (current is None or data["path"] != current.path) and typed_address(typed) is None:
        settings.errors["address"] = "panel.error.address"
    stored = current.file if current is not None else clean_file_name(upload_name or "")
    data["file"] = stored
    # No form sets the name the reader saves: it is the name of the file that was uploaded.
    # For a document that is there, what it has stays; a replacement gives it a new one
    data["filename"] = current.filename if current is not None else stored
    data["disposition"] = form.get("disposition", "inline")
    data["description"] = form.get("description", "").strip() or None
    data["video"] = form.get("video", "").strip() or None
    data["listed"] = "listed" in form
    if current is None:
        _read_start(form, settings, now)
    else:
        # What the form does not hold stays as it is: the switch has its own buttons, and
        # `access` is set by hand only
        data["enabled"] = current.enabled
        data["starts_on"] = current.starts_on  # a save must not open a document before its time
        data["access"] = current.access
        data["created"] = current.created
        data["pinned"] = current.pinned  # the pin has its own buttons too
    try:
        Document.model_validate({k: v for k, v in data.items() if v is not None})
    except ValidationError as exc:
        for error in exc.errors():
            place = str(error["loc"][0]) if error["loc"] else ""
            name = _FIELD_OF.get(place, "form")
            settings.errors.setdefault(name, f"panel.error.{name}")
    if not data["path"]:
        settings.errors["address"] = "panel.error.address"
    return settings


def start_mode(form: dict[str, str]) -> str:
    """When a new document opens: `now`, `timed` or `off`. A form without the choice (a page
    that was open before 2.3, a script) is read by its tick "Switched on", as 2.2 read it."""
    return form.get("start_mode") or ("now" if "enabled" in form else "off")


def _read_start(form: dict[str, str], settings: Settings, now: datetime | None) -> None:
    mode = start_mode(form)
    settings.data["enabled"] = mode != "off"
    if mode == "timed" and now is not None:
        try:
            settings.data["starts_on"] = start_moment(
                form.get("start_day", ""), form.get("start_time", ""), form.get("zone", ""), now
            )
        except StartRefusedError as refusal:
            settings.errors["start"] = refusal.key
            settings.values.update(refusal.values)
    elif mode not in ("now", "off"):
        settings.errors["start"] = "panel.error.start.choice"


def changed_fields(before: Document, after: Document) -> list[str]:
    """Which settings a save changed, for the action log: names only, never values."""
    names = ("title", "host", "path", "filename", "disposition", "description", "video", "listed")
    return [name for name in names if getattr(before, name) != getattr(after, name)]
