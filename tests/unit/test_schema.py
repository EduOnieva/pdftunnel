from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from pdftunnel.config.schema import (
    AccessConfig,
    Config,
    Disposition,
    Document,
    Language,
    PanelConfig,
    check_host_name,
    check_https_url,
    normalise_url_path,
    split_panel_host,
)

HOST = "docs.example.com"


def doc(**fields) -> Document:
    return Document(**{"host": HOST, "path": "/a", "file": "a.pdf", **fields})


class TestNormaliseUrlPath:
    def test_root_and_plain_paths(self):
        assert normalise_url_path("/", folder=False) == "/"
        assert normalise_url_path("/a/b", folder=False) == "/a/b"
        assert normalise_url_path("/a/b/", folder=False) == "/a/b"

    def test_folder_gets_trailing_slash(self):
        assert normalise_url_path("/docs", folder=True) == "/docs/"
        assert normalise_url_path("/", folder=True) == "/"

    @pytest.mark.parametrize(
        "raw", ["docs", "/a//b", "/a/../b", "/a/./b", "/a?x=1", "/a#b", "/a\x00"]
    )
    def test_rejects(self, raw):
        with pytest.raises(ValueError):
            normalise_url_path(raw, folder=False)

    @pytest.mark.parametrize(
        "raw", ["/a\tb", "/a\nb", "/a\rb", "/a\n", "/a\x7fb", "/a\x85b", "/\x1b[31mred"]
    )
    def test_no_control_character_at_all(self, raw):
        """The message always said so; 1.x only looked for NUL. A path with a line break in
        it could never be served, and nothing said so."""
        with pytest.raises(ValueError, match="control characters"):
            normalise_url_path(raw, folder=False)

    @pytest.mark.parametrize("raw", ["/a b", "/café", "/a\\b", "/a%41", "/price list (2027)"])
    def test_what_else_an_address_may_hold(self, raw):
        assert normalise_url_path(raw, folder=False) == raw


class TestHostName:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("docs.example.com", "docs.example.com"),
            ("Docs.Example.COM", "docs.example.com"),
            ("localhost", "localhost"),
            ("127.0.0.1", "127.0.0.1"),
            ("xn--caf-dma.example", "xn--caf-dma.example"),
            ("a" * 253, "a" * 253),
            ("docs.example.com.", "docs.example.com"),  # written in full: the same name
            ("Docs.Example.COM.", "docs.example.com"),
        ],
    )
    def test_accepts(self, raw, expected):
        assert check_host_name(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "https://docs.example.com",
            "docs.example.com:8080",
            "docs.example.com/x",
            "*.example.com",
            "docs example.com",
            "docs_example.com",
            "a" * 254,
            "[::1]",
        ],
    )
    def test_rejects(self, raw):
        with pytest.raises(ValueError, match="must be a host name"):
            check_host_name(raw)

    @pytest.mark.parametrize("raw", ["café.example", "\u212aelvin.example", "docs.example.cöm"])
    def test_other_letters_ask_for_the_ascii_form(self, raw):
        # U+212A, the Kelvin sign, lower-cases to an ASCII "k": it must not slip through
        with pytest.raises(ValueError, match=r"ASCII form \(xn--"):
            check_host_name(raw)


class TestPanelHost:
    def test_with_and_without_port(self):
        assert split_panel_host("files.example.com") == ("files.example.com", None)
        assert split_panel_host("localhost:8081") == ("localhost", 8081)
        assert PanelConfig(host="Files.Example.com").host == "files.example.com"
        assert PanelConfig(host="LOCALHOST:8081").host == "localhost:8081"

    @pytest.mark.parametrize("raw", ["localhost:0", "localhost:65536"])
    def test_bad_port(self, raw):
        with pytest.raises(ValidationError, match="port"):
            PanelConfig(host=raw)

    @pytest.mark.parametrize(
        "raw", ["https://files.example.com", "localhost:x", "a:", "files.example.com/panel"]
    )
    def test_bad_name(self, raw):
        with pytest.raises(ValidationError, match="must be a host name"):
            PanelConfig(host=raw)


class TestHttpsUrl:
    @pytest.mark.parametrize(
        "url", ["https://video.example/watch/abc", "https://video.example:8443/x?a=b#c"]
    )
    def test_accepts(self, url):
        assert check_https_url(url) == url

    @pytest.mark.parametrize(
        ("url", "reason"),
        [
            ("http://video.example/x", "must start with https://"),
            ("javascript:alert(1)", "must start with https://"),
            ("HTTPS://video.example/x", "must start with https://"),
            ("https://", "must have a host name"),
            ("https:///x", "must have a host name"),
            ("https://video.example/a b", "white space"),
            ("https://video.example/a\tb", "white space"),
            ("https://video.example/\x00", "white space or control"),
            ("https://" + "a" * 500, "at most 500"),
            ("https://[::1/x", "not a valid address"),
        ],
    )
    def test_rejects(self, url, reason):
        with pytest.raises(ValueError, match=reason):
            check_https_url(url)


