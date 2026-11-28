import os
import socket
from pathlib import Path

import pytest
from Xlib import X

from lvmcp import runner


def test_bridge_pid_finds_listener():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    try:
        assert runner.bridge_pid(s.getsockname()[1]) == os.getpid()
    finally:
        s.close()


def test_title_decodes_utf8():
    class W:
        def get_wm_name(self):
            return "random loop é.vi".encode().decode("latin-1")
    assert runner._title(W()) == "random loop é.vi"


def test_state_for_keymap_column():
    # columns: 0/1 group 1, 2/3 group 2, 4/5 group 1 AltGr (Mod5)
    assert [runner._state(i) for i in range(6)] == [
        0, X.ShiftMask, 1 << 13, X.ShiftMask | 1 << 13, X.Mod5Mask, X.ShiftMask | X.Mod5Mask]


def test_panel_titles():
    ok = runner._is_panel(Path("/a/x.vi"))
    assert all(map(ok, ["x.vi", "x.vi Front Panel", "x.vi Front Panel *", "x.vi on p.lvproj/My Computer"]))
    assert not any(map(ok, ["x.vi Block Diagram", "xx.vi", "x.vi2", "y.vi"]))


class FakeDisplay:
    def __init__(self, codes):
        self.codes = codes

    def keysym_to_keycodes(self, keysym):
        return self.codes.get(keysym, [])

    def close(self):
        pass


def test_untypable_text_refused_before_typing():
    d = FakeDisplay({ord("a"): [(38, 0)]})
    runner._check_typable(d, "aa")
    with pytest.raises(RuntimeError, match="é"):
        runner._check_typable(d, "aé")


def test_conflict(monkeypatch):
    monkeypatch.setattr(runner, "bridge_pid", lambda: 1)
    monkeypatch.setattr(runner, "_display", lambda: FakeDisplay({}))
    monkeypatch.setattr(runner, "_load", lambda pid: {"x.vi": Path("/a/x.vi")})
    monkeypatch.setattr(runner, "_window", lambda d, pid, ok: None)
    assert runner.conflict(Path("/b/x.vi")) is None  # nothing open
    monkeypatch.setattr(runner, "_window", lambda d, pid, ok: object())
    assert runner.conflict(Path("/a/x.vi")) is None  # open from the same path
    assert "close" in runner.conflict(Path("/b/x.vi"))  # same name, other path
    assert "close" in runner.conflict(Path("/b/y.vi"))  # open, but not by this server


def test_conflict_without_bridge_or_display(monkeypatch):
    def boom():
        raise RuntimeError("no bridge")
    monkeypatch.setattr(runner, "bridge_pid", boom)
    assert runner.conflict(Path("/a/x.vi")) is None


def test_start_bridge_when_running_does_nothing(monkeypatch):
    monkeypatch.setattr(runner, "bridge_pid", lambda: 42)
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **k: pytest.fail("must not launch"))
    assert "already running" in runner.start_bridge(Path("/x/Bridge.vi"))


def test_time_waits_counts_closed_server_side_connections():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    port = srv.getsockname()[1]
    cli = socket.create_connection(("127.0.0.1", port))
    conn, _ = srv.accept()
    conn.close()  # server side closes first, like Bridge.vi, so the TIME_WAIT sits on the listening port
    cli.recv(1)
    cli.close()
    srv.close()
    assert runner._time_waits(port) >= 1


def test_start_bridge_refuses_running_bridge_without_listener(monkeypatch):
    def nothing_listens():
        raise RuntimeError("no listener")
    monkeypatch.setattr(runner, "bridge_pid", nothing_listens)
    monkeypatch.setattr(runner, "_display", lambda: FakeDisplay({}))
    monkeypatch.setattr(runner, "_window", lambda d, pid, ok: object() if ok("Bridge.vi") else None)
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *a, **k: pytest.fail("must not launch"))
    with pytest.raises(RuntimeError, match="dialog"):
        runner.start_bridge(Path("/x/Bridge.vi"))


def test_opened_registry_survives_restart_but_not_new_bridge(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "STATE", tmp_path / "opened.json")
    assert runner._load(7) == {}
    runner._save(7, {"x.vi": Path("/a/x.vi")})
    assert runner._load(7) == {"x.vi": Path("/a/x.vi")}  # a new server process sees it
    assert runner._load(8) == {}  # a restarted Bridge (new pid) starts clean
    (tmp_path / "opened.json").write_text("garbage")
    assert runner._load(7) == {}


def test_window_match_with_custom_title():
    ok = runner._is_window(Path("/x/ev.vi"))
    assert ok("My Panel [ev.vi] Front Panel") and ok("ev.vi Front Panel") and not ok("ev2.vi Front Panel")


def test_window_match_for_library_members():
    ok = runner._is_window(Path("/x/la.vi"))
    assert ok("T.lvlib:la.vi Front Panel") and ok("My Lib.lvlib:la.vi") and not ok("T.lvlib:xla.vi Front Panel")


def test_open_retries_the_file_dialog(monkeypatch, tmp_path):
    tries = []
    def dialog(d, pid, anywin, path):
        tries.append(anywin)
        if len(tries) < 3:
            raise RuntimeError("front panel did not appear")
        return "panel"
    monkeypatch.setattr(runner, "_window", lambda d, pid, ok: None if not ok("LabVIEW") else "any")
    monkeypatch.setattr(runner, "_open_dialog", dialog)
    monkeypatch.setattr(runner, "_check_typable", lambda d, t: None)
    monkeypatch.setattr(runner, "_load", lambda pid: {})
    monkeypatch.setattr(runner, "_save", lambda pid, m: None)
    monkeypatch.setattr(runner.time, "sleep", lambda s: None)
    assert runner._open(None, 1, tmp_path / "a.vi") == "panel"
    assert len(tries) == 3
