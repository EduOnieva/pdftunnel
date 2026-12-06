import json
import logging
import os
import stat
from datetime import UTC, datetime

import pytest

from pdftunnel.panel import actions as module
from pdftunnel.panel.actions import ActionLog


def fixed() -> datetime:
    return datetime(2026, 12, 3, 10, 12, 0, 500000, tzinfo=UTC)


def test_one_json_object_per_line(tmp_path, caplog):
    file = tmp_path / "actions.log"
    log = ActionLog(file, fixed)
    with caplog.at_level(logging.INFO, logger="pdftunnel.panel.actions"):
        log.record("login", "203.0.113.5")
        log.record("update", "203.0.113.5", "price-list-k3f9", "title, listed")
        log.record("login_failed", "2001:db8::1")
    lines = [json.loads(line) for line in file.read_text().splitlines()]
    assert lines[0] == {"time": "2026-12-03T10:12:00Z", "action": "login", "address": "203.0.113.5"}
    assert lines[1] == {
        "time": "2026-12-03T10:12:00Z",
        "action": "update",
        "id": "price-list-k3f9",
        "address": "203.0.113.5",
        "detail": "title, listed",
    }
    assert list(lines[1]) == ["time", "action", "id", "address", "detail"]
    assert stat.S_IMODE(file.stat().st_mode) == 0o644
    # The same lines on stdout, through the logger
    assert [record.getMessage() for record in caplog.records] == file.read_text().splitlines()


def test_latest_is_newest_first(tmp_path):
    log = ActionLog(tmp_path / "actions.log", fixed)
    for number in range(5):
        log.record("login", f"203.0.113.{number}")
    assert [entry["address"] for entry in log.latest(3)] == [
        "203.0.113.4",
        "203.0.113.3",
        "203.0.113.2",
    ]
    assert ActionLog(tmp_path / "none.log").latest() == []


def test_turn_over_at_one_mebibyte(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "MAX_BYTES", 300)
    file = tmp_path / "actions.log"
    log = ActionLog(file, fixed)
    for number in range(12):
        log.record("login", f"address-{number}")
    old = tmp_path / "actions.log.1"
    assert old.exists() and file.stat().st_size < 300 + 80
    assert sorted(p.name for p in tmp_path.iterdir()) == ["actions.log", "actions.log.1"]
    # The page still shows across the two files, newest first
    latest = [entry["address"] for entry in log.latest(200)]
    assert latest[0] == "address-11" and latest == sorted(
        latest, key=lambda a: -int(a.split("-")[1])
    )
    assert len(latest) > len(file.read_text().splitlines())


def test_one_old_file_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "MAX_BYTES", 100)
    log = ActionLog(tmp_path / "actions.log", fixed)
    for number in range(30):
        log.record("login", f"address-{number}")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["actions.log", "actions.log.1"]


def test_a_line_that_is_not_ours_is_left_out(tmp_path):
    file = tmp_path / "actions.log"
    file.write_text('not json\n[1, 2]\n{"action": "login", "address": "a"}\n\xff\n')
    assert ActionLog(file).latest() == [{"action": "login", "address": "a"}]


def test_no_secret_reaches_the_log(tmp_path):
    """Nothing in the call takes a password or a cookie; the line is what was passed."""
    file = tmp_path / "actions.log"
    ActionLog(file, fixed).record("login_failed", "203.0.113.5")
    assert set(json.loads(file.read_text())) == {"time", "action", "address"}


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
def test_a_log_that_cannot_be_written_does_not_fail_the_action(tmp_path, caplog):
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o555)
    try:
        log = ActionLog(folder / "actions.log", fixed)
        with caplog.at_level(logging.WARNING):
            log.record("login", "a")
            log.record("login", "a")
    finally:
        folder.chmod(0o755)
    assert caplog.text.count("Cannot write") == 1
