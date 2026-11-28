"""Build a case-structure example through lvmcp.server: a random temperature (0-40 C) is floored by 15 into
case 0/1/2 -> COLD / MILD / HOT. Needs Bridge.vi running. Run: .venv/bin/python -m examples.weather_station"""
import sys
from pathlib import Path

from lvmcp import config, server as s

VI = str(config.CACHE / "examples" / "weather_station.vi")


def build(p: str) -> str:
    L = p + "%WhileLoop|L1"
    C = L + "%GObject|CS1"
    steps = [
        (s.new_vi, p),
        (s.place, p, "While Loop", "40,40,760,360", "L1"),
        (s.place, L, "Random Number (0-1)", "20,60", "Rnd"),
        (s.place, L, "numconst", "20,120", "C40"),
        (s.set_value, p + "%NumericConstant|C40", "40"),
        (s.place, L, "Multiply", "90,80", "Mul"),
        # front-panel objects: the location is their place on the panel too
        (s.place, L, "Numeric Indicator (modern)", "40,30,100,30", "Temp"),
        (s.place, L, "String Indicator (modern)", "40,100,100,30", "Weather"),
        (s.place, L, "Stop Button", "40,170,60,30", "Stop"),
        (s.place, L, "numconst", "150,160", "C15"),
        (s.set_value, p + "%NumericConstant|C15", "15"),
        (s.place, L, "Divide", "200,110", "Div"),
        (s.place, L, "Round Toward -Infinity", "260,110", "Floor"),
        (s.place, L, "Case Structure", "330,60,260,200", "CS1"),
        (s.place, L, "Wait (ms)", "20,280", "W1"),
        (s.place, L, "numconst", "-20,280", "C500"),
        (s.set_value, p + "%NumericConstant|C500", "500"),
        # Terms order on LabVIEW 2026: output first, then y, then x
        (s.wire, p, "Rnd|Mul", "n|0|n|2"),
        (s.wire, p, "C40|Mul", "c|0|n|1"),
        (s.wire, p, "Mul|Temp", "n|0|c|0"),
        (s.wire, p, "Mul|Div", "n|0|n|2"),
        (s.wire, p, "C15|Div", "c|0|n|1"),
        (s.wire, p, "Div|Floor", "n|0|n|1"),
        (s.wire, p, "Floor|CS1", "n|0|cs|-1"),  # numeric selector -> frames "0, Default" and "1"
        (s.raw, "case", C, "addFrame", "1,1"),  # frame "2"
        (s.wire, p, "C500|W1", "c|0|n|1"),
        (s.wire, p, "Stop|L1", "c|0|st1|0"),
    ]
    for i, (label, text) in enumerate((("SCold", "COLD"), ("SMild", "MILD"), ("SHot", "HOT"))):
        steps += [
            (s.place, f"{C}%Case#|{i}", "strconst", "60,80", label),
            (s.set_value, p + f"%StringConstant|{label}", text, "str"),
            (s.wire, p, f"{label}|Weather", "c|0|c|0"),  # all three frames share one output tunnel
        ]
    steps.append((s.cleanup, p))
    for fn, *args in steps:
        try:
            fn(*args)
        except (RuntimeError, PermissionError) as e:
            return f"{fn.__name__}{tuple(args)}: {e}"
    w, e = s.wires(p), s.errors(p)
    return "ok" if "broken: 1" not in w and "Errors list = ''" in e else w + e


if __name__ == "__main__":
    Path(VI).parent.mkdir(parents=True, exist_ok=True)
    r = build(VI)
    print(VI, "->", r)
    sys.exit(r != "ok")
