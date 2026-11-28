"""Open, run and close VIs inside the LabVIEW process that serves Bridge.vi, using X11 key events (no screenshots).

Each `labview64 <file>` starts a separate LabVIEW process, so VIs are opened with Ctrl+O in Bridge's own
process instead: then Gateway edits and get_value see the same VI that is on screen.
LabVIEW keeps one VI per name in a process, and Gateway silently uses that VI even for a different path
(a write then saves it over the other file), so `conflict` guards every Gateway call.
shortcut: needs an X display (XWayland is fine) and the stock LabVIEW file dialog; upgrade to a Bridge `run`
verb if LabVIEW runs headless.
"""
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from Xlib import X, display, error, protocol

from lvmcp import config

PORT = 6340
LABVIEW = config.LABVIEW_BIN
DIALOG = "Select a File to Open"
FIELD_X, FIELD_FROM_BOTTOM = 190, 55  # file name field of the LabVIEW file dialog (it stays at the bottom on resize)
ESCAPE, BACKSPACE, RETURN = 0xFF1B, 0xFF08, 0xFF0D

_lock = threading.Lock()  # one dialog at a time: parallel tool calls would interleave keystrokes
# VI name -> path it was opened from, shared by all server processes; tied to Bridge's pid so a restarted
# LabVIEW starts clean
STATE = config.CACHE / "opened.json"


