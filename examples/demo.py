"""Build a While Loop VI (Random -> indicator, Wait 100 ms, Stop button) through lvmcp.server; needs Bridge.vi running."""
import sys
from pathlib import Path

from lvmcp import config, server as s

ROOT = config.CACHE / "examples"


def build(p: str) -> str:
    L = p + "%WhileLoop|L1"
    steps = [
        (s.new_vi, p),
        (s.place, p, "While Loop", "100,100,420,260", "L1"),
        (s.place, L, "Random Number (0-1)", "40,60", "R1"),
        (s.place, L, "Wait (ms)", "40,160", "W1"),
        (s.place, L, "numconst", "0,160", "C100"),
        (s.set_value, p + "%NumericConstant|C100", "100"),
        (s.place, L, "Numeric Indicator (modern)", "200,60,100,30", "Value"),
        (s.place, L, "Stop Button", "300,180,60,30", "S1"),
        (s.wire, p, "R1|Value", "n|0|c|0"),
        (s.wire, p, "C100|W1", "c|0|n|1"),  # Wait (ms): Terms[0] is the output
        (s.wire, p, "S1|L1", "c|0|st1|0"),  # st1 = loop conditional terminal, stop if true
    ]
    for fn, *args in steps:
        try:
            fn(*args)
        except (RuntimeError, PermissionError) as e:
            return f"{fn.__name__}{tuple(args)}: {e}"
    w, e = s.wires(p), s.errors(p)
    return "ok" if "broken: 1" not in w and "Errors list = ''" in e else w + e


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "café").mkdir(exist_ok=True)
    results = {p: build(str(p)) for p in (ROOT / "random_loop.vi", ROOT / "café" / "random loop café.vi")}
    for p, r in results.items():
        print(p, "->", r)
    sys.exit(any(r != "ok" for r in results.values()))
