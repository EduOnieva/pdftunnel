import logging
import os
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from pdftunnel.config.pages import (
    EXAMPLE_PAGES,
    Order,
    Page,
    PageColors,
    SitePages,
    Theme,
    check_blocks,
    is_font_name,
    is_picture_name,
    parts_of,
    read_pages_file,
    readable_parts,
)
from pdftunnel.config.schema import Config, Language
from pdftunnel.paths import ConfigPaths
from pdftunnel.serve import site_picture
from tests.conftest import replace_keeping_time_and_size, touch_change_time

HOST = "docs.example.com"
OTHER = "other.example.org"
CONFIG = Config(hosts=[HOST, OTHER])


@pytest.mark.parametrize(
    ("name", "good"),
    [
        ("round.woff2", True),
        ("Round-Bold.WOFF2", True),
        ("round.woff", False),
        ("round.ttf", False),
        ("round.otf", False),
        ("logo.png", False),
        (".round.woff2", False),
        ("a/round.woff2", False),
        ("../round.woff2", False),
        ("round.woff2\x00", False),
        ("woff2", False),
        ("", False),
    ],
)
def test_font_names(name, good):
    assert is_font_name(name) is good


def test_no_key_of_a_page_takes_a_font():
    link = {"name": "N", "url": "https://s.example", "icon": "round.woff2"}
    for block in (
        {"title": "T", "logo": "round.woff2"},
        {"title": "T", "image": "round.woff2"},
        {"title": "T", "logo": "logo.png", "logo_dark": "round.woff2"},
        {"title": "T", "links": [link]},
    ):
        assert any("must be a picture in site/" in line for line in problems_of(block)), block


class TestWhatIsReadOfABrokenBlock:
    def test_each_part_on_its_own(self):
        parts = readable_parts(
            {
                "title": "x" * 99,
                "theme": "dark",
                "logo": "logo.png",
                "logo_dark": "nope.gif",
                "image": "preview.png",
                "colors": {"accent": "#c2185b"},
                "colors_dark": {"accent": "red"},
                "links": [
                    {"name": "N", "icon": "n.svg", "icon_dark": "../d.svg"},
                    "not a link",
                    {"icon_dark": "d.svg"},
                ],
            }
        )
        assert parts.theme is Theme.DARK
        assert parts.colors is not None and parts.colors.given() == {"accent": "#C2185B"}
        assert parts.colors_dark is None  # the mistake itself: its own line says so
        assert parts.pictures == [
            ("logo", "logo.png"),
            ("image", "preview.png"),
            ("links[0].icon", "n.svg"),
            ("links[2].icon_dark", "d.svg"),
        ]

    def test_nothing_given(self):
        parts = readable_parts({})
        assert parts.theme is Theme.AUTO and parts.pictures == []
        assert parts.colors == PageColors() and parts.colors_dark == PageColors()

    def test_a_working_page_gives_the_same_parts(self):
        block = {"title": "T", "theme": "light", "logo": "logo.png", "colors": {"text": "#000000"}}
        assert parts_of(Page.model_validate(block)) == readable_parts(block)


def problems_of(block: Any, host: str = HOST, config: Config = CONFIG) -> list[str]:
    return check_blocks({host: block}, config).broken.get(host, [])


