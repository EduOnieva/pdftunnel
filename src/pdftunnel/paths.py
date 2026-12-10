"""Where files live inside the container.

Everything is under one folder, `/config`: the general settings, one folder per document under
`routes/`, the list pages under `site/`, the state `run` writes and the panel's own files.
"""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ConfigPaths:
    config_dir: Path

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.yaml"

    @property
    def custom_css(self) -> Path:
        """Optional stylesheet loaded after the public pages' own, so the look can be changed."""
        return self.config_dir / "custom.css"

    @property
    def site_custom_css(self) -> Path:
        """The same stylesheet inside `site/`: a folder mount shows a replaced file at once,
        a file mounted alone only after a restart."""
        return self.site_dir / "custom.css"

    def stylesheet(self) -> Path | None:
        """The owner's stylesheet in use: `custom.css`, as in 2.0, or else the one in `site/`.
        Looked at whenever it is asked, so a file that arrives is used at the next request."""
        for candidate in (self.custom_css, self.site_custom_css):
            if candidate.is_file():
                return candidate
        return None

    @property
    def routes_dir(self) -> Path:
        """One folder per document. Folders whose name starts with a dot are never documents."""
        return self.config_dir / "routes"

    @property
    def incoming_dir(self) -> Path:
        """The panel's work folder for uploads, inside `routes/` so a finished one is a rename."""
        return self.routes_dir / ".incoming"

    @property
    def trash_dir(self) -> Path:
        return self.routes_dir / ".trash"

    @property
    def site_dir(self) -> Path:
        return self.config_dir / "site"

    @property
    def pages_file(self) -> Path:
        return self.site_dir / "pages.yaml"

    @property
    def state_dir(self) -> Path:
        return self.config_dir / "state"

    @property
    def counters_file(self) -> Path:
        return self.state_dir / "counters.json"

    @property
    def panel_dir(self) -> Path:
        return self.config_dir / "panel"

    @property
    def secret_key_file(self) -> Path:
        """The key that signs the panel's cookies; made at its first start, mode 0600."""
        return self.panel_dir / "secret.key"

    @property
    def actions_file(self) -> Path:
        """What was done in the panel, one JSON object per line."""
        return self.panel_dir / "actions.log"

    @property
    def files_dir(self) -> Path:
        """The published files of a 1.x folder. Only `migrate` reads it."""
        return self.config_dir / "files"

    @property
    def config_backup(self) -> Path:
        """The 1.x `config.yaml`, as `migrate` keeps it for the way back."""
        return self.config_dir / "config.v1.yaml"

    @property
    def counters_backup(self) -> Path:
        """The 1.x counters, as `migrate` keeps them for the way back."""
        return self.state_dir / "counters.v1.json"

    def ensure(self, *folders: Path) -> list[str]:
        """Create the folders a command owns. Returns the problems met instead of raising: a
        read-only `/config` still serves files, it only loses the counters."""
        problems: list[str] = []
        for folder in folders:
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                problems.append(f"cannot create {folder}: {exc.strerror or exc}")
        return problems