def _load(pid: int) -> dict[str, Path]:
    try:
        data = json.loads(STATE.read_text())
        return {k: Path(v) for k, v in data["paths"].items()} if data["pid"] == pid else {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _save(pid: int, opened: dict[str, Path]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({"pid": pid, "paths": {k: str(v) for k, v in opened.items()}}))


def running() -> bool:
    """Whether a LabVIEW with Bridge listens."""
    try:
        bridge_pid()
        return True
    except RuntimeError:
        return False


def bridge_pid(port: int = PORT) -> int:
    sockets = set()
    for line in Path("/proc/net/tcp").read_text().splitlines()[1:]:
        f = line.split()
        if f[1].endswith(f":{port:04X}") and f[3] == "0A":  # 0A = LISTEN
            sockets.add(f"socket:[{f[9]}]")
    if sockets:
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                if any(os.readlink(f"/proc/{pid}/fd/{fd}") in sockets for fd in os.listdir(f"/proc/{pid}/fd")):
                    return int(pid)
            except OSError:  # processes come and go, others' fds are not readable
                continue
    raise RuntimeError(f"no process listens on port {port}: start Bridge.vi")


def _time_waits(port: int = PORT) -> int:
    """Connections a closed Bridge left behind; LabVIEW cannot listen on the port until they expire (~60 s)."""
    rows = (line.split() for line in Path("/proc/net/tcp").read_text().splitlines()[1:])
    return sum(1 for f in rows if f[1].endswith(f":{port:04X}") and f[3] == "06")  # 06 = TIME_WAIT


def _display() -> display.Display:
    # MCP clients may start servers with a minimal env; LabVIEW started from here needs these too
    os.environ.setdefault("DISPLAY", ":0")
    if "XAUTHORITY" not in os.environ:
        # GNOME keeps the XWayland cookie here
        if auth := sorted(Path(f"/run/user/{os.getuid()}").glob(".mutter-Xwaylandauth.*")):
            os.environ["XAUTHORITY"] = str(auth[-1])
    return display.Display(os.environ["DISPLAY"])


def _title(w) -> str:
    n = w.get_wm_name() or ""
    try:
        return n.encode("latin-1").decode("utf-8")  # Xlib hands UTF-8 titles over as latin-1
    except UnicodeError:
        return n


def _is_window(path: Path):
    # "<name>" while running, "<name> Front Panel", "<name> Block Diagram", maybe " *" or " on <project>"
    # a custom window title shows as "<title> [<name>] ..."; a library member as "<lib>.lvlib:<name> ..."
    member = re.compile(r"^.+\.(lvlib|lvclass|xctl|lvsc):" + re.escape(path.name) + r"( |$)")
    return lambda t: (t == path.name or t.startswith(path.name + " ") or f"[{path.name}]" in t
                      or member.match(t) is not None)


def _is_panel(path: Path):
    is_window = _is_window(path)
    return lambda t: is_window(t) and "Block Diagram" not in t


def _window(d, pid: int, ok):
    atom = d.intern_atom("_NET_WM_PID")
    for top in d.screen().root.query_tree().children:
        try:  # windows can vanish while we walk the tree
            children = top.query_tree().children
        except Exception:
            continue
        for w in children:  # client windows; the same-named top-level frames ignore keys
            try:
                p = w.get_full_property(atom, X.AnyPropertyType)
                if p and pid in (None, p.value[0]) and w.get_attributes().map_state == X.IsViewable and ok(_title(w)):
                    return w
            except Exception:
                pass


def _wait(d, pid: int, ok, what: str, seconds: float = 15, gone: bool = False):
    for _ in range(int(seconds / 0.2)):
        w = _window(d, pid, ok)
        if (w is None) == gone:
            return w
        time.sleep(0.2)
    raise RuntimeError(f"{what} did not {'close' if gone else 'appear'} in {seconds} s")


def _state(column: int) -> int:
    """Key event state for a keymap column: 0/1 group 1, 2/3 group 2, 4/5 group 1 with AltGr (Mod5)."""
    shift = X.ShiftMask if column % 2 else 0
    return shift | {0: 0, 1: 1 << 13, 2: X.Mod5Mask}.get(column // 2, 0)


def _keysym(c: str) -> int:
    return ord(c) if ord(c) < 256 else 0x1000000 + ord(c)


def _check_typable(d, text: str) -> None:
    if bad := sorted({c for c in text if not d.keysym_to_keycodes(_keysym(c))}):
        raise RuntimeError(f"cannot type {''.join(bad)!r} with the current keyboard layout")


def _key(d, w, keysym: int, state: int = 0) -> None:
    code, column = next(iter(d.keysym_to_keycodes(keysym)), (0, 0))
    if not code:
        raise RuntimeError(f"no key for keysym {keysym:#x} in the current keyboard layout")
    for cls in (protocol.event.KeyPress, protocol.event.KeyRelease):
        w.send_event(cls(time=X.CurrentTime, root=d.screen().root, window=w, same_screen=1, child=X.NONE,
                         root_x=0, root_y=0, event_x=10, event_y=10, state=state | _state(column), detail=code),
                     propagate=True)
        d.sync()
        time.sleep(0.02)


def _click(d, w, x: int, y: int) -> None:
    for cls, state in ((protocol.event.ButtonPress, 0), (protocol.event.ButtonRelease, X.Button1Mask)):
        w.send_event(cls(time=X.CurrentTime, root=d.screen().root, window=w, same_screen=1, child=X.NONE,
                         root_x=0, root_y=0, event_x=x, event_y=y, state=state, detail=1), propagate=True)
        d.sync()
        time.sleep(0.05)


def _open(d, pid: int, path: Path):
    """Return the front panel of `path` in Bridge's process, opening it with Ctrl+O if needed."""
    if w := _window(d, pid, _is_panel(path)):
        return w
    _check_typable(d, str(path))
    for attempt in range(3):  # typing into a dialog that is still mapping can drop keys; try again
        # any VI window (found again each time: helper windows close), or the Getting Started window ("LabVIEW")
        anywin = _window(d, pid, lambda t: t == "LabVIEW" or t.endswith((".vi", "Front Panel", "Block Diagram")))
        if anywin is None:
            raise RuntimeError("no Bridge.vi window found to send Ctrl+O to")
        try:
            w = _open_dialog(d, pid, anywin, path)
            break
        except RuntimeError:
            if attempt == 2:
                raise
            time.sleep(1)
            if w := _window(d, pid, _is_panel(path)):  # it opened late
                break
    _save(pid, _load(pid) | {path.name: path})
    return w


def _open_dialog(d, pid: int, anywin, path: Path):
    _key(d, anywin, ord("o"), X.ControlMask)
    dlg = _wait(d, pid, lambda t: t == DIALOG, "file dialog")
    time.sleep(0.3)
    try:
        _click(d, dlg, FIELD_X, dlg.get_geometry().height - FIELD_FROM_BOTTOM)
        _key(d, dlg, ord("a"), X.ControlMask)
        _key(d, dlg, BACKSPACE)
        for c in str(path):
            _key(d, dlg, _keysym(c))
        _key(d, dlg, RETURN)
        return _wait(d, pid, _is_panel(path), f"front panel of {path.name}")
    except Exception:
        for _ in range(3):  # do not leave the dialog blocking LabVIEW
            if not (left := _window(d, pid, lambda t: t == DIALOG)):
                break
            _key(d, left, ESCAPE)
            time.sleep(0.5)
        raise


def conflict(path: Path) -> str | None:
    """Why Gateway must not touch `path`: a VI with its name is open in Bridge's LabVIEW from another path."""
    try:
        pid, d = bridge_pid(), _display()
    except Exception:  # no Bridge or no display: no window can clash
        return None
    try:
        opened = _load(pid)
        if _window(d, pid, _is_window(path)) and opened.get(path.name) != path:
            where = opened.get(path.name, "a path this server did not open")
            return (f"{path.name} is open in LabVIEW from {where}; LabVIEW holds one VI per name, so this call "
                    f"would act on that VI. Close it first (close tool).")
        return None
    finally:
        d.close()


def remember(path: Path) -> None:
    """Record that the VI called path.name in Bridge's LabVIEW is the one at `path`."""
    try:
        pid = bridge_pid()
    except Exception:
        return
    _save(pid, _load(pid) | {path.name: path})


def owner(name: str) -> Path | None:
    """The path this server used for a VI name in Bridge's LabVIEW, if any."""
    try:
        return _load(bridge_pid()).get(name)
    except Exception:
        return None


def open_vi(path: Path) -> str:
    with _lock:
        d = _display()
        try:
            _open(d, bridge_pid(), path)
            return f"opened {path.name}"
        finally:
            d.close()


def run(path: Path, seconds: float) -> str:
    with _lock:
        d = _display()
        try:
            w = _open(d, bridge_pid(), path)
            _key(d, w, ord("r"), X.ControlMask)
            if seconds <= 0:  # wait for the title to change, so a state() right after sees "running"
                running = lambda t: _is_window(path)(t) and "Front Panel" not in t and "Block Diagram" not in t
                for _ in range(20):
                    if _window(d, bridge_pid(), running):
                        break
                    time.sleep(0.1)
                return f"started {path.name} (still running)"
            time.sleep(seconds)
            _key(d, w, ord("."), X.ControlMask)  # Abort; no effect if the VI already finished
            return f"ran {path.name} for {seconds} s"
        finally:
            d.close()


def state(path: Path) -> str:
    """running, idle (front panel open) or closed, from the window title."""
    with _lock:
        d = _display()
        try:
            pid = bridge_pid()
            if _window(d, pid, lambda t: _is_window(path)(t) and "Front Panel" not in t and "Block Diagram" not in t):
                return "running"
            return "idle" if _window(d, pid, _is_panel(path)) else "closed"
        finally:
            d.close()


SAVE_DIALOG = {"save": (57, 97), "discard": (57, 134), "cancel": (57, 168)}  # buttons of the 396x194 dialog


def _click_button(d, w, xy) -> None:
    """Press a dialog button: LabVIEW buttons need the pointer to arrive (motion) before the press."""
    x, y = xy
    w.send_event(protocol.event.MotionNotify(time=X.CurrentTime, root=d.screen().root, window=w, same_screen=1,
                                             child=X.NONE, root_x=0, root_y=0, event_x=x, event_y=y, state=0,
                                             detail=0), propagate=True)
    d.sync()
    time.sleep(0.1)
    _click(d, w, x, y)
    time.sleep(1)


def close(path: Path, unsaved: str = "cancel") -> str:
    with _lock:
        pid, d = bridge_pid(), _display()
        try:
            w = _window(d, pid, _is_panel(path))
            if w is None:
                return f"{path.name} is not open"
            _key(d, w, ord("."), X.ControlMask)  # abort first: a running VI does not close
            time.sleep(0.3)
            # the window is gone before Ctrl+W's KeyRelease arrives: ignore that one BadWindow
            d.set_error_handler(lambda err, *_: None if isinstance(err, error.BadWindow) else print(err))
            _key(d, w, ord("w"), X.ControlMask)  # closing the front panel closes the VI
            try:
                _wait(d, pid, _is_window(path), path.name, seconds=5, gone=True)
            except RuntimeError:
                # "Save changes before closing?" blocks LabVIEW (and Bridge) until answered: answer it
                dialog = _window(d, pid, lambda t: t == "Save changes before closing?")
                if dialog is None:
                    raise RuntimeError(f"{path.name} did not close") from None
                _click_button(d, dialog, SAVE_DIALOG[unsaved])
                if unsaved == "cancel":
                    raise RuntimeError(f"{path.name} has unsaved changes (made by hand or values typed in); "
                                       "close(vi, unsaved='save') keeps them, 'discard' drops them") from None
                _wait(d, pid, _is_window(path), path.name, seconds=5, gone=True)
            return f"closed {path.name}"  # stays in the registry: a subVI copy may still be in memory
        finally:
            d.close()


def start_bridge(vi: Path, seconds: float = 120) -> str:
    """Run Bridge.vi: press Ctrl+R if it is open but idle, else start LabVIEW with it. No-op if the port listens."""
    try:
        return f"Bridge.vi already running (pid {bridge_pid()})"
    except RuntimeError:
        pass
    with _lock:
        d = _display()  # first: it puts DISPLAY/XAUTHORITY into the env LabVIEW inherits
        try:
            if _window(d, None, lambda t: t == vi.name):  # running, yet nothing listens
                raise RuntimeError(f"{vi.name} runs but does not listen: a dialog (e.g. error 60, port in use) "
                                   "is waiting in its LabVIEW window; press Stop there, then call start_bridge again")
            w = _window(d, None, lambda t: t == f"{vi.name} Front Panel")  # open in some LabVIEW, not running
            if w is None:
                proc = subprocess.Popen([LABVIEW, str(vi)], start_new_session=True,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                started = time.time()
                for _ in range(int(seconds / 0.2)):
                    if proc.poll() is not None:
                        raise RuntimeError(f"LabVIEW exited at start (code {proc.returncode})")
                    if w := _window(d, proc.pid, _is_panel(vi)):
                        break
                    # the first LabVIEW on the desktop shows Getting Started and ignores the file argument
                    if time.time() - started > 10 and _window(d, proc.pid, lambda t: t == "LabVIEW"):
                        w = _open(d, proc.pid, vi)
                        break
                    time.sleep(0.2)
                else:
                    raise RuntimeError(f"Bridge.vi front panel did not appear in {seconds} s (a dialog in LabVIEW?)")
            for _ in range(350):  # up to 70 s: running into a TIME_WAIT fails with error 60
                if not _time_waits():
                    break
                time.sleep(0.2)
            for _ in range(15):  # a freshly started LabVIEW ignores keys for a few seconds after the panel shows
                _key(d, w, ord("r"), X.ControlMask)  # no effect once it runs
                for _ in range(10):
                    try:
                        return f"Bridge.vi running (pid {bridge_pid()})"
                    except RuntimeError:
                        time.sleep(0.2)
            raise RuntimeError("Bridge.vi did not start listening; check the LabVIEW window for a dialog")
        finally:
            d.close()