class TestPage:
    def test_only_the_title_is_required(self):
        page = Page(title="Free guides")
        assert page.theme is Theme.AUTO and page.order is Order.NEWEST
        assert page.listed_by_default and page.search_engines
        assert page.language is None and page.links == [] and page.colors.given() == {}
        with pytest.raises(ValidationError, match="title"):
            Page.model_validate({})

    def test_the_example_is_valid(self):
        data = yaml.safe_load(EXAMPLE_PAGES)
        result = check_blocks(data, Config(hosts=[HOST]))
        assert result.broken == {}
        page = result.pages[HOST]
        assert page.language is Language.EN and page.links[0].label.startswith("Follow")
        assert page.links[1].label == "Example Video"  # default: the name
        assert page.colors.given() == {"accent": "#C2185B"}

    @pytest.mark.parametrize(
        ("block", "problem"),
        [
            ({"title": ""}, "title: must have 1 to 80 characters"),
            ({"title": "x" * 81}, "title: must have 1 to 80 characters"),
            ({"title": "a\nb"}, "title: must be one line"),
            ({"title": "T", "intro": "x" * 301}, "intro: must have 1 to 300"),
            ({"title": "T", "description": "x" * 301}, "description: must have 1 to 300"),
            ({"title": "T", "footer": "x" * 201}, "footer: must have 1 to 200"),
            ({"title": "T", "footer": "a\u2028b"}, "footer: must be one line"),
            ({"title": "T", "language": "fr"}, "language:"),
            ({"title": "T", "theme": "blue"}, "theme:"),
            ({"title": "T", "order": "random"}, "order:"),
            ({"title": "T", "colors": {"accent": "red"}}, "colors.accent: must be a colour"),
            ({"title": "T", "colors": {"accent": "#C2185"}}, "colors.accent: must be a colour"),
            (
                {"title": "T", "colors": {"accent": "#C2185B;}body{"}},
                "colors.accent: must be a colour",
            ),
            ({"title": "T", "colors_dark": {"text": "#GGGGGG"}}, "colors_dark.text: must be"),
            ({"title": "T", "colors": {"link": "#FFFFFF"}}, "colors.link: Extra inputs"),
            ({"title": "T", "logo": "a/logo.png"}, "logo: must be a picture in site/"),
            ({"title": "T", "logo": ".logo.png"}, "logo: must be a picture in site/"),
            ({"title": "T", "logo": "../logo.png"}, "logo: must be a picture in site/"),
            ({"title": "T", "logo": "logo.gif"}, "logo: must be a picture in site/"),
            ({"title": "T", "logo": "pages.yaml"}, "logo: must be a picture in site/"),
            ({"title": "T", "logo_dark": "a/dark.png"}, "logo_dark: must be a picture in site/"),
            ({"title": "T", "logo_dark": "dark.png"}, "logo_dark: needs logo as well"),
            ({"title": "T", "image": "preview.svg"}, "image: must be PNG, JPEG or WebP"),
            ({"title": "T", "image": "preview.SVG"}, "image: must be PNG, JPEG or WebP"),
            (
                {"title": "T", "links": [{"name": "N", "url": "http://social.example/x"}]},
                "links[0].url: must start with https://",
            ),
            (
                {"title": "T", "links": [{"name": "N", "url": "javascript:alert(1)"}]},
                "links[0].url: must start with https://",
            ),
            (
                {"title": "T", "links": [{"name": "x" * 31, "url": "https://s.example"}]},
                "links[0].name: must have 1 to 30",
            ),
            (
                {
                    "title": "T",
                    "links": [{"name": "N", "url": "https://s.example", "text": "x" * 61}],
                },
                "links[0].text: must have 1 to 60",
            ),
            (
                {"title": "T", "links": [{"name": "N", "url": "https://s.example", "icon": "x"}]},
                "links[0].icon: must be a picture",
            ),
            (
                {
                    "title": "T",
                    "links": [{"name": "N", "url": "https://s.example", "icon_dark": "d.svg"}],
                },
                "links[0].icon_dark: needs icon as well",
            ),
            (
                {
                    "title": "T",
                    "links": [
                        {
                            "name": "N",
                            "url": "https://s.example",
                            "icon": "n.svg",
                            "icon_dark": "../d.svg",
                        }
                    ],
                },
                "links[0].icon_dark: must be a picture",
            ),
            (
                {"title": "T", "links": [{"name": "N", "url": "https://s.example"}] * 9},
                "links: List should have at most 8 items",
            ),
            ({"title": "T", "labels": {"video": "x" * 21}}, "labels.video: must have 1 to 20"),
            ({"title": "T", "labels": {"empty": "x" * 121}}, "labels.empty: must have 1 to 120"),
            ({"title": "T", "nope": 1}, "nope: Extra inputs"),
        ],
    )
    def test_each_refusal_with_its_place(self, block, problem):
        lines = problems_of(block)
        assert any(line.startswith(f"site/pages.yaml: {HOST}: {problem}") for line in lines), lines

    def test_colours_are_upper_cased(self):
        page = Page.model_validate({"title": "T", "colors": {"accent": "#c2185b"}})
        assert page.colors.accent == "#C2185B"

    def test_eight_links_are_fine(self):
        links = [{"name": f"N{i}", "url": "https://s.example"} for i in range(8)]
        assert problems_of({"title": "T", "links": links}) == []

    def test_pictures(self):
        page = Page.model_validate(
            {
                "title": "T",
                "logo": "logo.png",
                "links": [{"name": "N", "url": "https://s.example", "icon": "n.svg"}],
            }
        )
        assert page.pictures() == [("logo", "logo.png"), ("links[0].icon", "n.svg")]

    def test_pictures_of_the_dark_look(self):
        link = {"name": "N", "url": "https://s.example", "icon": "n.svg", "icon_dark": "d.svg"}
        page = Page.model_validate(
            {"title": "T", "logo": "logo.png", "logo_dark": "dark.png", "links": [link]}
        )
        assert page.pictures() == [
            ("logo", "logo.png"),
            ("logo_dark", "dark.png"),
            ("links[0].icon", "n.svg"),
            ("links[0].icon_dark", "d.svg"),
        ]

    def test_a_refused_light_picture_is_one_line_not_two(self):
        # The dark one has nothing to add when the light one is the mistake
        lines = problems_of({"title": "T", "logo": "logo.gif", "logo_dark": "dark.png"})
        assert len(lines) == 1 and "logo: must be a picture in site/" in lines[0]

    def test_a_2_0_block_is_a_2_1_block(self):
        link = {"name": "N", "url": "https://s.example", "icon": "n.svg"}
        page = Page.model_validate({"title": "T", "logo": "logo.png", "links": [link]})
        assert page.logo_dark is None and page.links[0].icon_dark is None


