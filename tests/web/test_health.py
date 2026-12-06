from pdftunnel.tunnel import TunnelState


async def test_healthy(client):
    response = await client.get("/healthz")
    assert response.status_code == 200 and response.text == "ok\n"
    assert response.headers["cache-control"] == "no-store"


async def test_unhealthy_while_connecting(client, deps):
    deps.tunnel.state = TunnelState.CONNECTING
    response = await client.get("/healthz")
    assert response.status_code == 503 and response.text == "tunnel connecting\n"
    assert response.headers["cache-control"] == "no-store"
    head = await client.head("/healthz")
    assert head.status_code == 503 and head.content == b""


async def test_answers_under_any_host(client):
    for host in ("127.0.0.1", "nope.example.net"):
        response = await client.get("/healthz", headers={"Host": host})
        assert response.status_code == 200


async def test_healthy_in_external_mode_while_the_server_answers(client, deps):
    deps.tunnel.state = TunnelState.EXTERNAL
    response = await client.get("/healthz")
    assert response.status_code == 200 and response.text == "ok\n"
