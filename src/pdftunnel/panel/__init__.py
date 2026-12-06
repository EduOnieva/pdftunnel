"""The panel: `pdftunnel admin`, a second process with one password. It is the only writer of
documents, and no public entry may lead to it."""

from pdftunnel.panel.pages import PanelDeps
from pdftunnel.panel.service import admin_refusals, run_admin
from pdftunnel.panel.web import create_panel_app

__all__ = ["PanelDeps", "admin_refusals", "create_panel_app", "run_admin"]
