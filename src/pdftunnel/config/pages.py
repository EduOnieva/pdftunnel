"""`site/pages.yaml`: the list pages, one block per host name.

This file never stops the documents. Each block is checked on its own, so one host name's
mistake never hides another one's page; a broken block or a broken file is reported and the
last good pages stay. With no file, no host name has a list page.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from pdftunnel.config.loader import (
    SettledFile,
    YamlError,
    format_validation_errors,
    read_yaml,
    without_empty_values,
)
from pdftunnel.config.schema import Config, Language, check_https_url, check_one_line

log = logging.getLogger(__name__)

SOURCE = "site/pages.yaml"
PICTURE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
PICTURE_ENDINGS = (".svg", ".png", ".jpg", ".jpeg", ".webp")
# For the owner's stylesheet only: no key of pages.yaml takes a font
FONT_ENDINGS = (".woff2",)
_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
MAX_LINKS = 8


EXAMPLE_PAGES = """\
# site/pages.yaml: the list pages. One block per host name that gets a page at /; a host name
# without a block has none. The host name must be one of hosts: in config.yaml. Give each host
# name once: with the same name twice, YAML keeps the last block and says nothing.
# Every text is plain text on one line: no HTML, no Markdown. Re-read while running.
docs.example.com:
  title: Free guides                 # the heading and the browser tab. The only required key
  intro: Download them, keep them on your phone and share them.   # under the title. Up to 300
  description: Free guides in PDF.   # for search engines and link previews. Default: intro
  language: en                       # en | es. Default: site.language of config.yaml
  logo: logo.png                     # a picture in site/: above the title, and the tab's icon
  logo_dark: logo-dark.png           # the logo above the title in the dark look. Default: logo
  image: preview.png                 # a picture in site/ for link previews: PNG, JPEG or WebP
  theme: auto                        # auto (follows the device) | light | dark
  colors:                            # any of: accent, background, card, text, muted, border
    accent: "#C2185B"                # written #RRGGBB, in quotes
  colors_dark:                       # the same names, for the dark look
    accent: "#F06292"
  links:                             # up to 8, shown in this order; the first is the big button
    - name: Example Social           # its name in the footer. Up to 30 characters
      url: https://social.example/someone   # starts with https://
      text: Follow me on Example Social     # the button's text. Default: the name
      icon: social.svg               # a picture in site/, shown as it is
      icon_dark: social-dark.svg     # the icon in the dark look. Default: icon
    - name: Example Video
      url: https://video.example/@someone
  labels:                            # the page's two fixed texts. Default: by language
    video: Video                     # the link to a document's video
    empty: Nothing published yet.    # shown when no document is on the page
  order: newest                      # newest | oldest | title
  listed_by_default: true            # the panel's tick "On the list page" starts ticked
  search_engines: true               # false: the page asks search engines not to index it
  footer: "(c) Example"              # one small line at the bottom
"""


def is_picture_name(name: str) -> bool:
    """One plain file name with a picture's ending: never a path, never a dotfile."""
    return bool(PICTURE_NAME.fullmatch(name)) and name.lower().endswith(PICTURE_ENDINGS)


def is_font_name(name: str) -> bool:
    """One plain file name with a font's ending, under the rule of a picture's name."""
    return bool(PICTURE_NAME.fullmatch(name)) and name.lower().endswith(FONT_ENDINGS)


def _picture(value: str) -> str:
    if not is_picture_name(value):
        raise ValueError(
            "must be a picture in site/: a plain file name ending in .svg, .png, .jpg, .jpeg "
            "or .webp"
        )
    return value


def _color(value: str) -> str:
    # Six hex digits and nothing else: that is what makes the values safe in a <style> block
    if not _COLOR.fullmatch(value):
        raise ValueError("must be a colour written #RRGGBB")
    return value.upper()


def _line(longest: int) -> AfterValidator:
    return AfterValidator(lambda value: check_one_line(value, longest=longest))


def _needs_light(value: str | None, info: ValidationInfo, light: str) -> str | None:
    # The light picture is the fallback, so a dark one alone has nothing to fall back to. When
    # the light one is itself refused it is not in `info.data`, and that line says enough
    if value is not None and light in info.data and info.data[light] is None:
        raise ValueError(f"needs {light} as well")
    return value


Picture = Annotated[str, AfterValidator(_picture)]
Color = Annotated[str, AfterValidator(_color)]


class Theme(StrEnum):
    AUTO = "auto"  # follows the device
    LIGHT = "light"
    DARK = "dark"


class Order(StrEnum):
    NEWEST = "newest"
    OLDEST = "oldest"
    TITLE = "title"


