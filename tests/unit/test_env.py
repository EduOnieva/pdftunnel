from pathlib import Path

import pytest
from pydantic import ValidationError

from pdftunnel.config.env import EnvSettings, TunnelMode

pytestmark = pytest.mark.usefixtures("clean_env")


def test_defaults():
    env = EnvSettings()
    assert env.config_dir == Path("/config") and env.tunnel_mode is TunnelMode.BUILTIN
    assert env.web_bind is None and env.run_bind == "127.0.0.1" and env.web_port == 8080
    assert env.trusted_proxies == () and env.client_ip_header == "x-forwarded-for"
    assert env.tunnel_token is None and env.api_token is None
    assert env.cloudflared_bin == Path("/usr/local/bin/cloudflared")
    assert env.log_level == "INFO" and env.tz == "Etc/UTC"


def test_values_from_environment(monkeypatch):
    monkeypatch.setenv("TUNNEL_TOKEN", "abc")
    monkeypatch.setenv("API_TOKEN", "xyz")
    monkeypatch.setenv("WEB_PORT", "0")
    monkeypatch.setenv("log_level", "debug")
    monkeypatch.setenv("TZ", "Europe/Madrid")
    env = EnvSettings()
    assert env.tunnel_token is not None and env.tunnel_token.get_secret_value() == "abc"
    assert env.api_token is not None and env.api_token.get_secret_value() == "xyz"
    assert env.web_port == 0 and env.log_level == "DEBUG" and env.tz == "Europe/Madrid"


def test_blank_tokens_count_as_unset(monkeypatch):
    monkeypatch.setenv("TUNNEL_TOKEN", "   ")
    monkeypatch.setenv("API_TOKEN", "")
    env = EnvSettings()
    assert env.tunnel_token is None and env.api_token is None


def test_file_variable_wins(monkeypatch, tmp_path):
    secret = tmp_path / "token"
    secret.write_text("from-file\n")
    monkeypatch.setenv("TUNNEL_TOKEN", "from-env")
    monkeypatch.setenv("FILE__TUNNEL_TOKEN", str(secret))
    env = EnvSettings()
    assert env.tunnel_token is not None and env.tunnel_token.get_secret_value() == "from-file"


def test_file_variable_unreadable(monkeypatch, tmp_path):
    monkeypatch.setenv("FILE__TUNNEL_TOKEN", str(tmp_path / "missing"))
    with pytest.raises(ValueError, match="unreadable file"):
        EnvSettings()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LOG_LEVEL", "LOUD"),
        ("TZ", "Mars/Olympus"),
        ("WEB_PORT", "70000"),
        ("RELOAD_SECONDS", "0"),
        ("TUNNEL_MODE", "shared"),
        ("TRUSTED_PROXIES", "172.30.0.2, nope"),
        ("TRUSTED_PROXIES", "172.30.0.0/33"),
        ("TRUSTED_PROXIES", '["172.30.0.2"]'),
        ("CLIENT_IP_HEADER", "x forwarded for"),
        ("CLIENT_IP_HEADER", " "),
    ],
)
def test_invalid_values(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        EnvSettings()


def test_secret_is_not_printed(monkeypatch):
    monkeypatch.setenv("TUNNEL_TOKEN", "abc")
    assert "abc" not in repr(EnvSettings())


class TestModeAndBind:
    def test_external_mode_listens_on_every_address(self, monkeypatch):
        monkeypatch.setenv("TUNNEL_MODE", "external")
        env = EnvSettings()
        assert env.tunnel_mode is TunnelMode.EXTERNAL and env.run_bind == "0.0.0.0"

    def test_web_bind_wins_in_both_modes(self, monkeypatch):
        monkeypatch.setenv("WEB_BIND", "10.1.2.3")
        assert EnvSettings().run_bind == "10.1.2.3"
        monkeypatch.setenv("TUNNEL_MODE", "external")
        assert EnvSettings().run_bind == "10.1.2.3"


class TestTrustedProxies:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("172.30.0.2", ["172.30.0.2/32"]),
            ("172.30.0.0/24", ["172.30.0.0/24"]),
            ("172.30.0.2, 10.0.0.0/8 ,fd00::/8", ["172.30.0.2/32", "10.0.0.0/8", "fd00::/8"]),
            ("172.30.0.0/255.255.255.0", ["172.30.0.0/24"]),
            ("", []),
            (" , ", []),
        ],
    )
    def test_plain_text_with_commas(self, monkeypatch, value, expected):
        monkeypatch.setenv("TRUSTED_PROXIES", value)
        assert [str(n) for n in EnvSettings().trusted_proxies] == expected

    @pytest.mark.parametrize(
        ("value", "address", "network"),
        [
            ("172.30.0.7/24", "172.30.0.7", "172.30.0.0/24"),
            ("172.30.0.2, fd00::7/64", "fd00::7", "fd00::/64"),
            ("1.2.3.4/0", "1.2.3.4", "0.0.0.0/0"),  # would trust everyone
        ],
    )
    def test_an_address_inside_a_network_is_refused(self, monkeypatch, value, address, network):
        """Taken as the network, it would quietly trust every other address in it."""
        monkeypatch.setenv("TRUSTED_PROXIES", value)
        with pytest.raises(ValidationError) as info:
            EnvSettings()
        message = str(info.value)
        assert f"write {address} for that address, or {network} for the whole network" in message

    @pytest.mark.parametrize("value", ["fe80::1%eth0", "fe80::%eth0/64", "fe80::1%a b"])
    def test_a_zone_is_refused(self, monkeypatch, value):
        monkeypatch.setenv("TRUSTED_PROXIES", value)
        with pytest.raises(ValidationError, match="is not an address or a network"):
            EnvSettings()

    def test_through_a_file(self, monkeypatch, tmp_path):
        secret = tmp_path / "proxies"
        secret.write_text("172.30.0.2\n")
        monkeypatch.setenv("FILE__TRUSTED_PROXIES", str(secret))
        assert [str(n) for n in EnvSettings().trusted_proxies] == ["172.30.0.2/32"]

    def test_the_header_name_is_lower_cased(self, monkeypatch):
        monkeypatch.setenv("CLIENT_IP_HEADER", " CF-Connecting-IP ")
        assert EnvSettings().client_ip_header == "cf-connecting-ip"


class TestThePanel:
    def test_the_hash_is_a_secret(self, monkeypatch):
        monkeypatch.setenv("PANEL_PASSWORD_HASH", "scrypt:n=65536,r=8,p=1:c2FsdA:aGFzaA")
        env = EnvSettings()
        assert env.panel_password_hash is not None
        assert "c2FsdA" not in repr(env)
        assert env.panel_password_hash.get_secret_value().startswith("scrypt:")

    def test_an_empty_value_is_no_value(self, monkeypatch):
        monkeypatch.setenv("PANEL_PASSWORD_HASH", "  ")
        assert EnvSettings().panel_password_hash is None

    def test_admin_listens_on_every_address_unless_told(self, monkeypatch):
        assert EnvSettings().admin_bind == "0.0.0.0"  # also with the built-in connector mode
        monkeypatch.setenv("WEB_BIND", "10.1.2.3")
        assert EnvSettings().admin_bind == "10.1.2.3"
