import http.server
import io
import json
import logging
import os
import threading
from pathlib import Path

import pytest

from pdftunnel import __version__
from pdftunnel.cli import EXIT_CONFIG_ERROR, EXIT_START_ERROR, main, make_token
from pdftunnel.config.loader import EXAMPLE_TEXT
from pdftunnel.panel.password import hash_password, parse_hash_line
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


HASH_LINE = hash_password("correct horse battery staple", salt=b"0123456789abcdef")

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
    monkeypatch.setenv("PANEL_PASSWORD_HASH", HASH_LINE)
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
    assert "logo_dark:" in out and "icon_dark:" in out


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


def test_check_config_names_a_missing_picture_of_the_dark_look(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    paths.site_dir.mkdir()
    (paths.site_dir / "logo.png").write_bytes(b"png")
    (paths.site_dir / "n.svg").write_bytes(b"<svg/>")
    paths.pages_file.write_text(
        f"{HOST}:\n  title: Guides\n  logo: logo.png\n  logo_dark: dark.png\n"
        "  links:\n    - {name: N, url: 'https://s.example/', icon: n.svg, icon_dark: d.svg}\n"
    )
    assert main(["check-config"]) == 0
    out = capsys.readouterr().out
    assert "List pages: 1 working, 0 broken\n" in out
    assert f"  site/pages.yaml: {HOST}: logo_dark: dark.png is not in site/\n" in out
    assert f"  site/pages.yaml: {HOST}: links[0].icon_dark: d.svg is not in site/\n" in out
    assert "logo: logo.png is not" not in out


def _check_pages_file(monkeypatch, paths, capsys, text: str) -> str:
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    paths.site_dir.mkdir(exist_ok=True)
    paths.pages_file.write_text(text)
    assert main(["check-config"]) == 0  # never a refusal
    return str(capsys.readouterr().out)


def test_check_config_says_everything_about_a_broken_page(monkeypatch, paths, capsys):
    """One run: the mistake, and the weak colours and missing pictures next to it. In 2.0
    those two showed only after the repair."""
    (paths.site_dir).mkdir()
    (paths.site_dir / "there.svg").write_bytes(b"<svg/>")
    out = _check_pages_file(
        monkeypatch,
        paths,
        capsys,
        f"{HOST}:\n  title: Guides\n  logo: logo.png\n  logo_dark: dark.png\n"
        "  colors: {accent: '#FFEB3B'}\n  colors_dark: {text: '#202020'}\n"
        "  links:\n"
        "    - {name: N, url: 'http://x.example', icon: there.svg, icon_dark: gone.svg}\n",
    )
    assert "List pages: 0 working, 1 broken\n" in out
    assert f"  site/pages.yaml: {HOST}: links[0].url: must start with https://\n" in out
    assert f"  site/pages.yaml: {HOST}: logo: logo.png is not in site/\n" in out
    assert f"  site/pages.yaml: {HOST}: logo_dark: dark.png is not in site/\n" in out
    assert f"  site/pages.yaml: {HOST}: links[0].icon_dark: gone.svg is not in site/\n" in out
    assert "there.svg" not in out
    assert f"  warning: {HOST}, light look: link colour on card has a contrast of 1.2" in out
    assert f"  warning: {HOST}, dark look: text on card has a contrast of" in out
    assert f"  {HOST}: " not in out.replace(f"  site/pages.yaml: {HOST}: ", "")  # no card count


def test_check_config_leaves_out_the_part_that_is_the_mistake(monkeypatch, paths, capsys):
    out = _check_pages_file(
        monkeypatch,
        paths,
        capsys,
        f"{HOST}:\n  title: Guides\n  logo: logo.gif\n  colors: {{accent: red}}\n"
        "  colors_dark: {text: '#202020'}\n",
    )
    assert f"  site/pages.yaml: {HOST}: logo: must be a picture in site/" in out
    assert f"  site/pages.yaml: {HOST}: colors.accent: must be a colour" in out
    assert "is not in site/" not in out  # logo.gif is no picture name: nothing to look for
    assert "warning:" not in out  # without the light colours no look can be worked out


def test_check_config_with_broken_dark_colours_still_warns_about_the_light_look(
    monkeypatch, paths, capsys
):
    out = _check_pages_file(
        monkeypatch,
        paths,
        capsys,
        f"{HOST}:\n  title: Guides\n  colors: {{accent: '#FFEB3B'}}\n"
        "  colors_dark: {text: nope}\n",
    )
    assert f"  warning: {HOST}, light look: link colour on card" in out
    assert "dark look" not in out


@pytest.mark.parametrize(
    "block",
    [
        "  title: T\n  nope: 1\n  links: 7\n  colors: [1, 2]\n  theme: [x]\n  logo: {a: b}\n",
        "  title: T\n  nope: 1\n  links: [7, [a], {icon: 3, icon_dark: [x]}]\n  logo: 5\n",
        "  title: T\n  nope: 1\n  logo: ../../etc/passwd\n  image: pages.yaml\n",
        "  title: T\n  nope: 1\n  links:\n    - {icon: 'a/b.png', icon_dark: '.hidden.png'}\n",
    ],
)
def test_check_config_reads_a_broken_block_of_any_shape(monkeypatch, paths, capsys, block):
    """What is read of a broken block is whatever YAML gave: every type, every name."""
    out = _check_pages_file(monkeypatch, paths, capsys, f"{HOST}:\n{block}")
    assert "List pages: 0 working, 1 broken\n" in out
    assert f"  site/pages.yaml: {HOST}: nope: " in out
    assert "is not in site/" not in out  # no name here is a picture's name


def test_check_config_with_a_block_that_is_no_mapping(monkeypatch, paths, capsys):
    out = _check_pages_file(monkeypatch, paths, capsys, f"{HOST}: 7\n")
    assert f"  site/pages.yaml: {HOST}: must be a mapping of the page's settings\n" in out
    assert "warning:" not in out


@pytest.mark.parametrize(
    ("theme", "warned", "silent"),
    [
        ("light", ["light look"], ["dark look"]),
        ("dark", ["dark look"], ["light look"]),
        ("auto", ["light look", "dark look"], []),
        ("blue", ["light look", "dark look"], []),  # not a theme: the block is broken anyway
    ],
)
def test_check_config_warns_only_about_a_look_the_theme_shows(
    monkeypatch, paths, capsys, theme, warned, silent
):
    out = _check_pages_file(
        monkeypatch,
        paths,
        capsys,
        f"{HOST}:\n  title: Guides\n  theme: {theme}\n"
        "  colors: {text: '#F0F0F0'}\n  colors_dark: {text: '#202020'}\n",
    )
    for look in warned:
        assert f"  warning: {HOST}, {look}: text on card has a contrast of" in out
    for look in silent:
        assert look not in out


class TestPrintPage:
    """The list page as one file that stands alone, on stdout and nothing else there."""

    PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    PNG_ADDRESS = "data:image/png;base64,iVBORw0KGgoAAAAAAAAAAAAAAAAAAAAA"

    @pytest.fixture
    def site(self, monkeypatch, paths):
        monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
        paths.config_file.write_text(CONFIG)
        paths.site_dir.mkdir()
        for name in ("logo.png", "logo-dark.png", "icon.png", "paws.png"):
            (paths.site_dir / name).write_bytes(self.PNG)
        (paths.site_dir / "round.woff2").write_bytes(b"wOF2")
        paths.pages_file.write_text(
            f"{HOST}:\n  title: Free guides\n  logo: logo.png\n  logo_dark: logo-dark.png\n"
            "  image: preview.png\n  colors: {accent: '#123456'}\n"
            "  links:\n    - {name: N, url: 'https://s.example/', icon: icon.png}\n"
            f"{OTHER}:\n  title: Other\n  links: [{{name: N, url: 'http://x.example'}}]\n"
        )
        return paths

    def test_one_file_with_everything_inside(self, site, capsys):
        site.site_custom_css.write_text(
            'body { background-image: url("site/paws.png") }\n'
            ".a { background: url(/_pdftunnel/site/paws.png) }\n"
            ".b { background: url('site/nope.png') }\n"
            ".c { background: url(site/pages.yaml) }\n"
            '.d::after { content: "</style><script>alert(1)</script>" }\n'
            "@font-face { font-family: Mine; src: url('site/round.woff2') format('woff2') }\n"
        )
        assert main(["print-page", "--host", HOST]) == 0
        captured = capsys.readouterr()
        html = captured.out
        assert html.startswith("<!doctype html>") and html.rstrip().endswith("</html>")
        assert "<h1>Free guides</h1>" in html
        # The stylesheets are inside: the page's own, the colours, the owner's
        assert '<link rel="stylesheet"' not in html and html.count("</style>") == 3
        assert ".cards{" in html and "--accent:#123456" in html
        # The pictures are inside, the ones the stylesheet names too
        assert f'<img class="logo" src="{self.PNG_ADDRESS}" alt="">' in html
        assert f'<source srcset="{self.PNG_ADDRESS}" media="(prefers-color-scheme: dark)">' in html
        assert f'<link rel="icon" href="{self.PNG_ADDRESS}">' in html
        assert f'body {{ background-image: url("{self.PNG_ADDRESS}") }}' in html
        assert f'.a {{ background: url("{self.PNG_ADDRESS}") }}' in html
        assert "src: url(\"data:font/woff2;base64,d09GMg==\") format('woff2')" in html
        # What is not a picture of site/ stays as it was written, and is never read
        assert ".b { background: url('site/nope.png') }" in html
        assert ".c { background: url(site/pages.yaml) }" in html
        assert "title: Free guides" not in html
        # Nothing in the owner's stylesheet ends its block
        assert "<script" not in html.replace("<\\/style><script>", "")
        assert html.count("</style>") == 3
        # A card leads to the document's whole address: the file is opened from a disk
        assert f'<a class="open" href="https://{HOST}/docs/">' in html
        assert 'src="/_pdftunnel' not in html and 'href="/' not in html
        assert "Note: a document lives at /" in captured.err  # the fixture has one

    def test_it_reads_and_writes_nothing(self, site):
        before = sorted(p.relative_to(site.config_dir) for p in site.config_dir.rglob("*"))
        assert main(["print-page", "--host", HOST]) == 0
        after = sorted(p.relative_to(site.config_dir) for p in site.config_dir.rglob("*"))
        assert after == before  # no state/, no example file

    def test_the_name_as_a_person_types_it(self, site, capsys):
        assert main(["print-page", "--host", f"{HOST.upper()}."]) == 0
        assert "<h1>Free guides</h1>" in capsys.readouterr().out

    def test_log_lines_do_not_reach_the_page(self, site, capsys):
        write_document(site, "broken-b0b0", "host: [")
        assert main(["print-page", "--host", HOST]) == 0
        out = capsys.readouterr().out
        assert out.startswith("<!doctype html>") and "broken-b0b0" not in out

    def test_a_missing_picture_is_left_out(self, site, capsys):
        (site.site_dir / "logo.png").unlink()
        (site.site_dir / "icon.png").unlink()
        assert main(["print-page", "--host", HOST]) == 0
        html = capsys.readouterr().out
        assert "<img" not in html and 'rel="icon"' not in html

    def test_a_picture_that_cannot_be_read_is_left_out(self, site, capsys, monkeypatch):
        def refuse(self):
            raise PermissionError

        monkeypatch.setattr(Path, "read_bytes", refuse)
        assert main(["print-page", "--host", HOST]) == 0
        html = capsys.readouterr().out
        assert 'src=""' in html and "data:" not in html

    def test_a_stylesheet_that_cannot_be_read_is_left_out(self, site, capsys):
        site.site_custom_css.write_text("h1{color:red}")
        site.site_custom_css.chmod(0)
        if os.access(site.site_custom_css, os.R_OK):
            pytest.skip("this user reads every file")
        assert main(["print-page", "--host", HOST]) == 0
        html = capsys.readouterr().out
        assert "<h1>Free guides</h1>" in html and "color:red" not in html

    @pytest.mark.parametrize(
        ("host", "reason"),
        [
            ("nope.example.net", "nope.example.net is not one of hosts: in config.yaml"),
            (OTHER, f"site/pages.yaml: {OTHER}: links[0].url: must start with https://"),
        ],
    )
    def test_without_a_working_page_it_says_why(self, site, capsys, host, reason):
        assert main(["print-page", "--host", host]) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == f"No list page for {host}:\n  {reason}\n"

    def test_a_host_name_without_a_block(self, site, capsys):
        site.pages_file.write_text(f"{OTHER}:\n  title: Other\n")
        assert main(["print-page", "--host", HOST]) == 1
        assert f"  site/pages.yaml: no block for {HOST}\n" in capsys.readouterr().err
        site.pages_file.unlink()
        assert main(["print-page", "--host", HOST]) == 1
        assert f"  site/pages.yaml: no block for {HOST}\n" in capsys.readouterr().err

    def test_a_pages_file_that_is_broken_as_a_whole(self, site, capsys):
        site.pages_file.write_text("- not a mapping\n")
        assert main(["print-page", "--host", HOST]) == 1
        captured = capsys.readouterr()
        assert captured.out == "" and "the top level must be a mapping" in captured.err

    def test_a_broken_config(self, site, capsys):
        site.config_file.write_text("hosts: [https://nope]\n")
        assert main(["print-page", "--host", HOST]) == 2
        captured = capsys.readouterr()
        assert captured.out == "" and "Configuration error:" in captured.err

    def test_the_host_is_asked_for(self, site):
        with pytest.raises(SystemExit):
            main(["print-page"])


def test_check_config_says_which_stylesheet_is_not_used(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    paths.site_dir.mkdir()
    paths.site_custom_css.write_text("h1{}")
    assert main(["check-config"]) == 0
    assert "custom.css" not in capsys.readouterr().out  # one stylesheet: nothing to say
    paths.custom_css.write_text("h1{}")
    assert main(["check-config"]) == 0
    out = capsys.readouterr().out
    assert "custom.css is in use; site/custom.css is there too and is not used\n" in out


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
    assert "  dated-d4t3  [broken: route.yaml: not valid YAML: day " in out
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
    assert "not valid YAML: day " in err and "Traceback" not in err


def test_check_config_with_a_pages_file_yaml_cannot_load(monkeypatch, paths, capsys):
    monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
    paths.config_file.write_text(CONFIG)
    paths.site_dir.mkdir()
    paths.pages_file.write_text(f"{HOST}:\n  title: T\n  since: 2026-02-30\n")
    assert main(["check-config"]) == 0  # never a refusal
    out = capsys.readouterr().out
    assert "List pages: 0 working, 1 broken" in out
    assert "  site/pages.yaml: not valid YAML: day " in out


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


class TestHashPassword:
    def test_through_a_pipe_it_reads_one_line_and_asks_nothing(self, monkeypatch, capsys):
        monkeypatch.setattr("sys.stdin", io.StringIO("correct horse battery staple\nmore\n"))
        monkeypatch.setattr("getpass.getpass", lambda *a, **k: pytest.fail("it asked"))
        assert main(["hash-password"]) == 0
        captured = capsys.readouterr()
        # stdout carries the line and nothing else; nothing at all on stderr
        assert captured.err == "" and captured.out.count("\n") == 1
        assert parse_hash_line(captured.out.strip()).matches("correct horse battery staple")

    def test_a_windows_line_end_is_not_part_of_the_password(self, monkeypatch, capsys):
        monkeypatch.setattr("sys.stdin", io.StringIO("correct horse battery staple\r\n"))
        assert main(["hash-password"]) == 0
        assert parse_hash_line(capsys.readouterr().out.strip()).matches(
            "correct horse battery staple"
        )

    def test_with_a_terminal_it_asks_twice_without_showing(self, monkeypatch, capsys):
        class Terminal(io.StringIO):
            def isatty(self) -> bool:
                return True

        asked: list[str] = []

        def silent_prompt(prompt: str) -> str:
            asked.append(prompt)
            return "correct horse battery staple"

        monkeypatch.setattr("sys.stdin", Terminal("this is not read\n"))
        monkeypatch.setattr("getpass.getpass", silent_prompt)
        assert main(["hash-password"]) == 0
        assert asked == ["Password: ", "Once more: "]
        captured = capsys.readouterr()
        assert parse_hash_line(captured.out.strip()).matches("correct horse battery staple")
        assert "correct horse" not in captured.out + captured.err

    def test_two_that_differ_are_refused(self, monkeypatch, capsys):
        class Terminal(io.StringIO):
            def isatty(self) -> bool:
                return True

        answers = iter(["correct horse battery staple", "correct horse battery stapel"])
        monkeypatch.setattr("sys.stdin", Terminal())
        monkeypatch.setattr("getpass.getpass", lambda prompt: next(answers))
        assert main(["hash-password"]) == EXIT_CONFIG_ERROR
        captured = capsys.readouterr()
        assert captured.out == "" and "the two are not the same" in captured.err

    def test_no_answer_at_the_prompt(self, monkeypatch, capsys):
        """Ctrl-D ended in a traceback."""

        class Terminal(io.StringIO):
            def isatty(self) -> bool:
                return True

        def closed(prompt: str) -> str:
            raise EOFError

        monkeypatch.setattr("sys.stdin", Terminal())
        monkeypatch.setattr("getpass.getpass", closed)
        assert main(["hash-password"]) == EXIT_CONFIG_ERROR
        captured = capsys.readouterr()
        assert captured.out == "" and "no password was given" in captured.err

    @pytest.mark.parametrize("typed", ["short\n", "\n", "", "elevenchars\n"])
    def test_fewer_than_twelve_characters(self, monkeypatch, capsys, typed):
        monkeypatch.setattr("sys.stdin", io.StringIO(typed))
        assert main(["hash-password"]) == EXIT_CONFIG_ERROR
        captured = capsys.readouterr()
        assert captured.out == "" and "at least 12 characters" in captured.err

    def test_it_needs_no_config_folder_and_no_variable(self, monkeypatch, capsys, tmp_path):
        monkeypatch.setenv("CONFIG_DIR", str(tmp_path / "nowhere"))
        monkeypatch.setenv("WEB_PORT", "not a number")  # the environment is not even read
        monkeypatch.setattr("sys.stdin", io.StringIO("correct horse battery staple\n"))
        assert main(["hash-password"]) == 0
        assert not (tmp_path / "nowhere").exists()


class TestAdminRefusals:
    """`admin` refuses to start with exit code 2 and one clear line each; `check-config` says
    the same lines without starting anything."""

    def lines(self, capsys) -> list[str]:
        return [line.strip("- ").strip() for line in capsys.readouterr().err.splitlines()[1:]]

    def test_without_panel_host_and_without_a_hash(self, monkeypatch, paths, capsys):
        monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
        paths.config_file.write_text(f"hosts: [{HOST}]\n")
        assert main(["admin"]) == EXIT_CONFIG_ERROR
        assert self.lines(capsys) == [
            "panel.host is not set in config.yaml",
            "PANEL_PASSWORD_HASH is not set (make one with `pdftunnel hash-password`)",
        ]

    @pytest.mark.parametrize("value", ["plain-text-password", "scrypt:n=1,r=8,p=1:c2FsdA:aGFzaA"])
    def test_a_hash_that_does_not_parse_is_never_printed(self, monkeypatch, paths, capsys, value):
        monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
        monkeypatch.setenv("PANEL_PASSWORD_HASH", value)
        paths.config_file.write_text(CONFIG)
        assert main(["admin"]) == EXIT_CONFIG_ERROR
        err = capsys.readouterr().err
        assert "PANEL_PASSWORD_HASH is not a line of `pdftunnel hash-password`" in err
        assert value not in err and value.split(":")[-1] not in err.replace("<hash>", "")

    def test_the_hash_through_a_file(self, monkeypatch, paths, capsys, tmp_path):
        secret = tmp_path / "hash"
        secret.write_text(HASH_LINE + "\n")  # a line end is fine: FILE__ strips it
        monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
        monkeypatch.setenv("FILE__PANEL_PASSWORD_HASH", str(secret))
        monkeypatch.setenv("TUNNEL_TOKEN", "x")
        paths.config_file.write_text(CONFIG)
        assert main(["check-config"]) == 0
        assert "would refuse" not in capsys.readouterr().out

    @pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
    def test_folders_that_cannot_be_written_name_the_user(self, monkeypatch, paths, capsys):
        monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
        monkeypatch.setenv("PANEL_PASSWORD_HASH", HASH_LINE)
        paths.config_file.write_text(CONFIG)
        paths.panel_dir.mkdir()
        paths.routes_dir.chmod(0o555)
        paths.panel_dir.chmod(0o555)
        try:
            assert main(["admin"]) == EXIT_CONFIG_ERROR
        finally:
            paths.routes_dir.chmod(0o755)
            paths.panel_dir.chmod(0o755)
        uid = os.getuid()
        assert self.lines(capsys) == [
            f"routes/ is not writable by user {uid}",
            f"panel/ is not writable by user {uid}",
        ]

    @pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
    def test_a_config_folder_that_cannot_be_written_at_all(self, monkeypatch, tmp_path, capsys):
        folder = tmp_path / "config"
        folder.mkdir()
        (folder / "config.yaml").write_text(CONFIG)
        folder.chmod(0o555)
        monkeypatch.setenv("CONFIG_DIR", str(folder))
        monkeypatch.setenv("PANEL_PASSWORD_HASH", HASH_LINE)
        try:
            assert main(["admin"]) == EXIT_CONFIG_ERROR
            lines = self.lines(capsys)
            assert main(["check-config"]) == 0  # it only reads, and says the same
            out = capsys.readouterr().out
        finally:
            folder.chmod(0o755)
        uid = os.getuid()
        assert lines == [
            f"routes/ is not writable by user {uid}",
            f"panel/ is not writable by user {uid}",
        ]
        assert f"admin would refuse to start: routes/ is not writable by user {uid}\n" in out
        assert sorted(p.name for p in folder.iterdir()) == ["config.yaml"]  # nothing was made

    @pytest.mark.parametrize("content", [b"", b"short", b"x" * 40])
    def test_a_damaged_secret_key(self, monkeypatch, paths, capsys, content):
        monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
        monkeypatch.setenv("PANEL_PASSWORD_HASH", HASH_LINE)
        paths.config_file.write_text(CONFIG)
        paths.panel_dir.mkdir()
        paths.secret_key_file.write_bytes(content)
        assert main(["admin"]) == EXIT_CONFIG_ERROR
        assert self.lines(capsys) == [
            "panel/secret.key cannot be read or is not 32 bytes long: delete it and the panel "
            "makes a new one (every session ends)"
        ]
        assert paths.secret_key_file.read_bytes() == content  # never written over

    def test_check_config_says_what_admin_would_refuse(self, monkeypatch, paths, capsys):
        monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
        monkeypatch.setenv("TUNNEL_TOKEN", "x")
        monkeypatch.setenv("PANEL_PASSWORD_HASH", "nope")
        paths.config_file.write_text(f"hosts: [{HOST}]\n")
        before = sorted(p.name for p in paths.config_dir.iterdir())
        assert main(["check-config"]) == 0
        out = capsys.readouterr().out
        assert "admin would refuse to start: panel.host is not set in config.yaml\n" in out
        assert "admin would refuse to start: PANEL_PASSWORD_HASH is not a line of" in out
        assert "nope" not in out.replace("is not", "")
        assert sorted(p.name for p in paths.config_dir.iterdir()) == before  # it only reads

    def test_a_broken_config_is_a_refusal_too(self, monkeypatch, paths, capsys):
        monkeypatch.setenv("CONFIG_DIR", str(paths.config_dir))
        monkeypatch.setenv("PANEL_PASSWORD_HASH", HASH_LINE)
        paths.config_file.write_text(f"hosts: [{HOST}]\npanel:\n  host: {HOST}\n")
        assert main(["admin"]) == EXIT_CONFIG_ERROR
        assert "panel.host: must not be one of hosts:" in capsys.readouterr().err