@pytest.mark.parametrize(
    ("name", "good"),
    [
        ("logo.png", True),
        ("Logo-2.JPEG", True),
        ("a.webp", True),
        ("x.svg", True),
        ("a" * 96 + ".png", True),
        ("a" * 97 + ".png", False),
        ("logo.gif", False),
        (".logo.png", False),
        ("-logo.png", False),
        ("a/b.png", False),
        ("a b.png", False),
        ("pages.yaml", False),
        ("logo.png\x00", False),
        ("", False),
    ],
)
def test_picture_names(name, good):
    assert is_picture_name(name) is good


class TestBlocks:
    def test_host_names_are_lower_cased(self):
        result = check_blocks({"Docs.Example.COM": {"title": "T"}}, CONFIG)
        assert list(result.pages) == [HOST]

    def test_a_host_name_that_is_not_in_hosts(self):
        assert problems_of({"title": "T"}, host="nope.example.net") == [
            "site/pages.yaml: nope.example.net: not one of hosts: in config.yaml"
        ]

    def test_a_block_that_is_not_a_mapping(self):
        assert problems_of("just text") == [
            f"site/pages.yaml: {HOST}: must be a mapping of the page's settings"
        ]

    def test_a_broken_block_does_not_hide_another_one(self):
        result = check_blocks({HOST: {"title": ""}, OTHER: {"title": "Other"}}, CONFIG)
        assert list(result.pages) == [OTHER] and list(result.broken) == [HOST]

    def test_empty_keys_mean_not_given(self):
        result = check_blocks({HOST: {"title": "T", "intro": None, "colors": None}}, CONFIG)
        assert result.pages[HOST].intro is None


class TestReadFile:
    def test_missing_and_empty(self, tmp_path):
        assert read_pages_file(tmp_path / "none.yaml") == ({}, None)
        (tmp_path / "empty.yaml").write_text("")
        assert read_pages_file(tmp_path / "empty.yaml") == ({}, None)

    def test_whole_file_problems(self, tmp_path):
        bad = tmp_path / "bad.yaml"
        bad.write_text("docs.example.com: [")
        _, problem = read_pages_file(bad)
        assert problem is not None and problem.startswith("site/pages.yaml: not valid YAML:")
        assert "\n" not in problem
        bad.write_text("- a\n")
        assert read_pages_file(bad)[1] == (
            "site/pages.yaml: the top level must be a mapping from host name to page"
        )
        bad.write_bytes(b"\xff\xfe")
        assert str(read_pages_file(bad)[1]).startswith("site/pages.yaml: cannot read")
        folder = tmp_path / "folder.yaml"
        folder.mkdir()
        assert str(read_pages_file(folder)[1]).startswith("site/pages.yaml: cannot read")


# What PyYAML raises no YAMLError for, or loads into something no page can send
NOT_LOADABLE = [
    "since: 2026-02-30",
    "deep: " + "[" * 3000 + "]" * 3000,
    'half: "x\\uD800"',
]


@pytest.mark.parametrize("text", NOT_LOADABLE)
def test_text_yaml_cannot_load_is_a_problem_of_the_whole_file(tmp_path, text):
    bad = tmp_path / "bad.yaml"
    bad.write_text(f"{HOST}:\n  title: T\n{text}\n")
    blocks, problem = read_pages_file(bad)
    assert blocks is None and problem is not None
    assert problem.startswith("site/pages.yaml: not valid YAML:") and "\n" not in problem


def _paths(tmp_path) -> ConfigPaths:
    paths = ConfigPaths(tmp_path)
    paths.site_dir.mkdir()
    return paths


