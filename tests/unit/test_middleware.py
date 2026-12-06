import ipaddress
import logging
from typing import Any

import httpx
import pytest

from pdftunnel.web.middleware import AddressRule, HeadersAndAccessLog, client_ip, request_line


async def failing(scope, receive, send):
    raise RuntimeError("boom")


async def failing_late(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    raise RuntimeError("late")


async def plain(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"hello"})


def client_for(app, rule: AddressRule | None = None) -> httpx.AsyncClient:
    middleware = HeadersAndAccessLog(app, rule or AddressRule())
    transport = httpx.ASGITransport(app=middleware, raise_app_exceptions=True)
    return httpx.AsyncClient(transport=transport, base_url="http://docs.example.com")


async def test_an_unexpected_error_is_answered_with_the_headers(caplog):
    async with client_for(failing) as client:
        with caplog.at_level(logging.ERROR):
            response = await client.get("/x")
    assert response.status_code == 500 and response.text == "Internal server error\n"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "boom" not in response.text
    assert "Unexpected error on GET docs.example.com/x" in caplog.text and "boom" in caplog.text


async def test_the_error_line_names_the_request_as_the_access_log_does(caplog):
    """The decoded path would let an address write a false line into the log."""
    async with client_for(failing) as client:
        with caplog.at_level(logging.ERROR):
            await client.get("/a%0Ab", headers={"Host": "Docs.Example.COM"})
    record = next(r for r in caplog.records if r.name == "pdftunnel.web.middleware")
    assert record.getMessage() == "Unexpected error on GET docs.example.com/a%0Ab"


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

    await HeadersAndAccessLog(app, AddressRule())({"type": "lifespan"}, receive, send)
    assert seen == ["lifespan"]


def scope(peer: str | None, *headers: tuple[str, str]) -> dict[str, Any]:
    return {
        "client": (peer, 5000) if peer else None,
        "headers": [(name.encode(), value.encode()) for name, value in headers],
    }


PROXY = AddressRule(trusted_proxies=(ipaddress.ip_network("172.30.0.0/24"),))
PROXY6 = AddressRule(trusted_proxies=(ipaddress.ip_network("fd00::/8"),))


class TestClientIp:
    def test_cloudflare_rule_of_1x(self):
        rule = AddressRule(cloudflare=True)
        assert client_ip(scope("10.0.0.1", ("cf-connecting-ip", "203.0.113.9")), rule) == (
            "203.0.113.9"
        )
        assert client_ip(scope("10.0.0.1"), rule) == "10.0.0.1"
        assert client_ip(scope(None), rule) == "-"

    @pytest.mark.parametrize(
        "value", ["garbage", "", "1.2.3.4 GET docs.example.com/x 200", "a\x85b", "fe80::1%x y"]
    )
    def test_cloudflare_rule_never_believes_what_is_not_an_address(self, value):
        """1.x wrote whatever the header held into the log."""
        forged = {
            "client": ("10.0.0.1", 5000),
            "headers": [(b"cf-connecting-ip", value.encode("latin-1"))],
        }
        assert client_ip(forged, AddressRule(cloudflare=True)) == "10.0.0.1"

    def test_cloudflare_rule_with_ipv6(self):
        rule = AddressRule(cloudflare=True)
        seen = scope("10.0.0.1", ("cf-connecting-ip", "2001:0db8::0001"))
        assert client_ip(seen, rule) == "2001:db8::1"

    def test_no_trusted_proxies_means_the_peer(self):
        rule = AddressRule()
        headers = (("x-forwarded-for", "203.0.113.9"), ("cf-connecting-ip", "198.51.100.1"))
        assert client_ip(scope("172.30.0.2", *headers), rule) == "172.30.0.2"

    def test_a_trusted_peer_and_its_header(self):
        assert client_ip(scope("172.30.0.2", ("x-forwarded-for", "203.0.113.9")), PROXY) == (
            "203.0.113.9"
        )

    def test_an_untrusted_peer_is_not_believed(self):
        forged = scope("198.51.100.7", ("x-forwarded-for", "203.0.113.9"))
        assert client_ip(forged, PROXY) == "198.51.100.7"

    def test_several_values_the_last_one_counts(self):
        many = scope("172.30.0.2", ("x-forwarded-for", "1.2.3.4, 5.6.7.8,203.0.113.9"))
        assert client_ip(many, PROXY) == "203.0.113.9"
        lines = scope(
            "172.30.0.2", ("x-forwarded-for", "1.2.3.4"), ("x-forwarded-for", "203.0.113.9")
        )
        assert client_ip(lines, PROXY) == "203.0.113.9"

    @pytest.mark.parametrize(
        "value",
        [
            "garbage",
            "",
            "203.0.113.9:443",
            "1.2.3.4, nope",
            "999.1.1.1",
            "fe80::1%eth0",  # a zone: what follows the % is free text
            "fe80::1%a b",
            "1.2.3.4, fe80::1%25eth0",
        ],
    )
    def test_a_value_that_is_not_an_address_means_the_peer(self, value):
        assert client_ip(scope("172.30.0.2", ("x-forwarded-for", value)), PROXY) == "172.30.0.2"

    def test_a_missing_header_means_the_peer(self):
        assert client_ip(scope("172.30.0.2"), PROXY) == "172.30.0.2"

    def test_ipv6(self):
        both = scope("fd00::5", ("x-forwarded-for", "2001:db8::1"))
        assert client_ip(both, PROXY6) == "2001:db8::1"
        written_long = scope("fd00::5", ("x-forwarded-for", "2001:0db8:0000::0001"))
        assert client_ip(written_long, PROXY6) == "2001:db8::1"
        assert client_ip(scope("2001:db8::2", ("x-forwarded-for", "1.2.3.4")), PROXY6) == (
            "2001:db8::2"
        )

    def test_another_header_name(self):
        rule = AddressRule(trusted_proxies=PROXY.trusted_proxies, header="cf-connecting-ip")
        headers = (("x-forwarded-for", "1.2.3.4"), ("cf-connecting-ip", "203.0.113.9"))
        assert client_ip(scope("172.30.0.2", *headers), rule) == "203.0.113.9"
        assert client_ip(scope("10.9.9.9", *headers), rule) == "10.9.9.9"

    def test_a_peer_that_is_not_an_address(self):
        assert client_ip(scope("testclient", ("x-forwarded-for", "1.2.3.4")), PROXY) == (
            "testclient"
        )


