from pdftunnel.paths import ConfigPaths


def test_the_layout(tmp_path):
    paths = ConfigPaths(tmp_path)
    assert paths.config_file == tmp_path / "config.yaml"
    assert paths.custom_css == tmp_path / "custom.css"
    assert paths.routes_dir == tmp_path / "routes"
    assert paths.incoming_dir == tmp_path / "routes" / ".incoming"
    assert paths.trash_dir == tmp_path / "routes" / ".trash"
    assert paths.site_dir == tmp_path / "site"
    assert paths.pages_file == tmp_path / "site" / "pages.yaml"
    assert paths.counters_file == tmp_path / "state" / "counters.json"
    assert paths.panel_dir == tmp_path / "panel"
    assert paths.files_dir == tmp_path / "files"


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
