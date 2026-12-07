import logging
import os

import pytest

from pdftunnel.config.loader import (
    EXAMPLE_TEXT,
    ConfigError,
    ConfigWatcher,
    SettledFile,
    YamlError,
    dump_config,
    ensure_config_files,
    load_config,
    parse_config_text,
    read_yaml,
)
from pdftunnel.config.schema import Config
from pdftunnel.paths import ConfigPaths
from tests.conftest import replace_keeping_time_and_size, touch_change_time

VALID = """
hosts:
  - docs.example.com
  - catalogue.example.org
site:
  language: es
panel:
  host: files.example.com
"""

V1 = """
routes:
  - path: /
    file: catalogue.pdf
site:
  title: My files
  index: true
"""


def test_example_parses_to_an_empty_config():
    config = parse_config_text(EXAMPLE_TEXT)
    assert config == Config()


def test_valid_text():
    config = parse_config_text(VALID)
    assert config.hosts == ["docs.example.com", "catalogue.example.org"]
    assert config.panel.host == "files.example.com"


def test_empty_text_is_an_empty_config():
    assert parse_config_text("") == Config()


def test_invalid_yaml():
    with pytest.raises(ConfigError, match="not valid YAML"):
        parse_config_text("hosts: [")


# What PyYAML cannot load without raising its own YAMLError, or loads into something no page
# can send. Each was tried: uncaught, one such file stopped every other file from being read
NOT_LOADABLE = [
    "since: 2026-02-30",  # a day that does not exist: a plain ValueError
    "since: 0000-01-01",
    "since: 2026-01-01T00:00:00+99:00",
    "big: " + "9" * 5000,  # more digits than Python turns into a number
    "deep: " + "[" * 3000 + "]" * 3000,  # RecursionError
    "deep: " + "{a: " * 3000 + "1" + "}" * 3000,
    'half: "\\uD800"',  # half a character
    '"\\uDCFF": 1',
    'nested: [b, {c: "x\\uD800y"}]',
]


class TestReadYaml:
    def test_what_loads(self):
        assert read_yaml("a: 1\nb: [x, y]\n") == {"a": 1, "b": ["x", "y"]}
        assert read_yaml("") is None
        assert read_yaml('a: "caf\\u00e9 \\U0001F600"') == {"a": "caf\u00e9 \U0001f600"}  # whole

    @pytest.mark.parametrize("text", ["a: [", *NOT_LOADABLE])
    def test_every_way_to_fail_is_one_error(self, text):
        with pytest.raises(YamlError) as info:
            read_yaml(text)
        assert str(info.value)

    def test_a_list_inside_itself_is_looked_at_once(self):
        data = read_yaml("a: &a [*a, text]")
        assert data["a"][1] == "text" and data["a"][0] is data["a"]


@pytest.mark.parametrize("text", NOT_LOADABLE)
def test_text_that_yaml_cannot_load_is_a_config_error(text):
    with pytest.raises(ConfigError, match="not valid YAML"):
        parse_config_text("hosts: [docs.example.com]\n" + text + "\n")


def test_top_level_must_be_a_mapping():
    with pytest.raises(ConfigError, match="top level must be a mapping"):
        parse_config_text("- a\n- b\n")


def test_errors_carry_their_place():
    with pytest.raises(ConfigError) as info:
        parse_config_text("hosts:\n  - docs.example.com\n  - https://x\npanel:\n  trash_days: -1\n")
    assert info.value.problems == [
        "config.yaml: hosts[1]: must be a host name such as docs.example.com, without scheme, "
        "port or path",
        "config.yaml: panel.trash_days: Input should be greater than or equal to 0",
    ]


def test_a_1x_file_gets_the_way_out():
    with pytest.raises(ConfigError) as info:
        parse_config_text(V1)
    assert info.value.problems == [
        'config.yaml: routes: moved to routes/<id>/route.yaml in 2.0; run "pdftunnel migrate"',
        'config.yaml: site.index: moved to site/pages.yaml in 2.0; run "pdftunnel migrate"',
        'config.yaml: site.title: moved to site/pages.yaml in 2.0; run "pdftunnel migrate"',
    ]


def test_the_1x_example_file_is_refused_too():
    # The 1.x example has `routes:` with every entry commented out
    with pytest.raises(ConfigError, match="routes: moved"):
        parse_config_text("routes:\n  # - path: /\nsite:\n  index: false\n")


def test_moved_keys_and_other_problems_together():
    with pytest.raises(ConfigError) as info:
        parse_config_text("routes: []\nhosts: [nope/x]\n")
    assert len(info.value.problems) == 2


def test_empty_keys_are_ignored():
    config = parse_config_text("hosts:\naccess:\n  team_domain:\n  audience:\npanel:\n  host:\n")
    assert not config.access.is_configured and config.panel.host is None and config.hosts == []


def test_ensure_config_files_writes_the_example_once(tmp_path):
    paths = ConfigPaths(tmp_path)
    assert ensure_config_files(paths)
    assert paths.config_file.read_text() == EXAMPLE_TEXT
    paths.config_file.write_text("hosts: [docs.example.com]\n")
    assert not ensure_config_files(paths)
    assert "docs.example.com" in paths.config_file.read_text()


