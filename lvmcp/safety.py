"""Path allow-list and one-time backup before the first write to a VI."""
import shutil
from pathlib import Path

_backed_up: set[Path] = set()


def check_path(path: str, allowed: list[Path]) -> Path:
    p = Path(path).expanduser()
    # LabVIEW gets this path verbatim, so it must be absolute; only VI files may be written
    if not p.is_absolute() or p.suffix not in (".vi", ".vit", ".ctl"):
        raise PermissionError(f"path not allowed: {path} (need an absolute .vi/.vit/.ctl path)")
    p = p.resolve()
    if not any(p.is_relative_to(Path(a).expanduser().resolve()) for a in allowed):
        raise PermissionError(f"path not allowed: {p}")
    return p


def backup_once(path: Path) -> Path | None:
    bak = path.with_name(f"{path.stem}.bak{path.suffix}")
    if path in _backed_up or not path.exists() or bak.exists():  # an older .bak is closer to the original
        return None
    shutil.copy2(path, bak)
    _backed_up.add(path)
    return bak
