from pathlib import Path

import pytest

from lvmcp import safety, server


@pytest.fixture
def calls(monkeypatch, tmp_path):
    rec = []
    monkeypatch.setattr(server, "send", lambda *a: rec.append(a) or "ok")
    monkeypatch.setattr(server, "ALLOWED", [tmp_path])
    monkeypatch.setattr(safety, "_backed_up", set())
    monkeypatch.setattr(server.runner, "conflict", lambda p: None)
    return rec


def test_ping(calls):
    server.ping()
    assert calls == [("ping",)]


def test_new_vi(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.new_vi(p)
    assert calls == [("newvi", "", p)]


def test_place_default_label(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.place(p, "any:2002", "100,100")
    assert calls == [("place", p, "any:2002", "100,100", "-")]


def test_wire(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.wire(p, "A|B", "out|0|in|1")
    assert calls == [("wire", p, "A|B", "out|0|in|1")]


def test_set_and_get_value_use_resolver_target(calls, tmp_path):
    t = str(tmp_path / "a.vi") + "%NumericConstant|N"
    server.set_value(t, "100")
    server.get_value(t)
    assert calls == [("setval", t, "100", "dec"), ("getval", t)]


def test_resolver_target_backs_up_base_vi(calls, tmp_path):
    vi = tmp_path / "a.vi"
    vi.write_bytes(b"orig")
    server.set_value(str(vi) + "%NumericConstant|N", "1")
    assert (tmp_path / "a.bak.vi").read_bytes() == b"orig"


def test_place_resolves_palette_name(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.place(p, "while loop", "1,1,200,150", "L1")
    server.place(p, "Wait (ms)", "1,1")
    server.place(p, "numconst", "1,1")
    assert [c[2] for c in calls] == ["any:2003", "any:1302", "numconst"]


def test_loop_and_cleanup(calls, tmp_path):
    t = str(tmp_path / "a.vi") + "%WhileLoop|L1"
    server.loop(t, "tunnel:0", "0")
    server.cleanup(str(tmp_path / "a.vi"))
    assert calls == [("loop", t, "tunnel:0", "0", ""), ("BD", str(tmp_path / "a.vi"), "CleanUp")]


def test_read_verbs(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.analyze(p)
    server.wires(p)
    server.errors(p)
    assert calls == [("analyze", p), ("wires", p), ("errors", p)]


def test_raw_read_verb_passes_through(calls):
    server.raw("getNode", "/x.vi", "terms")
    assert calls == [("getNode", "/x.vi", "terms", "", "")]


def test_raw_write_verbs_use_allow_list(calls, tmp_path):
    with pytest.raises(PermissionError):
        server.raw("newvi", "", "/etc/x.vi")
    with pytest.raises(PermissionError):
        server.raw("delete", "/etc/a.vi", "GObject", "L:x")
    p = str(tmp_path / "a.vi")
    server.raw("newvi", "", p)
    server.raw("delete", p, "GObject", "L:x")
    assert calls == [("newvi", "", p), ("delete", p, "GObject", "L:x", "")]


def test_tilde_path_sent_expanded(calls, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    server.place("~/a.vi", "Add", "1,1")
    server.set_value("~/a.vi%NumericConstant|N", "1")
    p = str(tmp_path / "a.vi")
    assert [c[1] for c in calls] == [p, p + "%NumericConstant|N"]


def test_relative_and_non_vi_paths_refused(calls, tmp_path):
    with pytest.raises(PermissionError):
        server.new_vi("a.vi")
    with pytest.raises(PermissionError):
        server.new_vi(str(tmp_path / "x.py"))
    assert calls == []


def test_write_outside_allowed_refused(calls):
    with pytest.raises(PermissionError):
        server.place("/etc/x.vi", "any:2002", "1,1")
    assert calls == []


def test_write_makes_backup(calls, tmp_path):
    vi = tmp_path / "a.vi"
    vi.write_bytes(b"orig")
    server.delete(str(vi), "L:N")
    assert (tmp_path / "a.bak.vi").read_bytes() == b"orig"
    assert calls == [("delete", str(vi), "GObject", "L:N")]


def test_gateway_error_reply_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "send", lambda *a: "ERROR 1054: New VI Object")
    monkeypatch.setattr(server, "ALLOWED", [tmp_path])
    with pytest.raises(RuntimeError, match="1054"):
        server.place(str(tmp_path / "a.vi"), "Add", "1,1")
    with pytest.raises(RuntimeError):
        server.ping()


def test_analyze_front_panel(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.analyze(p, "FP")
    assert calls == [("analyze", p, "FP")]


def _getval_xml(types, data):
    i16 = "".join(f"<I16>\n<Name></Name>\n<Val>{t}</Val>\n</I16>\n" for t in types)
    return (f"<Cluster>\n<Name></Name>\n<NumElts>2</NumElts>\n<Array>\n<Name>type string</Name>\n"
            f"<Dimsize>{len(types)}</Dimsize>\n{i16}</Array>\n<String>\n<Name></Name>\n<Val>{data}</Val>\n"
            f"</String>\n</Cluster>\n")


@pytest.mark.parametrize("types,data,want", [
    ([6, 16387, 321], "00000002", "2 (I32)"),
    ([8, 16394, 847, 30068], "4004000000000000", "2.5 (DBL)"),
    ([10, 16432, -1, -1, 340], "0000000868656C6C6F20C3A9", "hello é (string)"),
    ([6, 16417, 326], "01", "True (boolean)"),
])
def test_get_value_decodes_scalars(monkeypatch, types, data, want):
    monkeypatch.setattr(server, "send", lambda *a: _getval_xml(types, data))
    assert server.get_value("/x.vi%Constant|A") == want


def test_get_value_sgl_and_malformed(monkeypatch):
    monkeypatch.setattr(server, "send", lambda *a: _getval_xml([6, 16393, 1], "3DCCCCCD"))
    assert server.get_value("/x.vi%Constant|A") == "0.1 (SGL)"
    for bad in (_getval_xml([6, 16387, 1], "zz"), _getval_xml([6, 16387, 1], "00")):
        monkeypatch.setattr(server, "send", lambda *a: bad)
        assert server.get_value("/x.vi%Constant|A") == bad


def test_get_value_unknown_type_returns_raw(monkeypatch):
    raw = _getval_xml([6, 16448, 1], "00")
    monkeypatch.setattr(server, "send", lambda *a: raw)
    assert server.get_value("/x.vi%Constant|A") == raw


def test_run_checks_path_and_calls_runner(calls, monkeypatch, tmp_path):
    rec = []
    vi = tmp_path / "a.vi"
    vi.write_bytes(b"x")
    monkeypatch.setattr(server, "send", lambda *a: "Errors of a.vi. Errors list = '' Details = ''")
    monkeypatch.setattr(server.runner, "run", lambda p, s: rec.append((p, s)) or "ok")
    server.run(str(vi), 1.5)
    assert rec == [(vi, 1.5)]
    with pytest.raises(PermissionError):
        server.run("/etc/a.vi")


def test_run_refuses_missing_broken_or_bad_seconds(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(server.runner, "run", lambda p, s: pytest.fail("must not run"))
    with pytest.raises(FileNotFoundError):
        server.run(str(tmp_path / "missing.vi"))
    vi = tmp_path / "a.vi"
    vi.write_bytes(b"x")
    monkeypatch.setattr(server, "send", lambda *a: "Errors list = 'Add: unwired terminal' Details = ''")
    with pytest.raises(RuntimeError, match="unwired"):
        server.run(str(vi))
    for bad in (-1, 601):
        with pytest.raises(ValueError):
            server.run(str(vi), bad)


def test_open_vi_conflict_blocks_reads_and_writes(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(server.runner, "conflict", lambda p: f"{p.name} clash")
    p = str(tmp_path / "a.vi")
    with pytest.raises(RuntimeError, match="clash"):
        server.place(p, "Add", "1,1")
    with pytest.raises(RuntimeError, match="clash"):
        server.analyze(p)
    with pytest.raises(RuntimeError, match="clash"):
        server.get_value(p + "%Control|Out")
    assert calls == []


def test_open_checks_path_and_calls_runner(calls, monkeypatch, tmp_path):
    rec = []
    vi = tmp_path / "a.vi"
    vi.write_bytes(b"x")
    monkeypatch.setattr(server.runner, "open_vi", lambda p: rec.append(p) or "ok")
    server.open(str(vi))
    assert rec == [vi]


def test_mcp_error_carries_reason(calls):
    import asyncio
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError, match="PermissionError: path not allowed"):
        asyncio.run(server.mcp.call_tool("new_vi", {"path": "/etc/x.vi"}))


def test_close_checks_path_and_calls_runner(monkeypatch, tmp_path):
    rec = []
    monkeypatch.setattr(server, "ALLOWED", [tmp_path])
    monkeypatch.setattr(server.runner, "close", lambda p, unsaved: rec.append((p, unsaved)) or "ok")
    server.close(str(tmp_path / "a.vi"))
    server.close(str(tmp_path / "a.vi"), "discard")
    assert rec == [(tmp_path / "a.vi", "cancel"), (tmp_path / "a.vi", "discard")]
    with pytest.raises(PermissionError):
        server.close("/etc/a.vi")
    with pytest.raises(ValueError):
        server.close(str(tmp_path / "a.vi"), "maybe")


@pytest.mark.parametrize("types,old,value,new", [
    ([8, 16394, 847, 30068], "0000000000000000", "2.5", "4004000000000000"),
    ([6, 16387, 321], "00000000", "-1", "FFFFFFFF"),
    ([6, 16417, 326], "00", "true", "01"),
    ([10, 16432, -1, -1, 340], "00000000", "hi é", "00000005686920C3A9"),
])
def test_set_value_on_control_goes_through_xml(calls, monkeypatch, tmp_path, types, old, value, new):
    rec = []

    def fake(*a):
        rec.append(a)
        return _getval_xml(types, old) if a[0] == "getval" else "set: ok"
    monkeypatch.setattr(server, "send", fake)
    t = str(tmp_path / "a.vi") + "%Control|SP"
    server.set_value(t, value)
    verb, target, payload, fmt = rec[-1]
    assert (verb, target, fmt) == ("setval", t, "XML")
    assert f"<Val>{new}</Val>" in payload and "\n" not in payload


def test_run_on_a_running_vi_skips_error_check(calls, monkeypatch, tmp_path):
    vi = tmp_path / "a.vi"
    vi.write_bytes(b"x")
    monkeypatch.setattr(server, "send", lambda *a: "ERROR 1073: Invoke Node in Gateway.vi Method Name: Get Errors")
    monkeypatch.setattr(server.runner, "run", lambda p, s: "ran")
    assert server.run(str(vi), 0.1) == "ran"


def test_save_defaults_runs_defaults_vi(calls, monkeypatch, tmp_path):
    rec = []
    vi = tmp_path / "a.vi"
    vi.write_bytes(b"x")
    monkeypatch.setattr(server, "_helper", lambda name, **kw: rec.append((name, kw)) or "ok")
    server.save_defaults(str(vi))
    assert rec == [("Defaults.vi", {"target": str(vi)})]
    with pytest.raises(PermissionError):
        server.save_defaults("/etc/a.vi")


def test_place_resolves_library_vi(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(server.catalog, "resolve_vi", lambda name: Path("/lv/pid.llb/PID.vi") if name == "PID" else None)
    p = str(tmp_path / "a.vi")
    server.place(p, "PID", "1,1")
    server.place(p, "numconst", "1,1")
    assert [c[2] for c in calls] == ["any:0/lv/pid.llb/PID.vi", "numconst"]


def test_terms(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.terms(p, "MulP")
    server.terms(p)
    assert calls == [("getNode", p + "%GObject|MulP", "terms"), ("getNode", p, "terms")]


def test_connector(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.connector(p, "In1", 3)
    server.connector(p, "", 3)
    assert calls == [("connector", p, "", "L:In1", "3"), ("connector", p, "", "disconnect", "3")]


def test_case_frames(calls, tmp_path):
    t = str(tmp_path / "a.vi") + "%GObject|CS1"
    server.case(t, "getFrames")
    server.case(t, "addFrame", "1,1")
    server.case(t, "setFrameNames", "a, b")
    assert calls[:2] == [("case", t, "getFrames", ""), ("case", t, "addFrame", "1,1")]
    verb, target, action, payload = calls[2]
    assert (verb, target, action) == ("case", t, "setFrameNames")
    assert "<Val>00000002000000016100000001" + "62</Val>" in payload


def test_batch_runs_steps_and_stops_at_first_error(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    out = server.batch([{"tool": "place", "args": {"vi_path": p, "type": "Add", "location": "1,1", "label": "A"}},
                        {"tool": "place", "args": {"vi_path": "/etc/x.vi", "type": "Add", "location": "1,1"}},
                        {"tool": "wires", "args": {"vi_path": p}}])
    assert calls == [("place", p, "any:1050", "1,1", "A")]
    assert "1 place: ok" in out and "2 place: PermissionError" in out and "stopped" in out


def test_guide():
    assert "sli0|" in server.guide()
    case = server.guide("case")
    assert "cs|-1" in case and "sli0|" not in case


ARRAY_TYPES = [14, 64, 1, -1, -1, 4, 10]  # 1D array of DBL


def test_get_value_decodes_array(monkeypatch):
    monkeypatch.setattr(server, "send", lambda *a: _getval_xml(ARRAY_TYPES, "000000023FF00000000000004000000000000000"))
    assert server.get_value("/x.vi%Constant|A") == "[1.0, 2.0] (Array)"


def test_set_value_expression_for_array(calls, monkeypatch, tmp_path):
    rec = []

    def fake(*a):
        rec.append(a)
        return _getval_xml(ARRAY_TYPES, "00000000") if a[0] == "getval" else "set: ok"
    monkeypatch.setattr(server, "send", fake)
    t = str(tmp_path / "a.vi") + "%Constant|A"
    server.set_value(t, "[1.0, 2.0]", "expr")
    verb, target, payload, fmt = rec[-1]
    assert (verb, fmt) == ("setval", "XML")
    assert "000000023ff00000000000004000000000000000" in payload.lower()


def test_create_builds_shells_and_elements(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.create(p, "DBL[]", "20,30", "A")
    server.create(p, "cluster(DBL, string)", "200,30", "G", what="control")
    assert calls == [
        ("place", p + "|BD", "any:2070", "20,30,100,60", "A"),
        ("place", p + "|BD%GObject|A", "any:2005", "5,5,40,20", "A_e"),
        ("setval", p + "%NumericConstant|A_e", "0", "frc"),
        ("place", p + "|FP", "any:21607", "200,30,160,90", "G"),
        ("place", p + "|FP%GObject|G", "any:21003", "5,5,80,30", "G_0"),
        ("place", p + "|FP%GObject|G", "any:21701", "5,45,80,30", "G_1"),
    ]
    with pytest.raises(ValueError):
        server.create(p, "DBL", "1,1", "X", what="wire")


def test_place_refuses_objects_that_crash_labview(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(server.catalog, "PLACEABLE", {"Race Structure": "crashed LabVIEW right after placing"})
    with pytest.raises(ValueError, match="crashed LabVIEW"):
        server.place(str(tmp_path / "a.vi"), "Race Structure", "1,1,100,100")
    assert calls == []


def test_bd_fp_target_suffix_is_allowed_and_kept(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    server.place(p + "|FP", "Cluster (modern)", "1,1,100,80", "C")
    server.place(p + "|FP%GObject|C", "Numeric Control (modern)", "5,5,60,30", "K")
    assert [c[1] for c in calls] == [p + "|FP", p + "|FP%GObject|C"]


def test_crash_guard_ignores_case(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(server.catalog, "PLACEABLE", {"Race Structure": "crashed LabVIEW right after placing"})
    with pytest.raises(ValueError, match="crashed"):
        server.place(str(tmp_path / "a.vi"), "race structure", "1,1,100,100")
    assert calls == []


def test_batch_reports_bad_steps(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    out = server.batch([{"tool": "place", "args": {"vi_path": p, "type": "Add", "location": "1,1"}}, "oops"])
    assert "1 place: ok" in out and "2 " in out and "stopped at step 2" in out
    out = server.batch([{"tool": "place", "args": "x"}])
    assert "stopped at step 1" in out


def test_create_refuses_types_it_cannot_make(calls, tmp_path):
    p = str(tmp_path / "a.vi")
    with pytest.raises(ValueError):
        server.place(p, "Free Label", "1,1", "X")
    assert calls == []


def test_create_sets_representation_and_enum_items(calls, monkeypatch, tmp_path):
    p = str(tmp_path / "a.vi")
    props = []
    monkeypatch.setattr(server, "set_prop", lambda *a, **k: props.append((a, k)))
    server.create(p, "U8", "1,1", "N", what="control")
    server.create(p, "enum(Off, Slow, Fast)", "1,1", "Mode", what="control")
    server.create(p, "cluster(DBL, string)", "1,1", "G", what="indicator")
    assert props == [((p + "%Control|N", "Representation", "8", "I32"), {"cls": "Numeric"}),
                     ((p + "%Control|Mode", "Strings[]", "[Off, Slow, Fast]", "string[]"), {"cls": "Enum"}),
                     ((p + "%Control|G", "Indicator", "true"), {"cls": "Cluster"})]


@pytest.mark.parametrize("arg,names", [
    ("a, Default, b", ["a, Default", "b"]),
    ("a, default", ["a, Default"]),
])
def test_frame_names(arg, names):
    assert server._frame_names(arg) == names


@pytest.mark.parametrize("arg", ["Default, a", "Default", ""])
def test_frame_names_rejects_default_without_name(arg):
    with pytest.raises(ValueError):
        server._frame_names(arg)


def test_encode_i64_exact_and_unsigned_negative():
    xml = _getval_xml([6, 16388, 1], "0000000000000000")
    assert "<Val>0020000000000001</Val>" in server._encode(xml, "9007199254740993")
    with pytest.raises(ValueError):
        server._encode(_getval_xml([6, 16391, 1], "00000000"), "-1")


def test_decode_never_raises():
    weird = _getval_xml([6, 16448, 1, 2], "zz")
    assert server._decode(weird) == weird


def test_raw_write_verb_any_case(calls):
    with pytest.raises(PermissionError):
        server.raw("Place", "/etc/a.vi", "Add", "1,1")


def test_move_runs_props_vi(calls, monkeypatch, tmp_path):
    rec = []
    monkeypatch.setattr(server, "set_value", lambda t, v, fmt="dec": rec.append((t.split("|")[-1], v)) or "ok")
    monkeypatch.setattr(server, "run", lambda p, seconds=1.0: rec.append(("run", seconds)) or "ran")
    monkeypatch.setattr(server, "open", lambda p: rec.append(("open", Path(p).name)) or "opened")
    monkeypatch.setattr(server, "get_value", lambda t: " (string)")
    vi = str(tmp_path / "a.vi")
    server.move(vi + "%Control|K", 300, 200)
    assert rec == [("open", "Props.vi"), ("target", vi + "%Control|K"), ("x", "300"), ("y", "200"), ("run", 1.0)]
    monkeypatch.setattr(server, "get_value", lambda t: "Error 1055 ... (string)")
    with pytest.raises(RuntimeError, match="1055"):
        server.move(vi + "%Control|K", 1, 1)
    with pytest.raises(PermissionError):
        server.move("/etc/a.vi%Control|K", 1, 1)


def test_chart_scale_and_legend_use_helpers(calls, monkeypatch, tmp_path):
    rec = []
    monkeypatch.setattr(server, "_helper", lambda name, **kw: rec.append((name, kw)) or "ok")
    t = str(tmp_path / "a.vi") + "%Control|Chart"
    server.chart_scale(t, 0, 100)
    server.chart_scale(t, 0, 1, autoscale=True)
    server.legend(t, "SP, PV")
    assert rec == [("Chart.vi", {"target": t, "ymin": "0", "ymax": "100", "autoscale": "0"}),
                   ("Chart.vi", {"target": t, "ymin": "0", "ymax": "1", "autoscale": "2"}),
                   ("Legend.vi", {"target": t, "names": "SP, PV"})]
    with pytest.raises(PermissionError):
        server.legend("/etc/a.vi%Control|C", "a")
    with pytest.raises(ValueError):
        server.chart_scale(t, 5, 1)


def test_legend_falls_back_to_graph_helper(calls, monkeypatch, tmp_path):
    rec = []

    def helper(name, **kw):
        rec.append(name)
        if name == "Legend.vi":
            raise RuntimeError("ERROR 1057: To More Specific Class in Legend.vi")
        return "ok"
    monkeypatch.setattr(server, "_helper", helper)
    server.legend(str(tmp_path / "a.vi") + "%Control|G", "a, b")
    assert rec == ["Legend.vi", "LegendGraph.vi"]


def test_create_2d_constant_goes_through_a_typedef(monkeypatch, tmp_path):
    done = []
    monkeypatch.setattr(server, "PROPS", tmp_path)
    monkeypatch.setattr(server, "new_typedef", lambda p, t, l: done.append(("typedef", Path(p).name, t)))
    monkeypatch.setattr(server, "_done", lambda vi: None)
    monkeypatch.setattr(server, "_create", lambda *a: done.append(("create", a[3], a[6])))
    monkeypatch.setattr(server, "invoke", lambda t, m, *a: done.append((m, t.split("|")[-1])))
    server.create(str(tmp_path / "a.vi"), "DBL[][]", "1,1", "X")
    assert done == [("typedef", "TD_DBL__X.ctl", "DBL[][]"), ("create", "constant", "X"), ("Replace", "X"),
                    ("Disconnect From Typedef", "X")]


@pytest.mark.parametrize("value, type", [("true", "bool"), ("2.5", "DBL"), ("-3", "DBL"), ("Speed", "string"),
                                         ("[1, 2.5]", "DBL[]"), ("[Off, On]", "string[]")])
def test_set_prop_guesses_value_type(value, type):
    assert server._value_type(value, "auto") == type
    assert server._value_type(value, "U32") == "U32"


@pytest.mark.parametrize("kind, label, part, cls", [("Digital", "N", "%Control|", "Digital"),
                                                    ("Enum", "E", "%Control|", "Enum"),
                                                    ("WaveformChart", "C", "%Control|", "GraphChart"),
                                                    ("Picture", "P", "%Control|", "Control"),
                                                    ("WhileLoop", "L1", "%GObject|", "Structure"),
                                                    ("Function", "A1", "%GObject|", "Node"),
                                                    ("Wire", "W", "%GObject|", "GObject"),
                                                    ("DigitalNumericConstant", "K", "%GObject|", "NumericConstant")])
def test_set_prop_class_from_analyze(monkeypatch, tmp_path, kind, label, part, cls):
    monkeypatch.setattr(server, "analyze", lambda vi, p="": f"verb=analyze\n3: {kind} [{label}] UID: 9, POS: 1,1")
    monkeypatch.setattr(server, "TPL", tmp_path)  # no template named after the class itself
    assert server._class(str(tmp_path / "a.vi") + part + label) == cls


def test_set_prop_prefers_exact_class_template(monkeypatch, tmp_path):
    (tmp_path / "Table.vi").write_text("x")
    monkeypatch.setattr(server, "TPL", tmp_path)
    monkeypatch.setattr(server, "analyze", lambda vi, p="": "3: Table [T] UID: 9")
    assert server._class(str(tmp_path / "a.vi") + "%Control|T") == "Table"


def test_set_prop_unknown_label(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "analyze", lambda vi, p="": "3: Digital [N] UID: 9")
    with pytest.raises(ValueError, match="no object labelled"):
        server._class(str(tmp_path / "a.vi") + "%Control|X")


def test_set_prop_bare_vi_path_is_the_vi(tmp_path):
    assert server._class(str(tmp_path / "a.vi")) == "VI"


def test_restore_puts_backup_back(calls, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "close", lambda p: "closed")
    (tmp_path / "a.vi").write_text("new")
    (tmp_path / "a.bak.vi").write_text("old")
    server.restore(str(tmp_path / "a.vi"))
    assert (tmp_path / "a.vi").read_text() == "old"
    assert (tmp_path / "a.before-restore.vi").read_text() == "new"
    assert not (tmp_path / "a.bak.vi").exists()


def test_bridge_restarts_once_when_unreachable(monkeypatch):
    replies = iter(["ERROR: Bridge.vi not reachable on 127.0.0.1:6340 (...)", "ok"])
    monkeypatch.setattr(server, "send", lambda *a: next(replies))
    started = []
    monkeypatch.setattr(server, "start_bridge", lambda: started.append(1))
    assert server._call("analyze", "x.vi") == "ok" and started == [1]


def test_configure_node_refuses_other_objects(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "analyze", lambda vi, p="": "3: Function [A1] UID: 9")
    monkeypatch.setattr(server.runner, "conflict", lambda p: None)
    monkeypatch.setattr(server, "ALLOWED", [tmp_path])
    with pytest.raises(ValueError, match="not a Property or Invoke"):
        server.configure_node(str(tmp_path / "a.vi") + "%GObject|A1", "Value")


def test_new_project_lists_files_relative_to_the_project(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "ALLOWED", [tmp_path])
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a & b.vi").write_text("x")
    server.new_project(str(tmp_path / "p.lvproj"), [str(tmp_path / "sub" / "a & b.vi")])
    text = (tmp_path / "p.lvproj").read_text(encoding="utf-8")
    assert '<Item Name="a &amp; b.vi" Type="VI" URL="../sub/a &amp; b.vi"/>' in text
    with pytest.raises(FileNotFoundError):
        server.new_project(str(tmp_path / "p.lvproj"), [str(tmp_path / "missing.vi")])


def test_create_2d_panel_array_sets_dimensions(calls, monkeypatch, tmp_path):
    p = str(tmp_path / "a.vi")
    props = []
    monkeypatch.setattr(server, "set_prop", lambda *a, **k: props.append((a, k)))
    server.create(p, "DBL[][]", "1,1", "M", what="control")
    assert props == [((p + "%Control|M", "Number Of Dimensions", "2", "I32"), {"cls": "Array"})]


def test_new_vi_refuses_ctl(calls, tmp_path):
    with pytest.raises(ValueError, match="new_typedef"):
        server.new_vi(str(tmp_path / "t.ctl"))
    assert calls == []


def test_guard_refuses_when_labview_returns_another_file(monkeypatch, tmp_path):
    monkeypatch.setattr(server.runner, "conflict", lambda p: None)
    (tmp_path / "sub.vi").write_text("x")
    monkeypatch.setattr(server, "_get_prop", lambda t, prop, cls="auto": 'VI Path = "/elsewhere/sub.vi" (Path)')
    with pytest.raises(RuntimeError, match="/elsewhere/sub.vi is in LabVIEW's memory"):
        server._guard(str(tmp_path / "sub.vi"))
    monkeypatch.setattr(server, "_get_prop", lambda t, prop, cls="auto": f'VI Path = "{t}" (Path)')
    server._guard(str(tmp_path / "sub.vi"))  # the same file: fine, and checked only once
    assert tmp_path / "sub.vi" in server._verified


def test_set_prop_refuses_control_vi_type(calls, tmp_path):
    with pytest.raises(ValueError, match="Control Editor"):
        server.set_prop(str(tmp_path / "T.ctl"), "Control VI Type", "2")
    assert calls == []


def test_note_sets_text_and_position(calls, monkeypatch, tmp_path):
    done = []
    monkeypatch.setattr(server, "_new_object_vi", lambda *a: tmp_path / "Note.vi")
    for name in ("open", "_done"):
        monkeypatch.setattr(server, name, lambda *a: None)
    monkeypatch.setattr(server, "set_value", lambda t, v, f: done.append((t.rpartition("|")[2], v)))
    monkeypatch.setattr(server, "_helper", lambda vi, **kw: done.append(kw["target"]))
    server.note(str(tmp_path / "a.vi"), "hi", "30,40")
    assert done == [("ST", str(server.STYLES["free label"])), ("V", "hi"), ("P", "c:(30, 40)"), str(tmp_path / "a.vi")]


def test_insert_rewires_through_the_node(calls, monkeypatch, tmp_path):
    done = []
    line = ('Wire: label:"" broken: 0  UID:9->  x+y(UID:1) [][Function] of Node{ UID:2, Label: A} -->\t'
            'Y(UID:3) [Y][TopLevelDiagram] of Node{ UID:4, Label: };')
    monkeypatch.setattr(server, "wires", lambda vi: line)
    monkeypatch.setattr(server, "terms", lambda vi, label: "Term[0] UID: 1, name='x+y', isSource: 1")
    monkeypatch.setattr(server, "delete", lambda vi, what, cls: done.append(what))
    monkeypatch.setattr(server, "wire", lambda vi, labels, t: done.append((labels, t)))
    server.insert(str(tmp_path / "a.vi"), "A", "Y", "M", "n|1", "n|0")
    assert done == ["U:9", ("A|M", "n|0|n|1"), ("M|Y", "n|0|c|0")]


def test_insert_keeps_the_other_branches(calls, monkeypatch, tmp_path):
    done = []
    line = ('Wire: label:"" broken: 0  UID:92->  A(UID:51) [][DigitalNumericConstant] of Node{ UID:52, Label: A} -->\t'
            'Y1(UID:74) [Y1][TopLevelDiagram] of Node{ UID:3, Label: };\tY2(UID:89) [Y2][TopLevelDiagram] of Node{ UID:3, Label: };')
    monkeypatch.setattr(server, "wires", lambda vi: line)
    monkeypatch.setattr(server, "delete", lambda vi, what, cls: done.append(what))
    monkeypatch.setattr(server, "wire", lambda vi, labels, t: done.append((labels, t)))
    server.insert(str(tmp_path / "a.vi"), "A", "Y1", "M", "n|1", "n|0")
    assert done == ["U:92", ("A|M", "c|0|n|1"), ("M|Y1", "n|0|c|0"), ("A|Y2", "c|0|c|0")]


def test_to_page_finds_the_uid_and_fills_the_helper(calls, monkeypatch, tmp_path):
    done = []
    monkeypatch.setattr(server, "analyze", lambda vi, part="": "1: TabControl [T] UID: 43, POS\n2: String [S] UID: 114, POS")
    monkeypatch.setattr(server, "_page_move_vi", lambda: tmp_path / "MoveToPage.vi")
    for name in ("open", "_done"):
        monkeypatch.setattr(server, name, lambda *a: None)
    monkeypatch.setattr(server, "set_value", lambda t, v, f: done.append((t.rpartition("|")[2], v)))
    monkeypatch.setattr(server, "_helper", lambda vi, **kw: done.append(kw["target"]))
    server.to_page(str(tmp_path / "a.vi"), "S", "T", 1, "30,40")
    assert done == [("A0", "1"), ("A1", "c:(30, 40)"), ("A2", "0"), ("A3", "114"), f"{tmp_path / 'a.vi'}%Control|T"]
    with pytest.raises(ValueError):
        server.to_page(str(tmp_path / "a.vi"), "Nope", "T", 1, "0,0")


def test_set_value_opens_a_closed_vi_for_a_control(calls, monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(server.runner, "state", lambda path: "closed")
    monkeypatch.setattr(server, "open", lambda vi: opened.append(vi))
    server.set_value(str(tmp_path / "a.vi") + "%Control|N", "3", "XML")
    assert opened == [str(tmp_path / "a.vi")]


def test_new_class_creates_then_adds_each_member(calls, monkeypatch, tmp_path):
    done = []
    for f in ("a.vi", "b.vi"):
        (tmp_path / f).write_bytes(b"")
    monkeypatch.setattr(server, "invoke", lambda vi, m, *a, **kw: done.append((Path(vi).name, m)))
    server.new_class(str(tmp_path / "M.lvclass"), [str(tmp_path / "a.vi"), str(tmp_path / "b.vi")])
    assert done == [("a.vi", "LabVIEW Class:Create"), ("a.vi", "LabVIEW Class:Open"), ("a.vi", "Save:Instrument"),
                    ("b.vi", "LabVIEW Class:Open"), ("b.vi", "Save:Instrument")]


def test_open_starts_labview_when_it_is_down(calls, monkeypatch, tmp_path):
    started = []
    (tmp_path / "a.vi").write_bytes(b"")
    monkeypatch.setattr(server.runner, "running", lambda: bool(started))
    monkeypatch.setattr(server, "start_bridge", lambda: started.append(1) or "started")
    monkeypatch.setattr(server.runner, "open_vi", lambda p: f"opened {p.name}")
    assert server.open(str(tmp_path / "a.vi")) == "opened a.vi" and started == [1]


def test_close_and_status_without_labview(calls, monkeypatch, tmp_path):
    (tmp_path / "a.vi").write_bytes(b"")
    monkeypatch.setattr(server.runner, "running", lambda: False)
    assert "not open" in server.close(str(tmp_path / "a.vi"))
    assert server.status(str(tmp_path / "a.vi")).endswith("closed")


def test_helper_stages_into_cache_outside_allowed_roots(monkeypatch, tmp_path):
    proj, cache = tmp_path / "projects", tmp_path / "cache"
    proj.mkdir()
    monkeypatch.setattr(server, "ALLOWED", [proj, cache])
    monkeypatch.setattr(server, "PROPS", cache / "props")
    assert not any(server.VENDOR.resolve().is_relative_to(a.resolve()) for a in server.ALLOWED)
    opened = []
    monkeypatch.setattr(server.runner, "open_vi", lambda p: opened.append(p) or "opened")
    monkeypatch.setattr(server.runner, "run", lambda p, s: "ran")
    monkeypatch.setattr(server, "_call", lambda verb, *a: "<Cluster><Val>1</Val><Val>16432</Val><Val>00000000</Val></Cluster>"
                        if verb == "getval" else "Errors list = ''" if verb == "errors" else "ok")
    (proj / "a.vi").write_bytes(b"vi")
    server.move(str(proj / "a.vi") + "%Control|K", 10, 20)
    assert opened == [cache / "props" / "Props.vi"] and (cache / "props" / "Props.vi").is_file()


def test_packaged_vendor_files_exist():
    for rel in ("Bridge.vi", "Props.vi", "PropSetup.vi", "gateway/Gateway.vi", "gateway/LICENSE",
                "tpl/TypeDef.ctl", "tpl/VI.vi", "tpl/read/RVI.vi"):
        assert (server.VENDOR / rel).is_file(), rel
