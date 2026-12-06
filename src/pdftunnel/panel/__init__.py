"""The panel: `pdftunnel admin`, a second process with one password. It is the only writer of
documents, and no public entry may lead to it."""

from pdftunnel.panel.pages import PanelDeps, create_panel_app
from pdftunnel.panel.service import admin_refusals, run_admin

__all__ = ["PanelDeps", "admin_refusals", "create_panel_app", "run_admin"]
