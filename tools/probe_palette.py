"""Try to place every palette object once and record which work; writes lvmcp/placeable.json. Needs Bridge.vi.
Run: .venv/bin/python -m tools.probe_palette"""
import json
import sys
from pathlib import Path

from lvmcp import server as s
from lvmcp.catalog import STYLES

OUT = Path(s.__file__).with_name("placeable.json")
SCRATCH = Path("~/.cache/lvmcp-spike/palette_probe").expanduser()

if __name__ == "__main__":
    SCRATCH.mkdir(parents=True, exist_ok=True)
    result = json.loads(OUT.read_text()) if OUT.exists() else {}
    result = {k: v for k, v in result.items() if "not reachable" not in str(v)}  # retry what a crash cut off
    todo = [n for n in STYLES if n not in result]
    prev = None
    for i, name in enumerate(todo):
        vi = SCRATCH / f"probe_{len(result) // 60}.vi"  # a fresh VI every 60 objects keeps each one small
        for attempt in (1, 2):
            try:
                if not vi.exists():
                    s.new_vi(str(vi))
                s.place(str(vi), f"any:{STYLES[name]}", "100,100,80,40", "-")
                result[name] = True
            except Exception as e:
                if "not reachable" in str(e) and attempt == 1:
                    # LabVIEW died after the previous object: blame it, restart, and retry this one in a new VI
                    if prev:
                        result[prev] = "crashed LabVIEW right after placing"
                    print(f"LabVIEW down after {prev!r}: restarting", flush=True)
                    print(s.start_bridge(), flush=True)
                    vi = SCRATCH / f"probe_{len(result) // 60}_r{i}.vi"
                    continue
                result[name] = str(e).splitlines()[0][:80]
            break
        prev = name
        if i % 25 == 0:
            OUT.write_text(json.dumps(result, indent=0))
            print(f"{len(result)}/{len(STYLES)}", flush=True)
    OUT.write_text(json.dumps(result, indent=0))
    ok = sum(v is True for v in result.values())
    print(f"done: {ok} placeable, {len(result) - ok} not")
    sys.exit(0)
