import importlib
from pathlib import Path

from lvmcp import config


def test_settings_come_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("LVMCP_LABVIEW_DIR", str(tmp_path / "lv"))
    monkeypatch.setenv("LVMCP_LABVIEW_BIN", "/opt/lv/labview64")
    monkeypatch.setenv("LVMCP_ROOTS", f"{tmp_path}/a:{tmp_path}/b")
    monkeypatch.setenv("LVMCP_CACHE", str(tmp_path / "cache"))
    c = importlib.reload(config)
    try:
        assert c.LABVIEW_DIR == tmp_path / "lv" and c.LABVIEW_BIN == "/opt/lv/labview64"
        assert c.ROOTS == [tmp_path / "a", tmp_path / "b"] and c.CACHE == tmp_path / "cache"
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_defaults_use_xdg_cache_and_projects(monkeypatch, tmp_path):
    for v in ("LVMCP_CACHE", "LVMCP_ROOTS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    c = importlib.reload(config)
    try:
        assert c.CACHE == tmp_path / "lvmcp" and c.ROOTS == [Path("~/Projects").expanduser()]
    finally:
        monkeypatch.undo()
        importlib.reload(config)
