"""`/healthz`: 200 while the tunnel is connected (or, without a connector of our own, while the
web server answers), 503 otherwise, with a word of explanation."""

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse

from pdftunnel.serve import NO_STORE
from pdftunnel.tunnel import TunnelState
from pdftunnel.web.services import WebDeps


def router(deps: WebDeps) -> APIRouter:
    api = APIRouter()

    @api.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
    async def healthz(request: Request) -> PlainTextResponse:
        status = deps.tunnel.status
        if status.state in (TunnelState.CONNECTED, TunnelState.EXTERNAL):
            return PlainTextResponse("ok\n", headers={"cache-control": NO_STORE})
        return PlainTextResponse(
            f"tunnel {status.state.value}\n", status_code=503, headers={"cache-control": NO_STORE}
        )

    return api
