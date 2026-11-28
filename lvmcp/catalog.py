"""What LabVIEW offers, searchable by name: palette objects (style codes) and every VI/control in the libraries.

On Linux the .llb libraries are plain folders, so a directory walk sees their VIs too.
"""
import functools
import json
import os
from pathlib import Path

from lvmcp import config

LABVIEW = config.LABVIEW_DIR
LIBS = {"vi.lib": "vi", "instr.lib": "vi", "user.lib": "vi", "examples": "example"}
EXTS = (".vi", ".vim", ".ctl")
STYLES = json.loads(Path(__file__).with_name("style_codes.json").read_text())  # palette name -> style code
_probe = Path(__file__).with_name("placeable.json")  # written by tools/probe_palette.py: name -> True or error
PLACEABLE = json.loads(_probe.read_text()) if _probe.exists() else {}


@functools.cache
def _index(root: Path) -> tuple:
    entries = [(name, "palette", f"any:{code}") for name, code in STYLES.items()]
    for lib, kind in LIBS.items():
        for dirpath, _, files in os.walk(root / lib):
            entries += [(f, kind, os.path.join(dirpath, f)) for f in files if f.lower().endswith(EXTS)]
    return tuple(entries)


@functools.cache
def _haystack(root: Path) -> tuple:
    """Per entry: name + path below the LabVIEW folder, lowercased (the install prefix would match everything)."""
    prefix = str(root) + os.sep
    return tuple((n + " " + r.removeprefix(prefix)).lower() for n, _, r in _index(root))


def search(query: str, limit: int = 30, root: Path = LABVIEW) -> list[tuple[str, str, str]]:
    """Entries whose name (or library path) contains every word of `query`, best matches first."""
    q = query.lower().strip()
    words = q.split()
    if not words:
        return []
    hits = [e for e, hay in zip(_index(root), _haystack(root)) if all(w in hay for w in words)]
    bad = {n: why for n, why in PLACEABLE.items() if why is not True}
    hits = [(n, f"palette (cannot be placed: {bad[n]})", r) if k == "palette" and n in bad else (n, k, r)
            for n, k, r in hits]

    def rank(e):
        name = e[0].lower()
        stem = os.path.splitext(name)[0]
        return (e[1].startswith("palette ("), 0 if q in (name, stem) else 1 if name.startswith(q) else 2 if q in name
                else 3, ("palette", "vi", "example").index(e[1].split(" ")[0]), "obsolete" in name, len(name))
    return sorted(hits, key=rank)[:limit]


def resolve_vi(name: str, root: Path = LABVIEW) -> Path | None:
    """The library VI/control called `name` (extension optional); ValueError if the name is ambiguous."""
    n = name.lower()
    found = [e[2] for e in _index(root) if e[1] == "vi" and n in (e[0].lower(), os.path.splitext(e[0])[0].lower())]
    if len(found) > 1:
        raise ValueError(f"{len(found)} library VIs are called {name!r}; pass the full path: " + "; ".join(found[:10]))
    return Path(found[0]) if found else None
