"""Build the class templates in lvmcp/vendor/tpl (and their read twins in lvmcp/vendor/tpl/read) that set_prop, get_prop and
invoke copy. VI Server cannot set a Class Specifier Constant's class or a Property Node's read/write direction, so
this drives LabVIEW's menus with X11 events once per class (dev-time only; needs Tools > Options > VI Server >
"Show VI Scripting functions, properties and methods").

  .venv/bin/python -m tools.templates make WaveformChart 56,128 68    # class menu rows below GObject, final row
  .venv/bin/python -m tools.templates direction write lvmcp/vendor/tpl/WaveformChart.vi
  .venv/bin/python -m tools.templates direction read lvmcp/vendor/tpl/read/RWaveformChart.vi

Menu rows are y offsets in each popup menu (about 15 px per row, first row at 8): GObject's submenu (Control 56,
Node 152, Constant 40), then the class submenus. A new template starts as a copy of lvmcp/vendor/tpl/Chain.vi.
"""
import re
import shutil
import sys
import time

from Xlib import X

from lvmcp import server as s
from tools.lvgui import click, hover, key, newpop, root, win

ROOT_ROWS = [212, 8, 88]  # Select VI Server Class > Generic > GObject
NODES = {"PN": (530, 125), "P2": (590, 224)}  # item positions in the template's block diagram


def _step(menu, y):
    before = _popups()
    hover(menu, 60, y)
    for _ in range(15):
        time.sleep(0.1)
        new = [t for i, t in _popups().items() if i not in before]
        if new:
            return new[0]
    raise SystemExit(f"no submenu at row {y}")


def _popups():
    out = {}
    for t in root.query_tree().children:
        try:  # menus close while we look at them
            if t.get_attributes().map_state == 2:
                out[t.id] = t
        except Exception:
            pass
    return out


def _context_menu(b, x, y):
    for _ in range(3):
        before = _popups()
        click(b, x, y, 3)
        if menu := newpop(before, 1.2):
            return menu[0]
    raise SystemExit("no context menu")


def _diagram(vi):
    s.open(str(vi))
    key(win(vi.name), "e", X.ControlMask)
    time.sleep(1.5)
    return win(vi.name + " Block")


def make(name: str, rows: list[int], final: int) -> None:
    """lvmcp/vendor/tpl/<name>.vi: Chain.vi with its class constant set through the menu path `rows` + `final`."""
    vi = s.TPL / f"{name}.vi"
    s.close(str(vi))
    shutil.copy(s.TPL / "Chain.vi", vi)
    b = _diagram(vi)
    menu = _context_menu(b, 425, 47)
    for y in ROOT_ROWS + rows:
        menu = _step(menu, y)
    hover(menu, 50, final)
    click(menu, 50, final)
    time.sleep(1.2)
    key(b, "b", X.ControlMask)  # remove the wires the class change broke
    s.close(str(vi), "save")
    vi.with_name(f"{name}.bak.vi").unlink(missing_ok=True)


def _reads(vi, node):
    m = re.search(r"Term\[4\][^\n]*isSource: (\d)", s.terms(str(vi), node))
    return bool(m) and m.group(1) == "1"


def direction(mode: str, vi) -> None:
    """Flip the template's Property Nodes PN and P2 to read or write (only those that need it)."""
    s.close(str(vi))
    if "Label" in s.terms(str(vi), "PN"):  # Chain.vi's read-only Label: pick a writable property first
        try:
            s._helper("PropSetup.vi", target=f"{vi}%GObject|PN", names="Visible")
        except RuntimeError:  # diagram classes have no Visible
            s._helper("PropSetup.vi", target=f"{vi}%GObject|PN", names="Position")
    todo = [n for n in NODES if _reads(vi, n) != (mode == "read")]
    if todo:
        b = _diagram(vi)
        for node in todo:
            menu = _context_menu(b, *NODES[node])
            hover(menu, 60, 8)  # "Change All To Read/Write" is the first row
            click(menu, 60, 8)
            time.sleep(1)
        s.close(str(vi), "save")
    vi.with_name(vi.stem + ".bak.vi").unlink(missing_ok=True)


if __name__ == "__main__":
    from pathlib import Path
    if sys.argv[1] == "make":
        make(sys.argv[2], [int(r) for r in sys.argv[3].split(",") if r], int(sys.argv[4]))
    else:
        for p in sys.argv[3:]:
            direction(sys.argv[2], Path(p).resolve())
