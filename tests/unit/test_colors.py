import pytest

from pdftunnel.colors import DARK_TEXT, LIGHT_TEXT, contrast, looks, mix_with_white, text_on

# The variables block of the specification (6.8), for the default colours and theme: auto
SPEC_LIGHT = (
    ":root{--bg:#F4F5F7;--card:#FFFFFF;--text:#15171C;--muted:#5A6170;--border:#E2E5EA;"
    "--accent:#C2185B;--accent-text:#FFFFFF;--ink:#C2185B;--shadow:0 1px 2px rgba(16,24,40,.06);"
    "--lift:0 10px 24px rgba(16,24,40,.1);color-scheme:light}"
)
SPEC_DARK = (
    ":root{--bg:#0F1115;--card:#181B22;--text:#F3F4F6;--muted:#A7ADB8;--border:#2B303B;"
    "--accent:#C2185B;--accent-text:#FFFFFF;--ink:#DD80A5;--shadow:none;"
    "--lift:0 10px 24px rgba(0,0,0,.45);color-scheme:dark}"
)


def test_the_defaults_give_the_specification_block():
    light, dark = looks({}, {})
    assert light.variables() == SPEC_LIGHT
    assert dark.variables() == SPEC_DARK


def test_the_default_accent_mixed_with_white():
    assert mix_with_white("#C2185B", 0.45) == "#DD80A5"
    assert mix_with_white("#000000", 1) == "#FFFFFF"
    assert mix_with_white("#123456", 0) == "#123456"


def test_contrast():
    assert contrast("#FFFFFF", "#000000") == pytest.approx(21)
    assert contrast("#000000", "#FFFFFF") == pytest.approx(21)
    assert contrast("#777777", "#777777") == pytest.approx(1)
    assert contrast("#767676", "#FFFFFF") == pytest.approx(4.54, abs=0.01)


def test_the_button_text_is_the_one_that_reads_better():
    assert text_on("#C2185B") == LIGHT_TEXT
    assert text_on("#FFEB3B") == DARK_TEXT  # a pale accent
    assert text_on("#000000") == LIGHT_TEXT


def test_a_pale_accent():
    light, dark = looks({"accent": "#FFEB3B"}, {})
    assert light.accent_text == DARK_TEXT and light.ink == "#FFEB3B"
    # Dark: the button keeps the light accent and its dark text; links get the mixed colour
    assert dark.accent == "#FFEB3B" and dark.accent_text == DARK_TEXT
    assert dark.ink == mix_with_white("#FFEB3B", 0.45)
    # A pale link colour on a white card reads badly: check-config says so
    assert ("link colour on card", pytest.approx(contrast("#FFEB3B", "#FFFFFF"))) in [
        (what, pytest.approx(ratio)) for what, ratio in light.low_contrast()
    ]


def test_a_dark_accent_of_its_own():
    _, dark = looks({"accent": "#C2185B"}, {"accent": "#F06292"})
    assert dark.accent == dark.ink == "#F06292"
    assert dark.accent_text == text_on("#F06292")


def test_given_colours_replace_the_defaults_one_by_one():
    light, dark = looks({"card": "#FAFAFA"}, {"background": "#000000"})
    assert light.card == "#FAFAFA" and light.background == "#F4F5F7"
    assert dark.background == "#000000" and dark.card == "#181B22"


def test_the_defaults_read_well():
    light, dark = looks({}, {})
    assert light.low_contrast() == [] and dark.low_contrast() == []


def test_every_pair_is_checked():
    same = "#777777"
    light, _ = looks(dict.fromkeys(("background", "card", "text", "muted", "accent"), same), {})
    names = {what for what, _ in light.low_contrast()}
    assert names == {
        "link colour on card",
        "text on card",
        "text on background",
        "muted on card",
        "muted on background",
        "button text on accent",  # white on #777777 is 4.48
    }
