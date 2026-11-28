"""Machine-specific settings, from environment variables with defaults that find a standard Linux install.

LVMCP_LABVIEW_DIR  LabVIEW folder (default: the newest /usr/local/natinst/LabVIEW-*-64)
LVMCP_LABVIEW_BIN  LabVIEW executable (default: labview64 on PATH, else /usr/local/bin/labview64)
LVMCP_ROOTS        folders the server may write VIs in, separated by ":" (default: ~/Projects)
LVMCP_CACHE        generated helper VIs and state (default: $XDG_CACHE_HOME/lvmcp or ~/.cache/lvmcp)
"""
import os
import shutil
from pathlib import Path


def _labview_dir() -> Path:
    if env := os.environ.get("LVMCP_LABVIEW_DIR"):
        return Path(env).expanduser()
    found = sorted(Path("/usr/local/natinst").glob("LabVIEW-*-64"))
    return found[-1] if found else Path("/usr/local/natinst/LabVIEW-2026-64")


LABVIEW_DIR = _labview_dir()
LABVIEW_BIN = os.environ.get("LVMCP_LABVIEW_BIN") or shutil.which("labview64") or "/usr/local/bin/labview64"
CACHE = Path(os.environ.get("LVMCP_CACHE") or Path(os.environ.get("XDG_CACHE_HOME") or "~/.cache") / "lvmcp").expanduser()
ROOTS = [Path(p).expanduser() for p in os.environ.get("LVMCP_ROOTS", "~/Projects").split(os.pathsep) if p]
