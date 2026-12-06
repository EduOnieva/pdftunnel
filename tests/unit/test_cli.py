import http.server
import json
import logging
import threading

import pytest

from pdftunnel import __version__
from pdftunnel.cli import EXIT_CONFIG_ERROR, EXIT_START_ERROR, main, make_token
from pdftunnel.config.loader import EXAMPLE_TEXT
from tests.conftest import FAKES_BIN, HOST, OTHER, write_document

pytestmark = pytest.mark.usefixtures("clean_env", "restore_logging")


@pytest.fixture
def restore_logging():
    """main() points the root logger at the captured stdout; later tests must not write there."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


CONFIG = f"""
hosts: [{HOST}, {OTHER}]
access:
  team_domain: t
  audience: aud
panel:
  host: files.example.com
"""


def test_version(capsys):
    with pytest.raises(SystemExit) as info:
        main(["--version"])
    assert info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_no_command_prints_help(capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "check-config" in out and "list" in out


def test_help_warns_about_secret_addresses(capsys):
    with pytest.raises(SystemExit):
        main(["check-config", "--help"])
    assert "Careful" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["list", "--help"])
    assert "Careful" in capsys.readouterr().out


def test_print_example_config(capsys):
    assert main(["print-example-config"]) == 0
    assert capsys.readouterr().out == EXAMPLE_TEXT


def test_token(capsys):
    assert main(["token"]) == 0
    token = capsys.readouterr().out.strip()
    assert len(token) == 22 and token.isalnum() and token.islower()
    assert main(["token", "--length", "12"]) == 0
    assert len(capsys.readouterr().out.strip()) == 12
    assert main(["token", "--length", "4"]) == EXIT_CONFIG_ERROR
    assert "guessed" in capsys.readouterr().err
    assert make_token(8) != make_token(8)


def test_environment_error(monkeypatch, capsys):
    monkeypatch.setenv("WEB_PORT", "abc")
    assert main(["check-config"]) == EXIT_CONFIG_ERROR
    assert "environment: web_port" in capsys.readouterr().err


def test_file_env_error(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("FILE__TUNNEL_TOKEN", str(tmp_path / "none"))
    assert main(["check-config"]) == EXIT_CONFIG_ERROR
    assert "unreadable file" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["check-config", "list", "print-config"])
def test_reading_commands_write_nothing(monkeypatch, tmp_path, capsys, command):
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    monkeypatch.setenv("CONFIG_DIR", str(config_dir))
    assert main([command]) == 0
    assert list(config_dir.iterdir()) == []


def test_check_config_on_an_empty_folder(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    assert main(["check-config"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK: 0 host name(s), 0 document(s): 0 served, 0 off, 0 broken\n")
    assert "No host names" in out
    assert "run would refuse to start: TUNNEL_TOKEN is not set" in out
    assert "admin would refuse to start: panel.host is not set" in out


def test_check_config_lists_documents(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    paths.config_file.write_text(CONFIG)
    write_document(paths, "broken-b4d1", "host: [")
    write_document(
        paths, "nolist-n0l1", {"host": HOST, "path": "/n/", "dir": "files", "listed": True}
    )
    write_document(paths, "away-a4a4", {"host": "away.example.net", "path": "/", "file": "a.pdf"})
    assert main(["check-config"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK: 2 host name(s), 14 document(s): 11 served, 1 off, 2 broken")
    assert "Cloudflare Access via t.cloudflareaccess.com" in out
    assert "  catalogue-k3f9  docs.example.com/  ->  catalogue.pdf\n" in out
    assert "  docs-d0c5  docs.example.com/docs/  ->  files/\n" in out
    assert "  secret-x9y8  docs.example.com/secret-k7f3q9x2  ->  s.pdf  [unlisted]\n" in out
    assert "  off-0ff1  docs.example.com/off  ->  o.pdf  [off, unlisted]\n" in out
    assert "  private-pr1v  docs.example.com/private  ->  p.pdf  [unlisted, access]\n" in out
    assert (
        "  missing-m1ss  docs.example.com/missing  ->  gone.pdf  [unlisted, file missing]\n" in out
    )
    assert "  broken-b4d1  [broken: route.yaml: not valid YAML:" in out
    assert "[folder missing, warning: listed without listing" in out
    assert "[unlisted, file missing, broken: host: away.example.net is not one of hosts:" in out
    assert "would refuse" not in out


def test_check_config_invalid(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text("hosts: [https://docs.example.com]\n")
    assert main(["check-config"]) == EXIT_CONFIG_ERROR
    err = capsys.readouterr().err
    assert "Configuration error:" in err and "hosts[0]: must be a host name" in err


def test_check_config_on_a_1x_file(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text("routes:\n  - path: /\n    file: a.pdf\nsite:\n  index: true\n")
    assert main(["check-config"]) == EXIT_CONFIG_ERROR
    err = capsys.readouterr().err
    assert 'routes: moved to routes/<id>/route.yaml in 2.0; run "pdftunnel migrate"' in err
    assert 'site.index: moved to site/pages.yaml in 2.0; run "pdftunnel migrate"' in err


def test_list(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    paths.state_dir.mkdir()
    paths.counters_file.write_text(json.dumps({"catalogue-k3f9": 17, "/old-key": 3}))
    write_document(paths, "broken-b4d1", "host: [")
    assert main(["list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["ID", "ADDRESS", "STATE", "KIND", "OPENS"]
    rows = {line.split()[0]: line.split() for line in lines[1:]}
    assert rows["catalogue-k3f9"] == ["catalogue-k3f9", "docs.example.com/", "on", "file", "17"]
    assert rows["docs-d0c5"][2:] == ["on", "dir", "0"]
    assert rows["off-0ff1"][2] == "off"
    assert rows["broken-b4d1"] == ["broken-b4d1", "-", "broken", "-", "0"]


def test_print_config(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    assert main(["print-config"]) == 0
    out = capsys.readouterr().out
    assert "- docs.example.com" in out and "team_domain: t.cloudflareaccess.com" in out
    assert "route" not in out  # the general settings only


def test_unreadable_config(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.yaml").mkdir()
    assert main(["check-config"]) == EXIT_CONFIG_ERROR
    assert "cannot read" in capsys.readouterr().err


def test_run_without_token(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    assert main(["run"]) == EXIT_CONFIG_ERROR
    assert "TUNNEL_TOKEN is not set" in capsys.readouterr().err
    # `run` owns state/ and writes the example on a first start
    assert (tmp_path / "state").is_dir()
    assert (tmp_path / "config.yaml").read_text() == EXAMPLE_TEXT


def test_run_with_an_unwritable_folder_warns(monkeypatch, tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setenv("CONFIG_DIR", str(blocker / "cfg"))
    assert main(["run"]) == EXIT_CONFIG_ERROR
    assert "Warning: cannot create" in capsys.readouterr().err


def test_run_refuses_a_1x_file(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    (tmp_path / "config.yaml").write_text("routes: []\n")
    assert main(["run"]) == EXIT_CONFIG_ERROR
    assert "pdftunnel migrate" in capsys.readouterr().err


def test_run_port_in_use(monkeypatch, paths, capsys):
    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    monkeypatch.setenv("WEB_PORT", str(port))
    monkeypatch.setenv("CLOUDFLARED_BIN", str(FAKES_BIN / "cloudflared"))
    try:
        assert main(["run"]) == EXIT_START_ERROR
    finally:
        sock.close()
    assert "Cannot start" in capsys.readouterr().err


class _Handler(http.server.BaseHTTPRequestHandler):
    status = 200
    body = b"ok\n"

    def do_GET(self):
        self.send_response(self.status)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_server():
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def test_healthcheck(monkeypatch, fake_server, capsys):
    monkeypatch.setenv("WEB_PORT", str(fake_server.server_port))
    assert main(["healthcheck"]) == 0
    assert capsys.readouterr().out == "ok\n"
    _Handler.status, _Handler.body = 503, b"tunnel connecting\n"
    try:
        assert main(["healthcheck"]) == 1
        assert capsys.readouterr().out == "unhealthy: tunnel connecting\n"
    finally:
        _Handler.status, _Handler.body = 200, b"ok\n"


def test_healthcheck_nothing_listening(monkeypatch, capsys):
    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    monkeypatch.setenv("WEB_PORT", str(port))
    assert main(["healthcheck"]) == 1
    assert capsys.readouterr().out.startswith("unhealthy:")


def test_print_example_pages(capsys):
    from pdftunnel.config.pages import EXAMPLE_PAGES

    assert main(["print-example-pages"]) == 0
    out = capsys.readouterr().out
    assert out == EXAMPLE_PAGES and "the same name twice" in out


def test_check_config_lists_the_pages(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    paths.config_file.write_text(CONFIG)
    paths.site_dir.mkdir()
    paths.pages_file.write_text(
        f"{HOST}:\n  title: Guides\n  logo: logo.png\n  colors: {{accent: '#FFEB3B'}}\n"
        f"{OTHER}:\n  title: Other\n  links: [{{name: N, url: 'http://x.example'}}]\n"
    )
    assert main(["check-config"]) == 0
    out = capsys.readouterr().out
    assert "List pages: 1 working, 1 broken\n" in out
    assert f"  {HOST}: 3 card(s)\n" in out  # the listed documents whose file is there
    assert f"  site/pages.yaml: {OTHER}: links[0].url: must start with https://\n" in out
    assert f"  site/pages.yaml: {HOST}: logo: logo.png is not in site/\n" in out
    assert f"  warning: {HOST}, light look: link colour on card has a contrast of 1.2" in out
    assert "under 4.5" in out


def test_check_config_with_a_broken_pages_file(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    paths.site_dir.mkdir()
    paths.pages_file.write_text("- not a mapping\n")
    assert main(["check-config"]) == 0  # never a refusal
    out = capsys.readouterr().out
    assert "List pages: 0 working, 1 broken" in out
    assert "  site/pages.yaml: the top level must be a mapping" in out


BAD_DAY = f"host: {HOST}\npath: /dated\nfile: a.pdf\ncreated: 2026-02-30\n"


def test_check_config_with_a_route_yaml_that_yaml_cannot_load(monkeypatch, paths, capsys):
    """PyYAML raises no YAMLError for a day that does not exist: the command ended with a
    traceback, for one document."""
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    monkeypatch.setenv("TUNNEL_TOKEN", "x")
    paths.config_file.write_text(CONFIG)
    write_document(paths, "dated-d4t3", BAD_DAY)
    assert main(["check-config"]) == 0
    out = capsys.readouterr().out
    assert "  dated-d4t3  [broken: route.yaml: not valid YAML: day is out of range" in out
    assert "  catalogue-k3f9  docs.example.com/  ->  catalogue.pdf\n" in out


def test_list_with_a_route_yaml_that_yaml_cannot_load(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    write_document(paths, "dated-d4t3", BAD_DAY)
    assert main(["list"]) == 0
    rows = {line.split()[0]: line.split() for line in capsys.readouterr().out.splitlines()[1:]}
    assert rows["dated-d4t3"][2] == "broken" and rows["catalogue-k3f9"][2] == "on"


@pytest.mark.parametrize("command", ["check-config", "list", "print-config"])
def test_a_config_yaml_cannot_load_is_a_refusal_in_one_line(monkeypatch, paths, capsys, command):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG + "since: 2026-02-30\n")
    assert main([command]) == EXIT_CONFIG_ERROR
    err = capsys.readouterr().err
    assert "not valid YAML: day is out of range for month" in err and "Traceback" not in err


def test_check_config_with_a_pages_file_yaml_cannot_load(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    paths.site_dir.mkdir()
    paths.pages_file.write_text(f"{HOST}:\n  title: T\n  since: 2026-02-30\n")
    assert main(["check-config"]) == 0  # never a refusal
    out = capsys.readouterr().out
    assert "List pages: 0 working, 1 broken" in out
    assert "  site/pages.yaml: not valid YAML: day is out of range for month" in out


def test_check_config_and_the_page_agree_on_which_pictures_exist(
    monkeypatch, paths, capsys, tmp_path
):
    """A link that leaves site/ is left out of the page, so check-config calls it missing."""
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    paths.site_dir.mkdir()
    (tmp_path / "outside.png").write_bytes(b"png")
    (paths.site_dir / "logo.png").symlink_to(tmp_path / "outside.png")
    (paths.site_dir / "preview.png").write_bytes(b"png")
    paths.pages_file.write_text(
        f"{HOST}:\n  title: Guides\n  logo: logo.png\n  image: preview.png\n"
    )
    assert main(["check-config"]) == 0
    out = capsys.readouterr().out
    assert f"  site/pages.yaml: {HOST}: logo: logo.png is not in site/\n" in out
    assert "preview.png is not in site/" not in out


def test_check_config_names_a_file_linked_to_route_yaml_as_missing(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    folder = write_document(paths, "settings-s3t1", {"host": HOST, "path": "/s", "file": "d.pdf"})
    (folder / "d.pdf").symlink_to(folder / "route.yaml")
    assert main(["check-config"]) == 0
    out = capsys.readouterr().out
    assert "  settings-s3t1  docs.example.com/s  ->  d.pdf  [unlisted, file missing]\n" in out