def test_ensure_config_files_cannot_write(tmp_path, caplog):
    nowhere = ConfigPaths(tmp_path / "nowhere")  # the folder does not exist
    with caplog.at_level(logging.WARNING):
        assert not ensure_config_files(nowhere)
    assert "Cannot write" in caplog.text


def test_load_config_missing_file_is_empty(tmp_path):
    assert load_config(ConfigPaths(tmp_path)) == Config()


def test_load_config_reads_the_file(tmp_path):
    paths = ConfigPaths(tmp_path)
    paths.config_file.write_text(VALID)
    assert len(load_config(paths).hosts) == 2


def test_load_config_unreadable(tmp_path):
    paths = ConfigPaths(tmp_path)
    paths.config_file.mkdir()
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(paths)
    paths.config_file.rmdir()
    paths.config_file.write_bytes(b"hosts: [\xff]\n")
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(paths)


def test_dump_round_trips():
    config = parse_config_text(VALID)
    assert parse_config_text(dump_config(config)) == config


class TestSettledFile:
    def test_a_change_is_taken_at_the_second_check(self, tmp_path):
        file = tmp_path / "f.yaml"
        file.write_text("a")
        settled = SettledFile(file)
        assert not settled.changed()
        _write(file, "bb")
        assert not settled.changed()  # first sight: wait
        assert settled.changed()  # the same again: take it
        assert not settled.changed()

    def test_a_file_still_being_written_is_never_taken(self, tmp_path):
        file = tmp_path / "f.yaml"
        file.write_text("a")
        settled = SettledFile(file)
        for text in ("ab", "abc", "abcd"):
            _write(file, text)
            assert not settled.changed()
        assert settled.changed()

    def test_gone_for_one_check_is_never_read_as_gone(self, tmp_path):
        file = tmp_path / "f.yaml"
        file.write_text("a")
        settled = SettledFile(file)
        file.unlink()
        assert not settled.changed()
        file.write_text("a")
        os.utime(file, ns=(0, settled._in_use[0]))  # type: ignore[index]
        # Back with the time and the size it had, it is still another file: it is read once
        # it has settled, like every change. The check without it was never taken
        assert not settled.changed()
        assert settled.changed()
        assert not settled.changed()

    @pytest.mark.parametrize("in_place", [False, True])
    def test_replaced_by_a_file_of_the_same_time_and_size(self, tmp_path, in_place):
        """`cp -p`, or a prepared file moved into place. The time and the size say nothing;
        the change time, which no tool can set, does."""
        file = tmp_path / "f.yaml"
        file.write_text("one")
        settled = SettledFile(file)
        assert not settled.changed()
        replace_keeping_time_and_size(file, "two", in_place=in_place)
        assert not settled.changed()  # first sight: wait
        assert settled.changed()
        assert not settled.changed()

    def test_a_file_nobody_touched_is_never_taken(self, tmp_path):
        file = tmp_path / "f.yaml"
        file.write_text("one")
        settled = SettledFile(file)
        assert file.read_text() == "one"  # reading it changes nothing a check looks at
        assert not settled.changed() and not settled.changed()

    def test_gone_at_two_checks_is_taken(self, tmp_path):
        file = tmp_path / "f.yaml"
        file.write_text("a")
        settled = SettledFile(file)
        file.unlink()
        assert not settled.changed()
        assert settled.changed()

    def test_a_file_that_arrives(self, tmp_path):
        file = tmp_path / "f.yaml"
        settled = SettledFile(file)
        assert not settled.changed()
        file.write_text("a")
        assert not settled.changed()
        assert settled.changed()


