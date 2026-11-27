from pathlib import Path

import pytest

from lvmcp import safety


@pytest.fixture
def allowed(tmp_path):
    root = tmp_path / "Projects"
    root.mkdir()
    return [root]


def test_inside_allowed_ok(allowed):
    p = allowed[0] / "test é" / "a.vi"
    assert safety.check_path(str(p), allowed) == p


def test_outside_raises(allowed):
    with pytest.raises(PermissionError):
        safety.check_path("/etc/x.vi", allowed)


def test_dotdot_escape_raises(allowed):
    with pytest.raises(PermissionError):
        safety.check_path(str(allowed[0] / ".." / ".ssh" / "x.vi"), allowed)


def test_backup_created_once(allowed):
    vi = allowed[0] / "a.vi"
    vi.write_bytes(b"orig")
    bak = safety.backup_once(vi)
    assert bak == allowed[0] / "a.bak.vi"
    assert bak.read_bytes() == b"orig"
    vi.write_bytes(b"changed")
    assert safety.backup_once(vi) is None
    assert bak.read_bytes() == b"orig"


def test_backup_missing_file_returns_none(allowed):
    assert safety.backup_once(allowed[0] / "new.vi") is None
    assert not (allowed[0] / "new.bak.vi").exists()


def test_relative_path_raises(allowed):
    with pytest.raises(PermissionError):
        safety.check_path("a.vi", allowed)


def test_non_vi_suffix_raises(allowed):
    with pytest.raises(PermissionError):
        safety.check_path(str(allowed[0] / "client.py"), allowed)


def test_existing_backup_kept_after_restart(allowed, monkeypatch):
    vi = allowed[0] / "a.vi"
    vi.write_bytes(b"edited")
    (allowed[0] / "a.bak.vi").write_bytes(b"orig")
    monkeypatch.setattr(safety, "_backed_up", set())
    assert safety.backup_once(vi) is None
    assert (allowed[0] / "a.bak.vi").read_bytes() == b"orig"


def test_backup_keeps_extension(allowed):
    ctl = allowed[0] / "a.ctl"
    ctl.write_bytes(b"orig")
    assert safety.backup_once(ctl) == allowed[0] / "a.bak.ctl"