def _write(file, text: str) -> None:
    before = file.stat().st_mtime_ns if file.exists() else 0
    file.write_text(text)
    stat = file.stat()
    os.utime(file, ns=(stat.st_atime_ns, max(stat.st_mtime_ns, before) + 10**9))


GOOD = f"{HOST}:\n  title: Guides\n{OTHER}:\n  title: Other\n"
ONE_BROKEN = f"{HOST}:\n  title: Guides\n  colors: {{accent: red}}\n{OTHER}:\n  title: Other 2\n"


class TestSitePages:
    def test_startup_with_no_folder_or_file(self, tmp_path, caplog):
        paths = ConfigPaths(tmp_path)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        with caplog.at_level(logging.INFO):
            pages.load(CONFIG)
        assert pages.pages == {} and pages.problems() == []
        assert "List pages: 0 working, 0 broken" in caplog.text

    def test_startup_with_a_broken_block(self, tmp_path, caplog):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(ONE_BROKEN)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        with caplog.at_level(logging.INFO):
            pages.load(CONFIG)
        assert list(pages.pages) == [OTHER] and pages.get(HOST) is None
        assert "List pages: 1 working, 1 broken" in caplog.text
        assert (
            f"site/pages.yaml: {HOST}: colors.accent: must be a colour written #RRGGBB"
            in caplog.text
        )

    @pytest.mark.parametrize("text", ["docs.example.com: [", "- a\n"])
    def test_startup_with_a_broken_file(self, tmp_path, caplog, text):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(text)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        with caplog.at_level(logging.INFO):
            pages.load(CONFIG)
        assert pages.pages == {}
        assert "List pages: 0 working, 1 broken" in caplog.text

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
    def test_unreadable_file_at_startup_and_while_running(self, tmp_path, caplog):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(GOOD)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        paths.pages_file.chmod(0)
        try:
            pages.load(CONFIG)
            assert pages.pages == {}
            assert pages.problems()[0].startswith("site/pages.yaml: cannot read")
            paths.pages_file.chmod(0o644)
            _write(paths.pages_file, GOOD)
            pages.poll(CONFIG)
            pages.poll(CONFIG)
            assert len(pages.pages) == 2
            _write(paths.pages_file, GOOD + "# edited\n")
            paths.pages_file.chmod(0)
            pages.poll(CONFIG)
            pages.poll(CONFIG)
            assert len(pages.pages) == 2  # every page stays
        finally:
            paths.pages_file.chmod(0o644)

    def test_replaced_by_a_file_of_the_same_time_and_size(self, tmp_path):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(GOOD)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        replace_keeping_time_and_size(paths.pages_file, GOOD.replace("Guides", "Manual"))
        assert not pages.poll(CONFIG)
        assert pages.poll(CONFIG)
        assert pages.pages[HOST].title == "Manual"

    def test_touched_or_edited_without_a_new_setting_says_nothing(self, tmp_path, caplog):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(ONE_BROKEN)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        in_use, problems = pages.pages, pages.problems()
        caplog.clear()  # what the start said about the broken block
        with caplog.at_level(logging.INFO):
            touch_change_time(paths.pages_file)
            pages.poll(CONFIG)
            pages.poll(CONFIG)
            _write(paths.pages_file, ONE_BROKEN + "# a comment\n")
            pages.poll(CONFIG)
            pages.poll(CONFIG)
        assert pages.pages == in_use and pages.problems() == problems
        assert caplog.text == ""  # not the line "List pages:", not the problem once more

    def test_a_file_that_stays_unreadable_as_yaml_says_it_once(self, tmp_path, caplog):
        paths = _paths(tmp_path)
        paths.pages_file.write_text("docs.example.com: [")
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        with caplog.at_level(logging.INFO):
            pages.load(CONFIG)
            said = caplog.text
            touch_change_time(paths.pages_file)
            pages.poll(CONFIG)
            pages.poll(CONFIG)
        assert "List pages: 0 working, 1 broken" in said and caplog.text == said

    def test_a_broken_edit_keeps_the_last_good_page(self, tmp_path, caplog):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(GOOD)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        _write(paths.pages_file, ONE_BROKEN)
        with caplog.at_level(logging.WARNING):
            assert not pages.poll(CONFIG)
            assert pages.poll(CONFIG)
            pages.recheck(CONFIG)
        assert pages.pages[HOST].title == "Guides"  # the last good one
        assert pages.pages[OTHER].title == "Other 2"  # the new one
        assert caplog.text.count("colors.accent") == 1  # reported once

    def test_a_broken_file_while_running_keeps_every_page(self, tmp_path):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(GOOD)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        _write(paths.pages_file, "docs.example.com: [")
        pages.poll(CONFIG)
        pages.poll(CONFIG)
        assert len(pages.pages) == 2
        assert pages.problems()[0].startswith("site/pages.yaml: not valid YAML")

    @pytest.mark.parametrize("text", NOT_LOADABLE)
    def test_an_edit_yaml_cannot_load_keeps_every_page(self, tmp_path, text):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(GOOD)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        _write(paths.pages_file, GOOD + text + "\n")
        pages.poll(CONFIG)
        assert pages.poll(CONFIG)  # read, and found broken: no error left the poll
        assert len(pages.pages) == 2
        assert pages.problems()[0].startswith("site/pages.yaml: not valid YAML")

    @pytest.mark.parametrize("cut", ["", "docs.example.com:\n  title: Gui", "docs.exam"])
    def test_missing_empty_or_cut_at_one_check_keeps_every_page(self, tmp_path, cut):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(GOOD)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        paths.pages_file.unlink()
        assert not pages.poll(CONFIG)
        _write(paths.pages_file, cut)
        assert not pages.poll(CONFIG)
        assert len(pages.pages) == 2
        _write(paths.pages_file, GOOD + "# done\n")
        assert not pages.poll(CONFIG)
        assert pages.poll(CONFIG)
        assert len(pages.pages) == 2

    @pytest.mark.parametrize("gone", ["missing", "empty"])
    def test_missing_or_empty_at_two_checks_takes_the_pages_away(self, tmp_path, gone):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(GOOD)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        if gone == "missing":
            paths.pages_file.unlink()
        else:
            _write(paths.pages_file, "")
        assert not pages.poll(CONFIG)
        assert pages.poll(CONFIG)
        assert pages.pages == {}

    def test_a_block_taken_out_takes_its_page_away(self, tmp_path):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(GOOD)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        _write(paths.pages_file, f"{HOST}:\n  title: Guides\n")
        pages.poll(CONFIG)
        pages.poll(CONFIG)
        assert list(pages.pages) == [HOST]

    def test_a_file_that_arrives_later(self, tmp_path):
        paths = ConfigPaths(tmp_path)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        paths.site_dir.mkdir()
        paths.pages_file.write_text(GOOD)
        assert not pages.poll(CONFIG)
        assert pages.poll(CONFIG)
        assert len(pages.pages) == 2

    def test_a_host_name_that_leaves_and_comes_back(self, tmp_path):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(GOOD)
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        pages.recheck(Config(hosts=[HOST]))
        assert list(pages.pages) == [HOST]
        assert pages.problems() == [f"site/pages.yaml: {OTHER}: not one of hosts: in config.yaml"]
        pages.recheck(CONFIG)
        assert len(pages.pages) == 2 and pages.problems() == []

    def test_a_picture_the_page_would_leave_out_is_reported_as_missing(self, tmp_path):
        """One check for the page, the report and check-config: a link that leaves site/, or
        that leads to pages.yaml, is a picture that is not there."""
        paths = _paths(tmp_path)
        (tmp_path / "outside.png").write_bytes(b"png")
        (paths.site_dir / "logo.png").symlink_to(tmp_path / "outside.png")
        (paths.site_dir / "preview.png").symlink_to(paths.pages_file)
        (paths.site_dir / "real.png").write_bytes(b"png")
        (paths.site_dir / "icon.png").symlink_to(paths.site_dir / "real.png")
        paths.pages_file.write_text(
            f"{HOST}:\n  title: T\n  logo: logo.png\n  image: preview.png\n"
            "  links:\n    - {name: A, url: 'https://a.example/', icon: icon.png}\n"
        )
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        pages.load(CONFIG)
        assert pages.problems() == [
            f"site/pages.yaml: {HOST}: logo: logo.png is not in site/",
            f"site/pages.yaml: {HOST}: image: preview.png is not in site/",
        ]

    def test_missing_pictures_are_reported_and_the_page_works(self, tmp_path, caplog):
        paths = _paths(tmp_path)
        paths.pages_file.write_text(f"{HOST}:\n  title: T\n  logo: logo.png\n")
        pages = SitePages(paths.pages_file, paths.site_dir, site_picture)
        with caplog.at_level(logging.INFO):
            pages.load(CONFIG)
        assert pages.get(HOST) is not None
        assert f"site/pages.yaml: {HOST}: logo: logo.png is not in site/" in caplog.text
        assert "List pages: 1 working, 0 broken" in caplog.text
