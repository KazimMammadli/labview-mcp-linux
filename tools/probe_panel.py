"""Place every Controls-palette object on a front panel once (palette styles and the Silver / NXG .ctl files in
vi.lib) and record which work; writes lvmcp/panel_placeable.json. Needs Bridge.vi. Resumable.
Run: .venv/bin/python -m tools.probe_panel"""
import json
import re
from pathlib import Path

from lvmcp import server as s
from lvmcp.catalog import LABVIEW, STYLES

OUT = Path(s.__file__).with_name("panel_placeable.json")
SCRATCH = s.config.CACHE / "panel_probe"
CTL_DIRS = ("silver_ctls", "NXG_controls")


def targets() -> dict[str, str]:
    """name -> place type."""
    out = {n: f"any:{c}" for n, c in STYLES.items() if re.search(r"\((modern|silver|system|classic|NXG Style)\)", n)}
    for d in CTL_DIRS:
        out |= {str(p.relative_to(LABVIEW)): str(p) for p in sorted((LABVIEW / "vi.lib" / d).rglob("*.ctl"))}
    return out


if __name__ == "__main__":
    SCRATCH.mkdir(parents=True, exist_ok=True)
    result = json.loads(OUT.read_text()) if OUT.exists() else {}
    todo = {n: t for n, t in targets().items() if n not in result}
    for i, (name, type_) in enumerate(todo.items()):
        vi = SCRATCH / f"panel_{len(result) // 40}.vi"  # a fresh VI every 40 objects
        try:
            if not vi.exists():
                s.new_vi(str(vi))
            s.place(str(vi) + "|FP", type_, f"{20 + 90 * (len(result) % 8)},{20 + 90 * (len(result) // 8 % 5)},80,40", f"P{len(result)}")
            result[name] = True
        except Exception as e:
            result[name] = str(e)[:200]
        print(f"{i + 1}/{len(todo)} {name}: {result[name]}", flush=True)
        OUT.write_text(json.dumps(result, indent=0, sort_keys=True) + "\n")
    bad = {k: v for k, v in result.items() if v is not True}
    print(f"{len(result) - len(bad)}/{len(result)} placeable on a front panel")
