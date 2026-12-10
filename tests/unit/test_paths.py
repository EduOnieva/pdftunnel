from pdftunnel.paths import ConfigPaths


def test_the_layout(tmp_path):
    paths = ConfigPaths(tmp_path)
    assert paths.config_file == tmp_path / "config.yaml"
    assert paths.custom_css == tmp_path / "custom.css"
    assert paths.site_custom_css == tmp_path / "site" / "custom.css"
    assert paths.routes_dir == tmp_path / "routes"
    assert paths.incoming_dir == tmp_path / "routes" / ".incoming"
    assert paths.trash_dir == tmp_path / "routes" / ".trash"
    assert paths.site_dir == tmp_path / "site"
    assert paths.pages_file == tmp_path / "site" / "pages.yaml"
    assert paths.counters_file == tmp_path / "state" / "counters.json"
    assert paths.panel_dir == tmp_path / "panel"
    assert paths.files_dir == tmp_path / "files"


def test_the_stylesheet_is_custom_css_or_else_the_one_in_site(tmp_path):
    paths = ConfigPaths(tmp_path)
    assert paths.stylesheet() is None  # neither, and no site/ folder either
    paths.site_dir.mkdir()
    assert paths.stylesheet() is None
    paths.site_custom_css.write_text("h1{}")
    assert paths.stylesheet() == paths.site_custom_css
    paths.custom_css.write_text("h1{}")  # the 2.0 place comes first: a 2.0 folder is unchanged
    assert paths.stylesheet() == paths.custom_css
    paths.custom_css.unlink()
    assert paths.stylesheet() == paths.site_custom_css  # looked at again each time


def test_a_folder_called_custom_css_is_no_stylesheet(tmp_path):
    """Docker makes a missing host path of a mount as a folder."""
    paths = ConfigPaths(tmp_path)
    paths.custom_css.mkdir()
    paths.site_dir.mkdir()
    assert paths.stylesheet() is None
    paths.site_custom_css.write_text("h1{}")
    assert paths.stylesheet() == paths.site_custom_css


def test_ensure_creates_only_what_it_is_given(tmp_path):
    paths = ConfigPaths(tmp_path / "config")
    assert paths.ensure(paths.state_dir) == []
    assert sorted(p.name for p in paths.config_dir.iterdir()) == ["state"]


def test_ensure_returns_problems_instead_of_raising(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    paths = ConfigPaths(blocker / "config")
    problems = paths.ensure(paths.state_dir)
    assert len(problems) == 1 and problems[0].startswith("cannot create")
