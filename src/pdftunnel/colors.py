"""The colours of a list page: defaults, the two derived ones, and the WCAG contrast check.

The derived colours are worked out here rather than in the stylesheet, so the page needs no
modern colour function and looks right on old phones.
"""

from dataclasses import dataclass

# The text on the large button is one of these two, whichever reads better on the accent
LIGHT_TEXT = "#FFFFFF"
DARK_TEXT = "#15171C"
MINIMUM_CONTRAST = 4.5
# The dark look's link colour, when only the light accent is given: that accent mixed with white
DARK_INK_WHITE = 0.45

NAMES = ("background", "card", "text", "muted", "border", "accent")
LIGHT_DEFAULTS = {
    "background": "#F4F5F7",
    "card": "#FFFFFF",
    "text": "#15171C",
    "muted": "#5A6170",
    "border": "#E2E5EA",
    "accent": "#C2185B",
}
DARK_DEFAULTS = {
    "background": "#0F1115",
    "card": "#181B22",
    "text": "#F3F4F6",
    "muted": "#A7ADB8",
    "border": "#2B303B",
}
_SHADOWS = {
    "light": ("0 1px 2px rgba(16,24,40,.06)", "0 10px 24px rgba(16,24,40,.1)"),
    "dark": ("none", "0 10px 24px rgba(0,0,0,.45)"),
}


def _channels(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def mix_with_white(color: str, share: float) -> str:
    red, green, blue = (round(c + (255 - c) * share) for c in _channels(color))
    return f"#{red:02X}{green:02X}{blue:02X}"


def _luminance(color: str) -> float:
    def linear(channel: int) -> float:
        value = channel / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(c) for c in _channels(color))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: str, second: str) -> float:
    """The WCAG contrast ratio of two #RRGGBB colours, from 1 to 21."""
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def text_on(accent: str) -> str:
    return max((LIGHT_TEXT, DARK_TEXT), key=lambda text: contrast(text, accent))


@dataclass(frozen=True)
class Look:
    """Every colour of one look (light or dark), the derived ones included."""

    name: str  # "light" or "dark"
    background: str
    card: str
    text: str
    muted: str
    border: str
    accent: str  # the large button
    accent_text: str  # the text on the large button
    ink: str  # links, the focus ring, a card's border under the pointer

    def variables(self) -> str:
        shadow, lift = _SHADOWS[self.name]
        return (
            f":root{{--bg:{self.background};--card:{self.card};--text:{self.text};"
            f"--muted:{self.muted};--border:{self.border};--accent:{self.accent};"
            f"--accent-text:{self.accent_text};--ink:{self.ink};--shadow:{shadow};"
            f"--lift:{lift};color-scheme:{self.name}}}"
        )

    def low_contrast(self) -> list[tuple[str, float]]:
        """The pairs that read badly: (what, ratio) for each one under 4.5."""
        pairs = (
            ("link colour on card", self.ink, self.card),
            ("text on card", self.text, self.card),
            ("text on background", self.text, self.background),
            ("muted on card", self.muted, self.card),
            ("muted on background", self.muted, self.background),
            ("button text on accent", self.accent_text, self.accent),
        )
        return [
            (what, ratio)
            for what, first, second in pairs
            if (ratio := contrast(first, second)) < MINIMUM_CONTRAST
        ]


def looks(light: dict[str, str], dark: dict[str, str]) -> tuple[Look, Look]:
    """The light and the dark look from the colours a page gives (any of NAMES, upper-case
    #RRGGBB), with the defaults filled in."""
    light_colors = {**LIGHT_DEFAULTS, **light}
    light_accent = light_colors["accent"]
    light_look = Look(
        name="light",
        **{name: light_colors[name] for name in NAMES},
        accent_text=text_on(light_accent),
        ink=light_accent,
    )
    dark_colors = {**DARK_DEFAULTS, **dark}
    if "accent" in dark:
        dark_accent = ink = dark["accent"]
    else:
        # The large button keeps the light accent; links get a lighter one that reads on dark
        dark_accent, ink = light_accent, mix_with_white(light_accent, DARK_INK_WHITE)
    dark_look = Look(
        name="dark",
        **{name: dark_colors[name] for name in NAMES if name != "accent"},
        accent=dark_accent,
        accent_text=text_on(dark_accent),
        ink=ink,
    )
    return light_look, dark_look
