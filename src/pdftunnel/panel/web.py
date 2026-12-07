"""The panel's ASGI application: its pages, its changes, and the guard around them all."""

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, Response

from pdftunnel.panel.changes import is_upload, register_changes
from pdftunnel.panel.guard import Guard
from pdftunnel.panel.pages import PanelDeps, not_found, register_pages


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
    register_pages(app, deps)
    register_changes(app, deps)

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
        uploads=is_upload,
        body_seconds=deps.body_seconds,
    )
    return app
