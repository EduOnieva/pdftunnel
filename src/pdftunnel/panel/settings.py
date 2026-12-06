"""The settings of one document, as a form of the panel gives them.

The rules are the ones of `route.yaml`: the form's values go through the same model, and each
problem is given back under its field, as the name of a text.
"""

from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from pdftunnel.config.schema import Document
from pdftunnel.panel.files import clean_file_name, secret_address

# A field of the model -> the field of the form that the problem is shown at
_FIELD_OF = {
    "title": "title",
    "host": "host",
    "path": "address",
    "filename": "filename",
    "disposition": "disposition",
    "description": "description",
    "video": "video",
}


@dataclass
class Settings:
    data: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)  # form field -> text key

    def document(self, **more: Any) -> Document:
        return Document.model_validate({**self.data, **more})


def read_settings(
    form: dict[str, str],
    hosts: list[str],
    *,
    current: Document | None = None,
    upload_name: str | None = None,
) -> Settings:
    """`current` is the document being changed; None for a new one, whose file is then called
    `upload_name`."""
    settings = Settings()
    data = settings.data
    data["title"] = form.get("title", "")
    data["host"] = form.get("host", "")
    if data["host"] not in hosts:
        settings.errors["host"] = "panel.error.host"
    typed = form.get("address", "").strip()
    if current is None and form.get("address_mode", "secret") != "typed":
        data["path"] = secret_address()
    else:
        # A person types "price-list" as often as "/price-list"
        data["path"] = typed if typed.startswith("/") or not typed else f"/{typed}"
    stored = current.file if current is not None else clean_file_name(upload_name or "")
    data["file"] = stored
    # Empty: the file's own name. For a document that is there, what it has stays
    data["filename"] = form.get("filename", "").strip() or (
        current.filename if current is not None else stored
    )
    data["disposition"] = form.get("disposition", "inline")
    data["description"] = form.get("description", "").strip() or None
    data["video"] = form.get("video", "").strip() or None
    data["listed"] = "listed" in form
    if current is None:
        data["enabled"] = "enabled" in form
    else:
        # What the form does not hold stays as it is: the switch has its own buttons, and
        # `access` is set by hand only
        data["enabled"] = current.enabled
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


def changed_fields(before: Document, after: Document) -> list[str]:
    """Which settings a save changed, for the action log: names only, never values."""
    names = ("title", "host", "path", "filename", "disposition", "description", "video", "listed")
    return [name for name in names if getattr(before, name) != getattr(after, name)]
