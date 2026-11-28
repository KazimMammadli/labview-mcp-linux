"""Build a discrete PID loop with a simulated first-order plant through lvmcp.server. Needs Bridge.vi running.
Run: .venv/bin/python -m examples.pid_control

  e = SP - PV          I' = I + e*dt         D = (e - e_prev)/dt
  u = clamp(Kp*e + Ki*I' + Kd*D, 0, 100)     plant: PV = PV + (u - PV)*dt/tau   (dt = 0.05 s, tau = 1 s)
  anti-windup (conditional integration): I = I' only while u is inside the limits, else I keeps its value
Shift registers: SR0 = PV, SR1 = I, SR2 = e_prev (wire kinds sli0|<SR> read, sri0|<SR> write).
"""
import re
import sys
from pathlib import Path

from lvmcp import config, server as s

VI = str(config.CACHE / "examples" / "pid_control.vi")


def steps(p: str) -> list:
    L = p + "%WhileLoop|L1"
    st = [
        (s.new_vi, p),
        (s.place, p, "While Loop", "40,40,900,520", "L1"),
        # front-panel objects (location = place on the panel and in the loop)
        (s.place, L, "Numeric Control (modern)", "20,20,80,30", "SP"),
        (s.place, L, "Numeric Control (modern)", "20,90,80,30", "Kp"),
        (s.place, L, "Numeric Control (modern)", "20,160,80,30", "Ki"),
        (s.place, L, "Numeric Control (modern)", "20,230,80,30", "Kd"),
        (s.place, L, "Numeric Indicator (modern)", "140,20,80,30", "PV"),
        (s.place, L, "Numeric Indicator (modern)", "140,90,80,30", "u"),
        (s.place, L, "Stop Button", "140,230,60,30", "Stop"),
        (s.place, L, "Waveform Chart (modern)", "260,20,460,260", "Response"),
        # block-diagram nodes (Clean Up arranges them at the end)
        (s.place, L, "numconst", "300,350", "Cdt"),
        (s.set_value, p + "%NumericConstant|Cdt", "0.05", "frc"),
        (s.place, L, "Subtract", "360,320", "SubE"),
        (s.place, L, "Multiply", "420,320", "MulEdt"),
        (s.place, L, "Add", "480,320", "AddI"),
        (s.place, L, "Subtract", "420,380", "SubDe"),
        (s.place, L, "Divide", "480,380", "DivD"),
        (s.place, L, "Multiply", "560,300", "MulP"),
        (s.place, L, "Multiply", "560,340", "MulI"),
        (s.place, L, "Multiply", "560,380", "MulD"),
        (s.place, L, "Add", "620,320", "AddU1"),
        (s.place, L, "Add", "680,340", "AddU"),
        (s.place, L, "Subtract", "740,320", "SubP"),
        (s.place, L, "Multiply", "780,320", "MulPl"),
        (s.place, L, "Add", "820,320", "AddPV"),
        (s.place, L, "Bundle", "760,420,20,16", "Bun"),
        (s.place, L, "In Range and Coerce", "700,380", "Sat"),
        (s.place, L, "numconst", "640,420", "Cmax"),
        (s.set_value, p + "%NumericConstant|Cmax", "100"),
        (s.place, L, "numconst", "640,460", "Cmin"),
        (s.place, L, "Select", "540,440", "SelI"),  # growable: 8 px per element -> 2 inputs
        (s.place, L, "Wait (ms)", "40,440", "W1"),
        (s.place, L, "numconst", "0,440", "C50"),
        (s.set_value, p + "%NumericConstant|C50", "50"),
        # shift registers: SR0 = PV, SR1 = integral, SR2 = previous error (all start at 0)
        (s.loop, L, "addSR", "150", ""),
        (s.loop, L, "addSR", "250", ""),
        (s.loop, L, "addSR", "350", ""),
    ]
    W = lambda labels, kinds: (s.wire, p, labels, kinds)
    st += [
        # error e = SP - PV(prev); Terms on LabVIEW 2026: 0 = out, 1 = y, 2 = x
        W("SP|SubE", "c|0|n|2"), W("L1|SubE", "sli0|0|n|1"),
        # integral I = I_prev + e*dt
        W("SubE|MulEdt", "n|0|n|2"), W("Cdt|MulEdt", "c|0|n|1"),
        W("L1|AddI", "sli0|1|n|2"), W("MulEdt|AddI", "n|0|n|1"),
        # anti-windup: keep the new integral only while u is not clamped (Select: 1 = f, 2 = s, 3 = t)
        W("AddI|SelI", "n|0|n|3"), W("L1|SelI", "sli0|1|n|1"), W("Sat|SelI", "n|0|n|2"), W("SelI|L1", "n|0|sri0|1"),
        # derivative D = (e - e_prev)/dt; e is stored for the next iteration
        W("SubE|SubDe", "n|0|n|2"), W("L1|SubDe", "sli0|2|n|1"), W("SubE|L1", "n|0|sri0|2"),
        W("SubDe|DivD", "n|0|n|2"), W("Cdt|DivD", "c|0|n|1"),
        # u = Kp*e + Ki*I + Kd*D
        W("Kp|MulP", "c|0|n|2"), W("SubE|MulP", "n|0|n|1"),
        W("Ki|MulI", "c|0|n|2"), W("AddI|MulI", "n|0|n|1"),
        W("Kd|MulD", "c|0|n|2"), W("DivD|MulD", "n|0|n|1"),
        W("MulP|AddU1", "n|0|n|2"), W("MulI|AddU1", "n|0|n|1"),
        W("AddU1|AddU", "n|0|n|2"), W("MulD|AddU", "n|0|n|1"),
        # actuator limits 0..100 (In Range and Coerce: 0 = in range?, 1 = coerced, 2 = lower, 3 = x, 4 = upper)
        W("AddU|Sat", "n|0|n|3"), W("Cmax|Sat", "c|0|n|4"), W("Cmin|Sat", "c|0|n|2"),
        W("Sat|u", "n|1|c|0"),
        # plant PV = PV_prev + (u - PV_prev)*dt/tau, tau = 1 s
        W("Sat|SubP", "n|1|n|2"), W("L1|SubP", "sli0|0|n|1"),
        W("SubP|MulPl", "n|0|n|2"), W("Cdt|MulPl", "c|0|n|1"),
        W("L1|AddPV", "sli0|0|n|2"), W("MulPl|AddPV", "n|0|n|1"),
        W("AddPV|L1", "n|0|sri0|0"), W("AddPV|PV", "n|0|c|0"),
        # chart shows setpoint and process variable
        W("SP|Bun", "c|0|n|2"), W("AddPV|Bun", "n|0|n|3"), W("Bun|Response", "n|0|c|0"),
        W("C50|W1", "c|0|n|1"), W("Stop|L1", "c|0|st1|0"),
        (s.cleanup, p),
    ]
    return st


def build(p: str, verbose: bool = False) -> str:
    for fn, *args in steps(p):
        try:
            out = fn(*args)
        except (RuntimeError, PermissionError) as e:
            return f"{fn.__name__}{tuple(args[1:])}: {e}"
        if verbose and fn is s.wire:
            print(f"  {args[1]:14} {re.findall(r'Name: (.*?)(?: ->|$)', out)}")
    w, e = s.wires(p), s.errors(p)
    return "ok" if "broken: 1" not in w and "Errors list = ''" in e else w + e


GAINS = {"SP": "50", "Kp": "2", "Ki": "1", "Kd": "0.05"}


if __name__ == "__main__":
    Path(VI).parent.mkdir(parents=True, exist_ok=True)
    s.close(VI)  # rebuilding needs the name free in LabVIEW
    r = build(VI, verbose=True)
    print(VI, "->", r)
    if r == "ok":
        # set the gains on the open VI, then store them as the VI's defaults
        print(s.open(VI), *(f"{k}={s.set_value(VI + '%Control|' + k, v) and v}" for k, v in GAINS.items()))
        print(s.save_defaults(VI))
    sys.exit(r != "ok")
