"""The small scripts under scripts/ that a workflow trusts with a decision."""

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "only-patch-updates.sh"


def entry(name: str, kind: str | None) -> str:
    lines = [f"- dependency-name: {name}", "  dependency-version: 1.2.4"]
    if kind is not None:
        lines.append(f"  update-type: version-update:semver-{kind}")
    return "\n".join(lines)


def message(*entries: str) -> str:
    """A commit message as Dependabot writes it: a text, then the list of what it updates."""
    listed = "\n".join(entries)
    return (
        "build(deps): Bump pyyaml from 1.2.3 to 1.2.4\n\nBumps pyyaml.\n\n---\n"
        f"updated-dependencies:\n{listed}\n...\n\nSigned-off-by: dependabot[bot]\n"
    )


def run(text: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(SCRIPT)], input=text, capture_output=True, text=True, check=False)


def test_one_patch_update():
    result = run(message(entry("pyyaml", "patch")))
    assert result.returncode == 0 and "1 package(s), every one a patch update" in result.stdout


def test_several_patch_updates():
    result = run(message(entry("pyyaml", "patch"), entry("pydantic", "patch")))
    assert result.returncode == 0 and "2 package(s)" in result.stdout


@pytest.mark.parametrize("kind", ["minor", "major"])
def test_one_bigger_update_among_patches_is_a_no(kind):
    result = run(message(entry("pyyaml", "patch"), entry("fastapi", kind), entry("ruff", "patch")))
    assert result.returncode == 1 and f"semver-{kind}" in result.stderr


@pytest.mark.parametrize(
    "text",
    [
        "",
        "build(deps): Bump pyyaml\n",  # no list at all
        message(entry("pyyaml", None)),  # the list does not say what kind
        message(entry("pyyaml", "patch"), entry("fastapi", None)),
        message(entry("pyyaml", "patch")).replace("semver-patch", "semver-patch-ish"),
        message(entry("pyyaml", "patch")).replace("semver-patch", "semver-patch  # semver-major"),
        # A text that only looks like the list: the words in a sentence, or indented otherwise
        "Bumps pyyaml. update-type: version-update:semver-patch\n",
        "updated-dependencies:\n    - dependency-name: x\n      update-type: "
        "version-update:semver-patch\n",
    ],
)
def test_whatever_is_unclear_is_a_no(text):
    result = run(text)
    assert result.returncode == 1 and result.stderr.startswith("not a patch update")


def test_a_real_message_of_a_mixed_group_is_a_no():
    text = message(
        entry("fastapi", "minor"),
        entry("pydantic", "patch"),
        entry("pyyaml", "patch"),
        entry("ruff", "patch"),
        entry("types-pyyaml", "patch"),
    )
    assert run(text).returncode == 1