class TestDocument:
    def test_file_document_defaults(self):
        document = doc(path="/catalogue/")
        assert document.path == "/catalogue" and not document.is_dir
        assert document.disposition is Disposition.INLINE
        assert not document.listed and document.enabled and not document.access
        assert not document.listing and document.created is None
        assert document.label == "a.pdf"

    def test_folder_document_gets_slash(self):
        document = Document(host=HOST, path="/docs", dir="files")
        assert document.path == "/docs/" and document.is_dir and document.label == "/docs/"

    def test_labels(self):
        assert doc(filename="Nice.pdf").label == "Nice.pdf"
        assert doc(filename="Nice.pdf", title="T").label == "T"

    def test_host_is_lower_cased_and_checked(self):
        assert doc(host="DOCS.example.com").host == HOST
        with pytest.raises(ValidationError, match="host"):
            doc(host="https://docs.example.com")

    def test_needs_exactly_one_target(self):
        with pytest.raises(ValidationError, match="exactly one"):
            Document(host=HOST, path="/")
        with pytest.raises(ValidationError, match="exactly one"):
            doc(dir="files")

    def test_listing_only_for_folders(self):
        with pytest.raises(ValidationError, match="listing"):
            doc(listing=True)

    @pytest.mark.parametrize("path", ["/healthz", "/api", "/api/status", "/_pdftunnel/x"])
    def test_reserved_paths(self, path):
        with pytest.raises(ValidationError, match="reserved"):
            doc(path=path)

    def test_reserved_prefix_is_not_a_substring_match(self):
        assert doc(path="/apiary").path == "/apiary"

    @pytest.mark.parametrize(
        "name",
        ["", " a.pdf", "a/b.pdf", "../a.pdf", "..", ".", ".hidden.pdf", "a\\b.pdf", "a\x00.pdf"],
    )
    def test_bad_file_names(self, name):
        with pytest.raises(ValidationError, match="file"):
            doc(file=name)

    def test_route_yaml_is_not_a_file(self):
        with pytest.raises(ValidationError, match=r"must not be route\.yaml"):
            doc(file="route.yaml")

    @pytest.mark.parametrize("name", ["files", "docs 2027", "my-files"])
    def test_good_dir_names(self, name):
        assert Document(host=HOST, path="/d/", dir=name).dir == name

    @pytest.mark.parametrize("name", ["", "a/b", ".files", "..", "a\nb"])
    def test_bad_dir_names(self, name):
        with pytest.raises(ValidationError, match="dir"):
            Document(host=HOST, path="/d/", dir=name)

    @pytest.mark.parametrize("name", ["", " ", "a/b.pdf", 'a"b', "a\\b", "a\nb"])
    def test_bad_filename(self, name):
        with pytest.raises(ValidationError, match="plain file name"):
            doc(filename=name)

    def test_filename_is_stripped(self):
        assert doc(filename=" Catálogo.pdf ").filename == "Catálogo.pdf"

    def test_title(self):
        assert doc(title="  Price list ").title == "Price list"
        assert doc(title="x" * 120).title == "x" * 120
        for bad in ("", "  ", "x" * 121, "a\nb", "a\u2028b", "a\x85b", "a\x07b"):
            with pytest.raises(ValidationError, match="title"):
                doc(title=bad)

    def test_description(self):
        assert doc(description="Valid until June.").description == "Valid until June."
        assert doc(description="").description is None
        assert doc(description="d" * 200).description == "d" * 200
        for bad in ("d" * 201, "a\nb"):
            with pytest.raises(ValidationError, match="description"):
                doc(description=bad)

    def test_video(self):
        url = "https://video.example/watch/abc"
        assert doc(video=url).video == url
        assert doc(video=" ").video is None
        for bad in ("http://video.example/x", "javascript:alert(1)", "https://"):
            with pytest.raises(ValidationError, match="video"):
                doc(video=bad)

    def test_times(self):
        expected = datetime(2026, 12, 3, 10, 12, tzinfo=UTC)
        assert doc(created="2026-12-03T10:12:00Z").created == expected
        assert doc(created=expected).created == expected
        assert doc(created=datetime(2026, 12, 3, 10, 12)).created == expected  # naive: UTC
        assert doc(created="2026-12-03T11:12:00+01:00").created == expected
        for bad in ("yesterday", 12, True, "2026-02-30"):
            with pytest.raises(ValidationError, match="must be a time"):
                doc(created=bad)

    def test_a_pin_is_a_time_like_created(self):
        expected = datetime(2026, 12, 6, 19, 0, tzinfo=UTC)
        assert doc().pinned is None  # no key: not pinned
        assert doc(pinned="2026-12-06T19:00:00Z").pinned == expected
        assert doc(pinned="2026-12-06T20:00:00+01:00").pinned == expected
        assert doc(pinned=date(2026, 12, 6)).pinned == datetime(2026, 12, 6, tzinfo=UTC)
        for bad in ("soon", True, 3, "2026-02-30"):
            with pytest.raises(ValidationError, match="must be a time"):
                doc(pinned=bad)

    def test_a_day_alone_is_that_day_at_midnight_utc(self):
        """With or without quotes: YAML gives a date for the first and a text for the second."""
        midnight = datetime(2026, 12, 3, tzinfo=UTC)
        assert doc(created=date(2026, 12, 3)).created == midnight
        assert doc(created="2026-12-03").created == midnight
        assert doc(updated=date(2026, 12, 3)).updated == midnight

    @pytest.mark.parametrize("edge", ["0001-01-01T00:00:00+23:00", "9999-12-31T23:59:59-23:00"])
    def test_a_time_at_the_edge_of_the_calendar_is_a_problem_not_a_crash(self, edge):
        """Brought to UTC it leaves the calendar. Python raises OverflowError for that, which
        pydantic would let through: it would end the reading of every document."""
        with pytest.raises(ValidationError, match="outside the calendar"):
            doc(created=edge)
        with pytest.raises(ValidationError, match="outside the calendar"):
            doc(updated=datetime.fromisoformat(edge))

    def test_unknown_key_is_an_error(self):
        with pytest.raises(ValidationError, match="Extra inputs"):
            Document.model_validate({"host": HOST, "path": "/", "file": "a.pdf", "flie": "x"})

    def test_frozen(self):
        with pytest.raises(ValidationError):
            doc().enabled = False  # type: ignore[misc]