class PageColors(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    accent: Color | None = None
    background: Color | None = None
    card: Color | None = None
    text: Color | None = None
    muted: Color | None = None
    border: Color | None = None

    def given(self) -> dict[str, str]:
        return {name: value for name, value in self.model_dump().items() if value is not None}


class PageLink(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Annotated[str, _line(30)]
    url: Annotated[str, AfterValidator(check_https_url)]
    text: Annotated[str, _line(60)] | None = None
    icon: Picture | None = None
    icon_dark: Picture | None = None  # in the dark look; `icon` is the fallback

    @field_validator("icon_dark")
    @classmethod
    def dark_icon_has_a_fallback(cls, value: str | None, info: ValidationInfo) -> str | None:
        return _needs_light(value, info, "icon")

    @property
    def label(self) -> str:
        return self.text or self.name


class PageLabels(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    video: Annotated[str, _line(20)] | None = None
    empty: Annotated[str, _line(120)] | None = None


class Page(BaseModel):
    """One host name's list page."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: Annotated[str, _line(80)]
    intro: Annotated[str, _line(300)] | None = None
    description: Annotated[str, _line(300)] | None = None
    language: Language | None = None  # default: site.language
    logo: Picture | None = None
    logo_dark: Picture | None = None  # in the dark look; `logo` is the fallback
    image: Picture | None = None
    theme: Theme = Theme.AUTO
    colors: PageColors = Field(default_factory=PageColors)
    colors_dark: PageColors = Field(default_factory=PageColors)
    links: list[PageLink] = Field(default_factory=list, max_length=MAX_LINKS)
    labels: PageLabels = Field(default_factory=PageLabels)
    order: Order = Order.NEWEST
    listed_by_default: bool = True
    search_engines: bool = True
    footer: Annotated[str, _line(200)] | None = None

    @field_validator("logo_dark")
    @classmethod
    def dark_logo_has_a_fallback(cls, value: str | None, info: ValidationInfo) -> str | None:
        return _needs_light(value, info, "logo")

    @model_validator(mode="after")
    def previews_read_no_svg(self) -> Self:
        # The sites that draw link previews do not read SVG
        if self.image is not None and self.image.lower().endswith(".svg"):
            raise ValueError("image: must be PNG, JPEG or WebP, not SVG")
        return self

    def pictures(self) -> list[tuple[str, str]]:
        """Every picture the page names: (place, name)."""
        named = [("logo", self.logo), ("logo_dark", self.logo_dark), ("image", self.image)]
        for i, link in enumerate(self.links):
            named += [(f"links[{i}].icon", link.icon), (f"links[{i}].icon_dark", link.icon_dark)]
        return [(place, name) for place, name in named if name is not None]


@dataclass(frozen=True)
class PageParts:
    """What `check-config` warns about: the colours, the theme that says which looks are ever
    shown, and the pictures. Of a working page, or what can still be read of a broken block."""

    colors: PageColors | None  # None: not readable, so nothing is said about any look
    colors_dark: PageColors | None  # None: nothing is said about the dark look
    theme: Theme
    pictures: list[tuple[str, str]]  # (place, name)


def parts_of(page: Page) -> PageParts:
    return PageParts(page.colors, page.colors_dark, page.theme, page.pictures())


def _colors_of(value: Any) -> PageColors | None:
    try:
        return PageColors.model_validate(value if value is not None else {})
    except ValidationError:
        return None


def readable_parts(block: dict[Any, Any]) -> PageParts:
    """The parts of a block that is broken for another reason, each read on its own. A part
    that is itself the mistake is left out: its own line already says so."""
    try:
        theme = Theme(block.get("theme") or Theme.AUTO)
    except ValueError:
        theme = Theme.AUTO
    named: list[tuple[str, Any]] = [(key, block.get(key)) for key in ("logo", "logo_dark", "image")]
    links = block.get("links")
    for i, link in enumerate(links if isinstance(links, list) else []):
        if isinstance(link, dict):
            named += [(f"links[{i}].{key}", link.get(key)) for key in ("icon", "icon_dark")]
    pictures = [
        (place, name) for place, name in named if isinstance(name, str) and is_picture_name(name)
    ]
    return PageParts(
        _colors_of(block.get("colors")), _colors_of(block.get("colors_dark")), theme, pictures
    )


@dataclass(frozen=True)
class PagesResult:
    """What one reading of the file gave, checked against one configuration."""

    pages: dict[str, Page] = field(default_factory=dict)
    broken: dict[str, list[str]] = field(default_factory=dict)  # host name -> problems
    file_problem: str | None = None  # the whole file: not YAML, not a mapping, unreadable


def read_pages_file(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """The file's blocks as YAML gives them, or the problem with the whole file. A file that is
    missing or empty has no blocks."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, None
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else exc
        return None, f"{SOURCE}: cannot read: {reason}"
    try:
        data: Any = read_yaml(text)
    except YamlError as exc:
        return None, f"{SOURCE}: not valid YAML: {' '.join(str(exc).split())}"
    if data is None:
        return {}, None
    if not isinstance(data, dict):
        return None, f"{SOURCE}: the top level must be a mapping from host name to page"
    return data, None


def check_blocks(blocks: dict[Any, Any], config: Config) -> PagesResult:
    """Each block on its own: a page, or the problems that keep it from being one."""
    pages: dict[str, Page] = {}
    broken: dict[str, list[str]] = {}
    for key, block in blocks.items():
        host = str(key).lower()
        prefix = f"{SOURCE}: {host}"
        if host not in config.host_set:
            broken[host] = [f"{prefix}: not one of hosts: in config.yaml"]
        elif not isinstance(block, dict):
            broken[host] = [f"{prefix}: must be a mapping of the page's settings"]
        else:
            try:
                pages[host] = Page.model_validate(without_empty_values(block))
            except ValidationError as exc:
                broken[host] = [f"{prefix}: {p}" for p in format_validation_errors(exc)]
    return PagesResult(pages, broken)


# Finds a named picture in a site/ folder, or nothing: `site_picture` of serve/routes.py, the
# one check that the page, this report and `check-config` share. It comes in as a parameter
# because that module reads the picture names from this one
PictureFinder = Callable[[Path, str], Path | None]


def missing_pictures(pages: dict[str, Page], site_dir: Path, find: PictureFinder) -> list[str]:
    """One line per named picture that is not in site/. The page still works without it. A link
    that leaves site/ is not there: the page would leave it out too."""
    lines: list[str] = []
    for host, page in pages.items():
        lines += missing_among(host, page.pictures(), site_dir, find)
    return lines


def missing_among(
    host: str, pictures: list[tuple[str, str]], site_dir: Path, find: PictureFinder
) -> list[str]:
    """The lines for one host name's pictures, each (place, name)."""
    return [
        f"{SOURCE}: {host}: {place}: {name} is not in site/"
        for place, name in pictures
        if find(site_dir, name) is None
    ]


class SitePages:
    """The list pages in use. A changed file is read once it has settled; a broken block keeps
    its host name's last good page, a broken file keeps every page."""

    def __init__(self, pages_file: Path, site_dir: Path, find_picture: PictureFinder) -> None:
        self._path = pages_file
        self._site_dir = site_dir
        self._find_picture = find_picture
        self._file = SettledFile(pages_file)
        self._blocks: dict[str, Any] = {}
        self._pages: dict[str, Page] = {}
        self._broken: dict[str, list[str]] = {}
        self._file_problem: str | None = None
        self._reported: set[str] = set()

    @property
    def pages(self) -> dict[str, Page]:
        return dict(self._pages)

    def get(self, host: str) -> Page | None:
        return self._pages.get(host)

    def problems(self) -> list[str]:
        lines = [self._file_problem] if self._file_problem else []
        for host in sorted(self._broken):
            lines += self._broken[host]
        return lines + missing_pictures(self._pages, self._site_dir, self._find_picture)

    def load(self, config: Config) -> None:
        """At startup: read at once. A broken block or file means no page for it."""
        blocks, problem = read_pages_file(self._path)
        self._blocks = blocks if blocks is not None else {}
        self._file_problem = problem
        self._apply(config, keep=False)

    def poll(self, config: Config) -> bool:
        """Re-read the file once a change has settled. Returns whether it was read."""
        if not self._file.changed():
            return False
        blocks, problem = read_pages_file(self._path)
        if problem == self._file_problem and (blocks is None or blocks == self._blocks):
            return True  # touched, not changed (a chmod, a chown): nothing to take or to say
        self._file_problem = problem
        if blocks is not None:
            self._blocks = blocks
        self._apply(config, keep=True)
        return True

    def recheck(self, config: Config) -> None:
        """`hosts:` changed: check the blocks again, without reading the file."""
        self._apply(config, keep=True)

    def _apply(self, config: Config, *, keep: bool) -> None:
        result = check_blocks(self._blocks, config)
        pages = dict(result.pages)
        if keep:
            # A block that is now broken keeps its last good page, unless its host name left
            for host in result.broken:
                if host in self._pages and host in config.host_set:
                    pages[host] = self._pages[host]
        self._pages = pages
        self._broken = result.broken
        self._report()

    def _report(self) -> None:
        current = set(self.problems())
        for line in sorted(current - self._reported):
            log.warning("%s", line)
        self._reported = current
        broken = len(self._broken) + (1 if self._file_problem else 0)
        log.info("List pages: %d working, %d broken", len(self._pages), broken)
