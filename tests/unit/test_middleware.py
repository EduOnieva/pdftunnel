import logging

import httpx
import pytest

from pdftunnel.web.middleware import HeadersAndAccessLog, client_ip


async def failing(scope, receive, send):
    raise RuntimeError("boom")


async def failing_late(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    raise RuntimeError("late")


async def plain(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"hello"})


def client_for(app) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=HeadersAndAccessLog(app), raise_app_exceptions=True)
    return httpx.AsyncClient(transport=transport, base_url="http://docs.example.com")


async def test_an_unexpected_error_is_answered_with_the_headers(caplog):
    async with client_for(failing) as client:
        with caplog.at_level(logging.ERROR):
            response = await client.get("/x")
    assert response.status_code == 500 and response.text == "Internal server error\n"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "boom" not in response.text
    assert "Unexpected error on GET /x" in caplog.text and "boom" in caplog.text


async def test_an_error_after_the_answer_began_is_raised():
    async with client_for(failing_late) as client:
        with pytest.raises(RuntimeError, match="late"):
            await client.get("/x")


async def test_defaults_are_added_and_head_has_no_body():
    async with client_for(plain) as client:
        get = await client.get("/x")
        head = await client.head("/x")
    assert get.text == "hello" and get.headers["cache-control"] == "no-store"
    assert head.content == b"" and head.headers["cache-control"] == "no-store"


async def test_other_scopes_pass_through():
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["type"])

    async def receive():
        return {}

    async def send(message):
        pass

    await HeadersAndAccessLog(app)({"type": "lifespan"}, receive, send)
    assert seen == ["lifespan"]


def test_client_ip():
    assert client_ip({"headers": [(b"cf-connecting-ip", b"203.0.113.9")]}) == "203.0.113.9"
    assert client_ip({"headers": [], "client": ("192.0.2.1", 5000)}) == "192.0.2.1"
    assert client_ip({}) == "-"