class TestAccessConfig:
    def test_not_configured(self):
        assert not AccessConfig().is_configured

    def test_team_name_becomes_domain(self):
        access = AccessConfig(team_domain="MyTeam", audience="x")
        assert access.team_domain == "myteam.cloudflareaccess.com"
        assert access.issuer == "https://myteam.cloudflareaccess.com"
        assert access.certs_url.endswith("/cdn-cgi/access/certs")
        assert access.is_configured

    @pytest.mark.parametrize("raw", ["", "  ", "bad domain", "x/y"])
    def test_rejects(self, raw):
        with pytest.raises(ValidationError):
            AccessConfig(team_domain=raw)


class TestConfig:
    def test_empty(self):
        config = Config()
        assert config.hosts == [] and config.host_set == frozenset()
        assert config.site.language is Language.EN and config.cache.max_age == 300
        panel = config.panel
        assert panel.host is None and panel.language is Language.ES
        assert (panel.upload_max_mb, panel.trash_days, panel.session_days) == (100, 30, 7)

    def test_hosts(self):
        config = Config(hosts=["Docs.Example.com", "catalogue.example.org"])
        assert config.hosts == ["docs.example.com", "catalogue.example.org"]
        assert "docs.example.com" in config.host_set

    def test_a_bad_host_has_its_position(self):
        with pytest.raises(ValidationError) as info:
            Config.model_validate({"hosts": ["docs.example.com", "https://x.example.com"]})
        assert info.value.errors()[0]["loc"] == ("hosts", 1)

    def test_languages(self):
        config = Config.model_validate({"site": {"language": "es"}, "panel": {"language": "en"}})
        assert config.site.language is Language.ES and config.panel.language is Language.EN
        with pytest.raises(ValidationError):
            Config.model_validate({"site": {"language": "fr"}})

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("upload_max_mb", 0),
            ("upload_max_mb", 2001),
            ("trash_days", -1),
            ("trash_days", 366),
            ("session_days", 0),
            ("session_days", 91),
        ],
    )
    def test_panel_bounds(self, key, value):
        with pytest.raises(ValidationError, match=key):
            Config.model_validate({"panel": {key: value}})

    @pytest.mark.parametrize(
        ("key", "value"), [("upload_max_mb", 2000), ("trash_days", 0), ("session_days", 90)]
    )
    def test_panel_edges(self, key, value):
        assert getattr(Config.model_validate({"panel": {key: value}}).panel, key) == value

    def test_a_dot_at_the_end_of_a_name_is_dropped_wherever_a_name_is_written(self):
        config = Config.model_validate(
            {
                "hosts": ["docs.example.com.", "other.example.org"],
                "panel": {"host": "f.example.com."},
            }
        )
        assert config.hosts == ["docs.example.com", "other.example.org"]
        assert config.panel.host == "f.example.com"
        with_port = Config.model_validate({"panel": {"host": "f.example.com.:8443"}})
        assert with_port.panel.host == "f.example.com:8443"
        document = Document(host="docs.example.com.", path="/x", file="a.pdf")
        assert document.host == "docs.example.com"

    @pytest.mark.parametrize(
        "panel_host", ["docs.example.com", "docs.example.com:8443", "docs.example.com."]
    )
    def test_panel_host_must_not_be_public(self, panel_host):
        with pytest.raises(ValidationError, match=r"panel\.host: must not be one of hosts:"):
            Config.model_validate({"hosts": [HOST], "panel": {"host": panel_host}})

    def test_negative_max_age(self):
        with pytest.raises(ValidationError):
            Config.model_validate({"cache": {"max_age": -1}})

    @pytest.mark.parametrize(
        "data", [{"site": {"title": "x"}}, {"routes": []}, {"panel": {"hots": "x"}}]
    )
    def test_unknown_keys(self, data):
        with pytest.raises(ValidationError, match="Extra inputs"):
            Config.model_validate(data)