class TestWatcher:
    def test_reloads_at_the_second_check(self, tmp_path):
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text(VALID)
        seen: list[Config] = []
        watcher = ConfigWatcher(paths, load_config(paths), on_change=seen.append)
        assert not watcher.poll()
        _write(paths.config_file, "hosts: [docs.example.com]\n")
        assert not watcher.poll()
        assert watcher.poll()
        assert watcher.config.hosts == ["docs.example.com"] and seen
        assert watcher.last_error is None

    def test_replaced_by_a_file_of_the_same_time_and_size(self, tmp_path):
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text("hosts: [docs.example.com]\n")
        watcher = ConfigWatcher(paths, load_config(paths))
        replace_keeping_time_and_size(paths.config_file, "hosts: [docs.example.org]\n")
        assert not watcher.poll()
        assert watcher.poll()
        assert watcher.config.hosts == ["docs.example.org"]

    @pytest.mark.parametrize("cut", ["", "hosts:\n  - docs.exam", "hosts: [docs"])
    def test_missing_empty_or_cut_at_one_check_changes_nothing(self, tmp_path, cut):
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text(VALID)
        watcher = ConfigWatcher(paths, load_config(paths))
        paths.config_file.unlink()
        assert not watcher.poll()
        _write(paths.config_file, cut)
        assert not watcher.poll()
        _write(paths.config_file, VALID.replace("language: es", "language: en"))
        assert not watcher.poll()
        assert watcher.poll()
        assert len(watcher.config.hosts) == 2 and watcher.last_error is None
        assert watcher.config.site.language.value == "en"

    def test_touched_or_edited_without_a_new_setting_says_nothing(self, tmp_path, caplog):
        """A chmod, a chown or a backup that links the file moves its change time; an edit may
        change a comment only. The file is read again, and nothing is taken or logged."""
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text(VALID)
        seen: list[Config] = []
        watcher = ConfigWatcher(paths, load_config(paths), on_change=seen.append)
        in_use = watcher.config
        with caplog.at_level(logging.INFO):
            touch_change_time(paths.config_file)
            assert not watcher.poll() and not watcher.poll() and not watcher.poll()
            _write(paths.config_file, VALID + "# a comment\n")
            assert not watcher.poll() and not watcher.poll() and not watcher.poll()
        assert watcher.config is in_use and seen == [] and watcher.last_error is None
        assert "reloaded" not in caplog.text

    def test_a_repair_back_to_what_is_in_use_is_said(self, tmp_path, caplog):
        """After a broken edit the log must say that the file is good again, also when the
        repair is the very file that is in use."""
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text(VALID)
        watcher = ConfigWatcher(paths, load_config(paths))
        _write(paths.config_file, "hosts: [https://nope]\n")
        assert not watcher.poll() and not watcher.poll()
        broken = watcher.last_error
        assert broken is not None
        _write(paths.config_file, VALID)
        with caplog.at_level(logging.INFO):
            assert not watcher.poll()
            assert watcher.poll()
        assert watcher.last_error is None and "valid again" in caplog.text

    def test_broken_edit_keeps_the_previous_config(self, tmp_path, caplog):
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text(VALID)
        watcher = ConfigWatcher(paths, load_config(paths))
        _write(paths.config_file, "hosts: [https://nope]\n")
        with caplog.at_level(logging.ERROR):
            assert not watcher.poll()
            assert not watcher.poll()
            assert not watcher.poll()  # same error: not logged again
        assert len(watcher.config.hosts) == 2
        error = watcher.last_error
        assert error is not None and "must be a host name" in error
        assert caplog.text.count("not reloaded") == 1
        _write(paths.config_file, VALID)
        with caplog.at_level(logging.INFO):
            assert not watcher.poll()
            assert watcher.poll()
        assert watcher.last_error is None
        assert "valid again" in caplog.text

    @pytest.mark.parametrize("text", NOT_LOADABLE)
    def test_an_edit_yaml_cannot_load_keeps_the_previous_config(self, tmp_path, caplog, text):
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text(VALID)
        watcher = ConfigWatcher(paths, load_config(paths))
        _write(paths.config_file, VALID + text + "\n")
        with caplog.at_level(logging.ERROR):
            assert not watcher.poll()
            assert not watcher.poll()
        assert len(watcher.config.hosts) == 2
        assert watcher.last_error is not None and "not valid YAML" in watcher.last_error
        assert caplog.text.count("not reloaded") == 1

    def test_deleted_file_is_an_empty_config(self, tmp_path):
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text(VALID)
        watcher = ConfigWatcher(paths, load_config(paths))
        paths.config_file.unlink()
        assert not watcher.poll()
        assert watcher.poll()
        assert watcher.config.hosts == []


def _write(file, text: str) -> None:
    """Write and move the file's time on, so a check sees a change within the same second."""
    before = file.stat().st_mtime_ns if file.exists() else 0
    file.write_text(text)
    stat = file.stat()
    os.utime(file, ns=(stat.st_atime_ns, max(stat.st_mtime_ns, before) + 10**9))


class TestWhatACommandNeedsFromTheFile:
    """`admin` needs panel.host: an edit that takes it away is a broken edit."""

    @staticmethod
    def needs_panel_host(config: Config) -> list[str]:
        return [] if config.panel.host else ["panel.host is not set in config.yaml"]

    def test_an_edit_that_takes_it_away_keeps_the_last_good_one(self, tmp_path, caplog):
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text(VALID)
        watcher = ConfigWatcher(paths, load_config(paths), check=self.needs_panel_host)
        _write(paths.config_file, "hosts: [docs.example.com]\n")
        with caplog.at_level(logging.ERROR):
            assert not watcher.poll()
            assert not watcher.poll()
        assert watcher.config.panel.host == "files.example.com"
        assert watcher.last_error == "panel.host is not set in config.yaml"
        assert "config.yaml not reloaded" in caplog.text

    def test_an_edit_that_keeps_it_is_taken(self, tmp_path):
        paths = ConfigPaths(tmp_path)
        paths.config_file.write_text(VALID)
        watcher = ConfigWatcher(paths, load_config(paths), check=self.needs_panel_host)
        _write(paths.config_file, "hosts: [new.example.com]\npanel:\n  host: files.example.com\n")
        assert not watcher.poll()
        assert watcher.poll() and watcher.config.hosts == ["new.example.com"]
