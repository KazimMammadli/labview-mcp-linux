"""End-to-end check of the tools against a running LabVIEW + Bridge.vi. Run: .venv/bin/python -m tools.live_check
Builds a subVI and a caller under demo/live_check/, runs it and compares values; prints PASS/FAIL per check."""
import sys
import time
from pathlib import Path

from lvmcp import server as s

DIR = Path(__file__).resolve().parents[1] / "demo" / "live_check"
SUB, MAIN = str(DIR / "times_two.vi"), str(DIR / "caller.vi")
results = []


def check(name, cond, detail=""):
    results.append(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def main():
    DIR.mkdir(parents=True, exist_ok=True)
    for vi in (MAIN, SUB):
        s.close(vi)

    hits = s.find("simple error handler")
    check("find library VI", "Simple Error Handler.vi | vi |" in hits, hits.splitlines()[0])

    # subVI: Out = In * 2, In on cell 1, Out on cell 2
    out = s.batch([
        {"tool": "new_vi", "args": {"path": SUB}},
        {"tool": "place", "args": {"vi_path": SUB, "type": "Numeric Control (modern)", "location": "20,40,80,30", "label": "In"}},
        {"tool": "place", "args": {"vi_path": SUB, "type": "Numeric Indicator (modern)", "location": "220,40,80,30", "label": "Out"}},
        {"tool": "place", "args": {"vi_path": SUB, "type": "Multiply", "location": "150,60", "label": "M"}},
        {"tool": "place", "args": {"vi_path": SUB, "type": "numconst", "location": "100,110", "label": "Two"}},
        {"tool": "set_value", "args": {"target": SUB + "%NumericConstant|Two", "value": "2"}},
        {"tool": "wire", "args": {"vi_path": SUB, "labels": "In|M", "terminals": "c|0|n|2"}},
        {"tool": "wire", "args": {"vi_path": SUB, "labels": "Two|M", "terminals": "c|0|n|1"}},
        {"tool": "wire", "args": {"vi_path": SUB, "labels": "M|Out", "terminals": "n|0|c|0"}},
        {"tool": "connector", "args": {"vi_path": SUB, "label": "In", "cell": 1}},
        {"tool": "connector", "args": {"vi_path": SUB, "label": "Out", "cell": 2}},
    ])
    check("batch builds the subVI", "stopped" not in out, out.splitlines()[-1])
    pane = s.terms(SUB)
    check("connector pane", "Control[1]" in pane and "In" in pane and "Out" in pane, pane.replace("\n", " | ")[:160])

    # caller: 21 -> subVI -> Twice; array constant -> Add Array Elements -> Sum; cluster control; library VI
    out = s.batch([
        {"tool": "new_vi", "args": {"path": MAIN}},
        {"tool": "place", "args": {"vi_path": MAIN, "type": SUB, "location": "150,60", "label": "S1"}},
        {"tool": "place", "args": {"vi_path": MAIN, "type": "numconst", "location": "40,60", "label": "C21"}},
        {"tool": "set_value", "args": {"target": MAIN + "%NumericConstant|C21", "value": "21"}},
        {"tool": "place", "args": {"vi_path": MAIN, "type": "Numeric Indicator (modern)", "location": "300,20,80,30", "label": "Twice"}},
        {"tool": "wire", "args": {"vi_path": MAIN, "labels": "C21|S1", "terminals": "c|0|n|1"}},
        {"tool": "wire", "args": {"vi_path": MAIN, "labels": "S1|Twice", "terminals": "n|2|c|0"}},
        {"tool": "create", "args": {"vi_path": MAIN, "type": "DBL[]", "location": "40,200", "label": "Arr"}},
        {"tool": "set_value", "args": {"target": MAIN + "%Constant|Arr", "value": "[1.5, 2.5, 3]", "fmt": "expr"}},
        {"tool": "place", "args": {"vi_path": MAIN, "type": "Add Array Elements", "location": "150,200", "label": "Sum1"}},
        {"tool": "place", "args": {"vi_path": MAIN, "type": "Numeric Indicator (modern)", "location": "300,90,80,30", "label": "Sum"}},
        {"tool": "create", "args": {"vi_path": MAIN, "type": "cluster(DBL, string)", "location": "420,20", "label": "Gains", "what": "control"}},
        {"tool": "create", "args": {"vi_path": MAIN, "type": "DBL[]", "location": "420,150", "label": "Out", "what": "indicator"}},
        {"tool": "place", "args": {"vi_path": MAIN, "type": "Simple Error Handler", "location": "300,300", "label": "Err"}},
    ])
    check("batch builds the caller", "stopped" not in out, out.splitlines()[-1])
    t = s.terms(MAIN, "Sum1")
    k_in = next(line.split("[")[1].split("]")[0] for line in t.splitlines() if "isSource: 0" in line)
    k_out = next(line.split("[")[1].split("]")[0] for line in t.splitlines() if "isSource: 1" in line)
    s.wire(MAIN, "Arr|Sum1", f"c|0|n|{k_in}")
    s.wire(MAIN, "Sum1|Sum", f"n|{k_out}|c|0")
    check("array constant value", s.get_value(MAIN + "%Constant|Arr") == "[1.5, 2.5, 3.0] (Array)",
          s.get_value(MAIN + "%Constant|Arr"))
    w, e = s.wires(MAIN), s.errors(MAIN)
    s.wire(MAIN, "Arr|Out", "c|0|c|0")  # array constant straight to the array indicator
    check("caller compiles", "broken: 1" not in w and "Errors list = ''" in e, e[-80:].strip())
    check("library VI terminals", "error in" in s.terms(MAIN, "Err"))

    s.run(MAIN, 0.5)
    check("subVI call: 21 * 2", s.get_value(MAIN + "%Control|Twice") == "42.0 (DBL)", s.get_value(MAIN + "%Control|Twice"))
    check("array indicator", s.get_value(MAIN + "%Control|Out") == "[1.5, 2.5, 3.0] (Array)",
          s.get_value(MAIN + "%Control|Out"))
    check("array sum: 1.5+2.5+3", s.get_value(MAIN + "%Control|Sum") == "7.0 (DBL)", s.get_value(MAIN + "%Control|Sum"))
    s.set_value(MAIN + "%Control|Gains", "c:(2.5, s:abc)", "expr")
    g = s.get_value(MAIN + "%Control|Gains")
    check("cluster control set/get", g == '{Gains_0=2.5, Gains_1="abc"} (Cluster)', g)
    s.close(MAIN)

    # case structure with a string selector
    cs = str(DIR / "colors.vi")
    s.close(cs)
    s.batch([
        {"tool": "new_vi", "args": {"path": cs}},
        {"tool": "place", "args": {"vi_path": cs, "type": "strconst", "location": "20,80", "label": "Color"}},
        {"tool": "place", "args": {"vi_path": cs, "type": "Case Structure", "location": "120,40,200,150", "label": "CS1"}},
        {"tool": "wire", "args": {"vi_path": cs, "labels": "Color|CS1", "terminals": "c|0|cs|-1"}},
    ])
    s.case(cs + "%GObject|CS1", "addFrame", "1,1")
    s.case(cs + "%GObject|CS1", "setFrameNames", "red, green, blue, Default")
    frames = s.case(cs + "%GObject|CS1", "getFrames")
    check("string case frames", all(c in frames for c in ("red", "green", "blue")), frames.replace("\n", " | ")[:160])
    check("string case compiles", "Errors list = ''" in s.errors(cs))

    # helper VIs: move, chart scale, legend, defaults
    ch = str(DIR / "chart.vi")
    s.close(ch)
    s.batch([
        {"tool": "new_vi", "args": {"path": ch}},
        {"tool": "place", "args": {"vi_path": ch, "type": "Waveform Chart (modern)", "location": "20,20,300,160", "label": "C"}},
        {"tool": "place", "args": {"vi_path": ch, "type": "Numeric Control (modern)", "location": "360,20,80,30", "label": "N"}},
    ])
    s.move(ch + "%Control|N", 360, 120)
    check("move", "POS: 360,120" in next(l for l in s.analyze(ch, "FP").splitlines() if "[N]" in l))
    check("chart_scale + legend", s.chart_scale(ch + "%Control|C", -5, 5).endswith("-5..5")
          and s.legend(ch + "%Control|C", "a, b").endswith("a, b"))
    s.open(ch)
    s.set_value(ch + "%Control|N", "7")
    s.save_defaults(ch)
    s.close(ch)
    s.open(ch)
    check("save_defaults", s.get_value(ch + "%Control|N") == "7.0 (DBL)", s.get_value(ch + "%Control|N"))
    s.close(ch)

    # graphs share chart_scale; legend falls back to the graph helper
    gr = str(DIR / "graphs.vi")
    s.close(gr)
    s.new_vi(gr)
    for i, kind in enumerate(("Waveform Graph (modern)", "XY Graph (modern)")):
        s.place(gr, kind, f"{20 + 340 * i},20,300,160", f"G{i}")
        check(f"{kind}: scale + legend", s.chart_scale(f"{gr}%Control|G{i}", 0, 10).endswith("0..10")
              and s.legend(f"{gr}%Control|G{i}", "a, b").endswith("a, b"))

    # nested types: array of clusters and cluster holding an array
    ne = str(DIR / "nested.vi")
    s.close(ne)
    s.new_vi(ne)
    s.create(ne, "cluster(DBL, bool)[]", "20,20", "AC")
    s.set_value(ne + "%Constant|AC", "[c:(1.5, b:true), c:(2.5, b:false)]", "expr")
    v = s.get_value(ne + "%Constant|AC")
    check("array of clusters", v == "[{AC_e_0=1.5, AC_e_1=True}, {AC_e_0=2.5, AC_e_1=False}] (Array)", v)
    s.create(ne, "cluster(DBL[], string)", "20,200", "CA")
    s.set_value(ne + "%Constant|CA", "c:([1, 2], s:x)", "expr")
    v = s.get_value(ne + "%Constant|CA")
    check("cluster holding an array", v == '{CA_0=[1.0, 2.0], CA_1="x"} (Cluster)', v)

    # any property / method by name; typed elements; Formula Node; Event Structure
    pr = str(DIR / "props.vi")
    s.close(pr)
    s.new_vi(pr)
    s.create(pr, "U8", "20,20", "B", what="control")
    s.create(pr, "enum(Idle, Run, Stop)", "20,80", "Mode", what="control")
    s.create(pr, "DBL[][]", "200,20", "M2", what="control")
    s.create(pr, "enum(A, B)", "20,300", "KE")
    s.open(pr)
    check("typed controls", s.get_value(pr + "%Control|B") == "0 (U8)" and "EU16" in s.get_value(pr + "%Control|Mode"),
          s.get_value(pr + "%Control|B"))
    s.set_value(pr + "%Control|M2", "[[1, 2], [3, 4]]", "expr")
    check("2D array control", s.get_value(pr + "%Control|M2") == "[[1.0, 2.0], [3.0, 4.0]] (Array)")
    check("enum constant", s.set_value(pr + "%Constant|KE", "B", "expr") and s.get_value(pr + "%Constant|KE") == '"B" (EU16)')
    s.set_prop(pr + "%Control|Mode", "Label.Text", "State")
    s.set_prop(pr + "%Control|B", "Visible", "false")
    check("set_prop / get_prop", s.get_prop(pr + "%Control|State", "Label.Text") == 'Label.Text = "State" (String)'
          and s.get_prop(pr + "%Control|B", "Visible") == "Visible = False (BOOL)")
    s.set_prop(pr, "VI Description", "live check")
    check("VI property", s.get_prop(pr, "VI Description") == 'VI Description = "live check" (String)')
    s.close(pr)

    fo = str(DIR / "formula.vi")
    s.close(fo)
    s.new_vi(fo)
    s.place(fo, "Formula Node", "150,60,200,100", "F1")
    s.invoke(fo + "%GObject|F1", "Add Input", {"Name": "x", "Position": "0"})
    s.invoke(fo + "%GObject|F1", "Add Output", {"Name": "y", "Position": "0"})
    s.set_prop(fo + "%GObject|F1", "Formula Expression", "y = x*x + 1;")
    s.create(fo, "DBL", "20,80", "X")
    s.set_value(fo + "%Constant|X", "3", "expr")
    s.place(fo, "Numeric Indicator (modern)", "400,20,80,30", "Y")
    s.wire(fo, "X|F1", "c|0|n|0")
    s.wire(fo, "F1|Y", "n|1|c|0")
    s.run(fo, 0.5)
    check("Formula Node via invoke", s.get_value(fo + "%Control|Y") == "10.0 (DBL)", s.get_value(fo + "%Control|Y"))
    s.close(fo)

    ev = str(DIR / "events.vi")
    s.close(ev)
    s.new_vi(ev)
    s.place(ev, "While Loop", "20,20,500,320", "L1")
    s.place(ev + "%WhileLoop|L1", "Event Structure", "40,40,300,200", "EV")
    s.create(ev, "bool", "600,20", "Stop", what="control")
    s.invoke(ev + "%GObject|EV", "Add Frame")
    s.event_case(ev + "%GObject|EV", 1, "Value Change", ev + "%Control|Stop")
    s.create(ev, "bool", "700,300", "T1")
    s.set_value(ev + "%Constant|T1", "true", "expr")
    s.move_into(ev + "%GObject|T1", ev + "%GObject|EV", 1, 150, 60)
    s.wire(ev, "T1|L1", "c|0|st1|0")
    s.place(ev, "numconst", "700,350", "TO")
    s.set_value(ev + "%NumericConstant|TO", "100")
    s.wire(ev, "TO|EV", "c|0|n|2")
    s.run(ev, 0)
    running = s.status(ev).endswith("running")
    s.set_prop(ev + "%Control|Stop", "Value (Signaling)", "true")
    time.sleep(1)
    check("Event Structure stops on Value Change", running and s.status(ev).endswith("idle"), s.status(ev))
    s.close(ev)

    ex = str(DIR / "extras.vi")
    s.close(ex)
    s.new_vi(ex)
    s.create(ex, "DBL[][]", "20,20", "M")
    s.set_value(ex + "%Constant|M", "[[1,2],[3,4]]", "expr")
    check("2D array constant", s.get_value(ex + "%Constant|M") == "[[1.0, 2.0], [3.0, 4.0]] (Array)",
          s.get_value(ex + "%Constant|M"))
    td = DIR / "Mode.ctl"
    for f in (td, td.with_name("Mode.bak.ctl")):
        f.unlink(missing_ok=True)
    s.new_typedef(str(td), "enum(Idle, Run)", "Mode")
    s.create(ex, str(td), "20,200", "TC")
    check("typedef constant", str(td) in s.get_prop(ex + "%Constant|TC", "Typedef:Path", "Constant"))
    s.note(ex, "a comment", "200,200")
    check("free label", "Text []" in s.analyze(ex))
    s.place(ex + "|FP", "Knob (modern)", "20,20,100,100", "K")
    s.set_prop(ex + "%Control|K", "Data Entry Limits:Maximum", "50")
    check("Knob property", s.get_prop(ex + "%Control|K", "Data Entry Limits:Maximum") == "Data Entry Limits:Maximum = 50.0 (DBL)")
    s.note(ex, "panel note", "300,300", panel=True)
    s.place(ex + "|FP", "Raised Box (modern)", "300,20,80,80")
    check("panel note and decoration", s.analyze(ex, "FP").count("Text []") + s.analyze(ex, "FP").count("Decoration []") >= 2)
    s.create(ex, "DBL", "20,400", "IA")
    s.place(ex + "|FP", "Numeric Indicator (modern)", "500,300,80,30", "IY")
    s.wire(ex, "IA|IY", "c|0|c|0")
    s.place(ex, "Increment", "150,400", "INC")
    s.insert(ex, "IA", "IY", "INC", "n|1", "n|0")
    s.set_value(ex + "%Constant|IA", "4", "expr")
    check("extras compile", "Errors list = ''" in s.errors(ex), s.errors(ex))
    s.run(ex, 0.5)
    check("insert into a wire", s.get_value(ex + "%Control|IY") == "5.0 (DBL)", s.get_value(ex + "%Control|IY"))
    s.place(ex + "|FP", "Tab Control (modern)", "20,300,300,200", "TB")
    s.invoke(ex + "%Control|TB", "Add Page", {"page": "1", "after": "true"}, {"page": "I32", "after": "bool"})
    s.place(ex + "|FP%Control|TB", "String Control (modern)", "60,360,100,30", "TS")
    s.to_page(ex, "TS", "TB", 2, "20,20")
    check("Tab page", '"Page 1" (Variant)' in s.get_prop(ex + "%Control|TB", "Value")
          and s.get_prop(ex + "%Control|TS", "Owner.Class Name", "Control") == 'Owner.Class Name = "Page" (String)')
    s.create(ex, "cluster(DBL[][], bool)", "400,400", "NC")
    s.set_value(ex + "%Constant|NC", "c:([[1,2],[3,4]], b:true)", "expr")
    check("2D array inside a cluster", s.get_value(ex + "%Constant|NC") == "{NC_0=[[1.0, 2.0], [3.0, 4.0]], NC_1=True} (Cluster)",
          s.get_value(ex + "%Constant|NC"))
    s.close(ex)

    cd = DIR / "cls"
    for f in cd.glob("*") if cd.exists() else ():
        f.unlink()
    cd.mkdir(exist_ok=True)
    s.new_vi(str(cd / "PumpRun.vi"))
    s.new_class(str(cd / "Pump.lvclass"), [str(cd / "PumpRun.vi")])
    s.place(str(cd / "PumpRun.vi") + "|FP", str(cd / "Pump.lvclass"), "20,20", "Pump in")
    check("LabVIEW class", s.get_prop(str(cd / "PumpRun.vi"), "VI Name") == 'VI Name = "Pump.lvclass:PumpRun.vi" (String)'
          and "LabVIEWClassControl [Pump in]" in s.analyze(str(cd / "PumpRun.vi"), "FP"))
    s.close(str(cd / "PumpRun.vi"))

    print(f"\n{sum(results)}/{len(results)} checks passed")
    return all(results)


if __name__ == "__main__":
    t0 = time.time()
    ok = main()
    print(f"{time.time() - t0:.1f} s")
    sys.exit(0 if ok else 1)