class TestRequestLine:
    def test_host_and_raw_path(self):
        line = request_line(
            {"headers": [(b"host", b"docs.example.com:8080")], "raw_path": b"/a%20b/c%C3%A1"}
        )
        assert line == "docs.example.com:8080/a%20b/c%C3%A1"

    def test_nothing_a_visitor_sends_breaks_the_line(self):
        line = request_line(
            {"headers": [(b"host", b"Docs\nevil 1.2.3.4 GET")], "raw_path": b"/a\nb\x00c d"}
        )
        assert "\n" not in line and "\x00" not in line and " " not in line
        assert line == "docs\\x0aevil\\x201.2.3.4\\x20get/a\\x0ab\\x00c\\x20d"

    def test_the_host_is_written_in_lower_case_as_the_matching_reads_it(self):
        line = request_line({"headers": [(b"host", b"Docs.Example.COM:8080")], "raw_path": b"/A"})
        assert line == "docs.example.com:8080/A"  # the path keeps its case: it is matched so

    def test_a_backslash_never_looks_like_an_escape(self):
        """`\\x0a` typed as four characters must not read as an escaped line break."""
        typed = request_line({"headers": [(b"host", b"a\\x0a")], "raw_path": b"/a\\x0ab"})
        assert typed == "a\\x5cx0a/a\\x5cx0ab"
        real = request_line({"headers": [(b"host", b"a")], "raw_path": b"/a\nb"})
        assert real == "a/a\\x0ab" and real != typed

    def test_ipv6_host_and_no_host(self):
        assert request_line({"headers": [(b"host", b"[::1]:8080")], "raw_path": b"/"}) == (
            "[::1]:8080/"
        )
        assert request_line({"headers": [], "path": "/x"}) == "/x"


async def test_the_access_log_line(caplog):
    rule = AddressRule(trusted_proxies=(ipaddress.ip_network("127.0.0.0/8"),))
    transport = httpx.ASGITransport(
        app=HeadersAndAccessLog(plain, rule), client=("127.0.0.1", 5000)
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://docs.example.com") as c:
        with caplog.at_level(logging.INFO, logger="pdftunnel.access"):
            await c.get("/a%0Ab", headers={"X-Forwarded-For": "203.0.113.9"})
            await c.get("/healthz")
    lines = [r.getMessage() for r in caplog.records if r.name == "pdftunnel.access"]
    assert len(lines) == 1  # /healthz is quiet
    assert lines[0].startswith("203.0.113.9 GET docs.example.com/a%0Ab 200 5B ")
    assert "\n" not in lines[0]
