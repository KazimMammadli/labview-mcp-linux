"""MCP tools for LabVIEW: Gateway.vi verbs via Bridge.vi, plus catalog search, run/open/close and helpers."""
import functools
import json
import logging
import re
import struct
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from lvmcp import catalog, lv_flat, runner, safety, types
from lvmcp.client import send

ALLOWED = [Path("~/Projects"), Path("~/.cache/lvmcp-spike")]
VERBS_FILE = Path(__file__).with_name("verbs.json")
# palette name -> style code (byName, see vendor/gateway/LICENSE)
STYLES = {k.lower(): v for k, v in json.loads(Path(__file__).with_name("style_codes.json").read_text()).items()}


WRITE_VERBS = ("newvi", "place", "wire", "delete", "loop", "setval", "connector", "BD", "case")
GATEWAY_TYPES = ("numctl", "numind", "strctl", "strind", "numconst", "strconst", "add", "multiply")
GUIDE = Path(__file__).with_name("guide.md")
log = logging.getLogger(__name__)


def _call(*fields: str) -> str:
    out = send(*fields)
    if out.lstrip().startswith("ERROR"):
        raise RuntimeError(out)
    return out


TARGETS = ("|BD", "|FP", "|Other")  # Gateway resolver: <vi>[|BD|FP|Other]%Class|Label


def _split(vi_path: str) -> tuple[str, str]:
    """(file path, the rest: |BD/|FP target and %Class|Label resolver)."""
    base, sep, resolver = vi_path.partition("%")
    target = next((t for t in TARGETS if base.endswith(t)), "")
    return base[:len(base) - len(target)], target + sep + resolver


def _guard(vi_path: str) -> None:
    if base := _split(vi_path)[0]:
        if why := runner.conflict(Path(base).expanduser().resolve()):
            raise RuntimeError(why)


def _write(verb: str, vi_path: str, *args: str) -> str:
    base, rest = _split(vi_path)
    p = safety.check_path(base, ALLOWED)
    _guard(str(p))
    safety.backup_once(p)
    target = str(p) + rest
    return _call(verb, "", target) if verb == "newvi" else _call(verb, target, *args)


# type code (low byte of the 2nd type-string word) -> (struct format, name)
SCALARS = {0x01: (">b", "I8"), 0x02: (">h", "I16"), 0x03: (">i", "I32"), 0x04: (">q", "I64"),
           0x05: (">B", "U8"), 0x06: (">H", "U16"), 0x07: (">I", "U32"), 0x08: (">Q", "U64"),
           0x09: (">f", "SGL"), 0x0A: (">d", "DBL"), 0x21: ("?", "boolean")}


def _decode(reply: str) -> str:
    vals = re.findall(r"<Val>([^<]*)</Val>", reply)
    if not reply.startswith("<Cluster>") or len(vals) < 3:
        return reply
    try:
        code, data = int(vals[1]) & 0xFF, bytes.fromhex(vals[-1])
        if code == 0x30 and len(data) >= 4:
            return data[4:4 + int.from_bytes(data[:4])].decode("utf-8", "replace") + " (string)"
        if code in SCALARS:
            fmt, name = SCALARS[code]
            (v,) = struct.unpack(fmt, data[:struct.calcsize(fmt)])
            return f"{v:.7g} ({name})" if name == "SGL" else f"{v} ({name})"
        typ, data_hex = lv_flat.unwrap_xml(reply)  # arrays, clusters, enums, ...
        td, _ = lv_flat.parse_td(lv_flat.i16_bytes(typ), 0)
        value, _ = lv_flat.dec_data(td, bytes.fromhex(data_hex), 0)
        return f"{lv_flat.fmt(value)} ({td.kind()})"
    except Exception:  # unexpected data: hand the raw reply over
        pass
    return reply


def ping() -> str:
    """Check that LabVIEW and Bridge.vi answer."""
    return _call("ping")


def new_vi(path: str) -> str:
    """Create and save a new empty VI at `path`."""
    return _write("newvi", path)


def _place_type(type: str) -> str:
    crashers = {n.lower() for n, why in catalog.PLACEABLE.items() if "crashed" in str(why)}
    if type.lower() in crashers or type.lower() + " #1" in crashers:
        raise ValueError(f"{type!r} crashed LabVIEW when placed by script; not placing it")
    if code := STYLES.get(type.lower()) or STYLES.get(type.lower() + " #1"):
        return f"any:{code}"
    if type.startswith(("any:", "function:")) or type.lower() in GATEWAY_TYPES:
        return type
    if Path(type).is_absolute():
        return "any:0" + type  # a subVI by path
    if vi := catalog.resolve_vi(type):  # a library VI by name, e.g. "Simple Error Handler"
        return f"any:0{vi}"
    return type


def place(vi_path: str, type: str, location: str, label: str = "") -> str:
    """Place an object. type: palette name (`While Loop`, `Add`, `Wait (ms)`), a library VI name (`Simple Error
    Handler`, see `find`), a subVI path, or `any:<style code>`. location `x,y` or `x,y,w,h` (w,h needed for structures,
    growable nodes and front-panel objects). vi_path may end with `%Class|Label` to place inside a structure, e.g.
    `a.vi%WhileLoop|L1` or `a.vi%GObject|CS1%Case#|0`."""
    return _write("place", vi_path, _place_type(type), location, label or "-")


def wire(vi_path: str, labels: str, terminals: str) -> str:
    """Wire `srcLabel|dstLabel` using `srcKind|srcIdx|dstKind|dstIdx`.
    Kinds: c = control/indicator/constant, n = node terminal Terms[idx] (outputs may come first: Wait (ms) is n|0 out, n|1 in),
    i = loop iteration terminal, st1 = While Loop stop terminal (dst only, e.g. `c|0|st1|0`).
    A wire crossing a loop border makes an auto-indexed tunnel: set it Regular with `loop`."""
    return _write("wire", vi_path, labels, terminals)


def _encode(xml: str, value: str) -> str:
    """Put `value` into a getval reply so setval can take it as XML."""
    vals = re.findall(r"<Val>([^<]*)</Val>", xml)
    if not xml.startswith("<Cluster>") or len(vals) < 3:
        raise RuntimeError(f"unexpected getval reply: {xml[:200]}")
    code = int(vals[1]) & 0xFF
    if code == 0x30:
        raw = value.encode()
        data = len(raw).to_bytes(4) + raw
    elif code == 0x21:
        data = b"\x01" if value.strip().lower() in ("1", "true", "t", "yes", "on") else b"\x00"
    elif code in SCALARS:
        fmt, name = SCALARS[code]
        try:  # int() keeps I64/U64 exact; float() only for values written with a point or exponent
            v = float(value) if name in ("SGL", "DBL") else int(value) if value.strip().lstrip("+-").isdigit() \
                else int(float(value))
            data = struct.pack(fmt, v)
        except (ValueError, struct.error) as e:
            raise ValueError(f"{value!r} does not fit {name}: {e}") from None
    else:  # arrays, clusters, enums: expression grammar of lv_flat ([1,2], c:(1, s:text), b:true)
        typ, _ = lv_flat.unwrap_xml(xml)
        td, _ = lv_flat.parse_td(lv_flat.i16_bytes(typ), 0)
        return lv_flat.wrap_xml(typ, lv_flat.enc_data(td, lv_flat.parse_expr(value)).hex())
    head, _, tail = xml.rpartition(f"<Val>{vals[-1]}</Val>")
    return " ".join((head + f"<Val>{data.hex().upper()}</Val>" + tail).split())  # the wire protocol is one line


def set_value(target: str, value: str, fmt: str = "dec") -> str:
    """Set a constant or control value. target `a.vi%NumericConstant|N` (class without spaces) or `a.vi%Control|SP`
    for a front-panel control (sets its live value while the VI is open). fmt dec|frc|str|bool|XML, or `expr` for any
    type: `[1, 2, 3]` (array), `c:(1.5, s:text, b:true)` (cluster), numbers, `s:text`."""
    if ("%Control|" in target and fmt != "XML") or fmt == "expr":  # written from a getval-shaped XML
        _guard(target)
        return _write("setval", target, _encode(_call("getval", target), value), "XML")
    return _write("setval", target, value, fmt)


def get_value(target: str) -> str:
    """Read a constant or control value, e.g. `2.5 (DBL)`. target `a.vi%Class|Label` (`Control|Out` for FP objects).
    Controls/indicators give the live value while the VI is open in LabVIEW. Arrays/clusters decode to [..]/{..}."""
    _guard(target)
    return _decode(_call("getval", target))


def delete(vi_path: str, target: str, cls: str = "GObject") -> str:
    """Delete an object. target `L:<label>` or `U:<uid>`; cls `GObject` (any) or `Wire`."""
    return _write("delete", vi_path, cls, target)


def loop(target: str, action: str, mode: str = "", label: str = "") -> str:
    """Edit a loop. target `a.vi%WhileLoop|L1`. action `addSR` (mode = y position) or `tunnel:<idx>`/`tunnel:U<uid>`
    (mode -2 count, -1 status, 0 Regular, 1 Auto Index)."""
    return _write("loop", target, action, mode, label)


def cleanup(vi_path: str) -> str:
    """Run Block Diagram Clean Up."""
    return _write("BD", vi_path, "CleanUp")


def analyze(vi_path: str, part: str = "") -> str:
    """List objects (labels, UIDs, positions) of a VI's block diagram, or of its front panel with part `FP`."""
    _guard(vi_path)
    return _call("analyze", vi_path, part) if part else _call("analyze", vi_path)


def wires(vi_path: str) -> str:
    """List wires of a VI, including broken ones."""
    _guard(vi_path)
    return _call("wires", vi_path)


def errors(vi_path: str) -> str:
    """List compile errors of a VI."""
    _guard(vi_path)
    return _call("errors", vi_path)


def _vi_file(vi_path: str) -> Path:
    p = safety.check_path(vi_path, ALLOWED)
    if p.suffix != ".vi" or not p.is_file():
        raise FileNotFoundError(f"no .vi file at {p}")
    _guard(str(p))
    return p


def open(vi_path: str) -> str:
    """Open a VI's front panel in Bridge's LabVIEW without running it (to watch edits live)."""
    return runner.open_vi(_vi_file(vi_path))


def run(vi_path: str, seconds: float = 1.0) -> str:
    """Run a VI in LabVIEW (opens its front panel, Ctrl+R); after `seconds` (0-600) abort it if still running
    (0 = leave running). Refuses a VI with compile errors. Read results with get_value(`a.vi%Control|<indicator>`)."""
    if not 0 <= seconds <= 600:
        raise ValueError("seconds must be between 0 and 600")
    p = _vi_file(vi_path)
    try:
        out = errors(str(p))
    except RuntimeError as e:
        if "ERROR 1073" not in str(e):
            raise
        out = "Errors list = ''"  # 1073: LabVIEW refuses Get Errors because the VI runs, so it compiled
    if "Errors list = ''" not in out:
        raise RuntimeError(f"{p.name} has errors, not running it: {out}")
    return runner.run(p, seconds)


def close(vi_path: str) -> str:
    """Close a VI that is open in LabVIEW (aborts it first). Needed before new_vi reuses the name of an open VI."""
    return runner.close(safety.check_path(vi_path, ALLOWED))


def save_defaults(vi_path: str) -> str:
    """Make the current control values (e.g. set with set_value) the VI's saved defaults. The VI must be open."""
    p = _vi_file(vi_path)
    _helper("Defaults.vi", target=str(p))
    return f"saved current values of {p.name} as defaults"


def start_bridge() -> str:
    """Start LabVIEW with vendor/Bridge.vi and run it (use when tools report that Bridge.vi is not reachable)."""
    return runner.start_bridge(Path(__file__).resolve().parents[1] / "vendor" / "Bridge.vi")


# element styles per type code, for constants / controls / indicators (numbers on panels are DBL)
ELEMENT = {
    "constant": {"num": "Numeric Constant", 0x21: "False Constant", 0x30: "String Constant",
                 0x40: "Array (block diagram constant)", 0x50: "Cluster Constant"},
    "control": {"num": "Numeric Control (modern)", 0x21: "Push Button", 0x30: "String Control (modern)",
                0x40: "Array (modern)", 0x50: "Cluster (modern)"},
    "indicator": {"num": "Numeric Indicator (modern)", 0x21: "Round LED (modern)", 0x30: "String Indicator (modern)",
                  0x40: "Array (modern)", 0x50: "Cluster (modern)"},
}


def _check_creatable(td, what: str) -> None:
    if td.code == 0x40 and td.info["ndims"] != 1:
        raise ValueError("create builds 1D arrays only (the array shell starts with one dimension)")
    if td.code in (0x40, 0x50):
        for child in td.children:
            _check_creatable(child, what)
    elif td.code not in (0x21, 0x30, 0x0A) and not (what == "constant" and td.code == 0x03):
        raise ValueError(f"create makes DBL, bool, string{', I32' if what == 'constant' else ''} elements "
                         f"(panel numbers are DBL); not {td.kind()}")


def _create(vi: str, owner: str, td, what: str, x: int, y: int, label: str) -> None:
    style = ELEMENT[what].get(td.code, ELEMENT[what]["num"])
    if td.code == 0x40:
        place(owner, style, f"{x},{y},100,60", label)
        _create(vi, f"{owner}%GObject|{label}", td.children[0], what, 5, 5, label + "_e")
    elif td.code == 0x50:
        place(owner, style, f"{x},{y},160,{10 + 40 * len(td.children)}", label)
        for i, child in enumerate(td.children):
            _create(vi, f"{owner}%GObject|{label}", child, what, 5, 5 + 40 * i, f"{label}_{i}")
    else:
        place(owner, style, f"{x},{y}," + ("40,20" if what == "constant" else "80,30"), label)
        if what == "constant" and td.code == 0x0A:  # a numeric constant starts as I32
            set_value(f"{vi}%NumericConstant|{label}", "0", "frc")


def create(vi_path: str, type: str, location: str, label: str, what: str = "constant") -> str:
    """Create a constant, control or indicator, including arrays and clusters of DBL, bool and string (I32 too for
    constants): `DBL[]`, `cluster(DBL, string)`, `cluster(DBL[], bool)[]`. Builds the array/cluster shell and its
    elements (labels `<label>_e`, `<label>_0`, `<label>_1`, ...). Set values afterwards with set_value fmt `expr`.
    location `x,y`; front-panel objects (control/indicator) go on the panel's top level."""
    if what not in ELEMENT:
        raise ValueError(f"what must be one of {sorted(ELEMENT)}")
    x, y = (int(v) for v in location.split(",")[:2])
    td = types.tree(type)
    _check_creatable(td, what)
    _create(vi_path, vi_path + ("|BD" if what == "constant" else "|FP"), td, what, x, y, label)
    return f"created {what} {label}: {type}"


VENDOR = Path(__file__).resolve().parents[1] / "vendor"


def _helper(name: str, **inputs: str) -> str:
    """Run a vendor helper VI (property writes the Gateway lacks): string controls in, `result` = error text or ""."""
    vi = VENDOR / name
    open(str(vi))  # control values only live in an open VI; set them there, then run it
    for control, value in inputs.items():
        set_value(f"{vi}%Control|{control}", value)
    run(str(vi), 1.0)
    err = get_value(f"{vi}%Control|result").removesuffix(" (string)").strip()
    if err:
        raise RuntimeError(err)
    return "ok"


def move(target: str, x: int, y: int) -> str:
    """Move an existing object, e.g. `a.vi%Control|Weather` (front panel) or `a.vi%GObject|L1` (diagram), to x,y and
    save the VI. Runs vendor/Props.vi in LabVIEW (a few seconds)."""
    _target_allowed(target)
    _helper("Props.vi", target=target, x=str(x), y=str(y))
    return f"moved {target.rpartition('|')[2]} to {x},{y}"


def _target_allowed(target: str) -> None:
    safety.check_path(_split(target)[0], ALLOWED)
    _guard(target)


def chart_scale(target: str, ymin: float, ymax: float, autoscale: bool = False) -> str:
    """Set a chart's or graph's Y scale (`a.vi%Control|Chart`): fixed ymin..ymax, or autoscale=True for continuous
    autoscaling. Saves the VI (runs vendor/Chart.vi)."""
    if ymin >= ymax:
        raise ValueError("ymin must be below ymax")
    _target_allowed(target)
    _helper("Chart.vi", target=target, ymin=str(ymin), ymax=str(ymax), autoscale="2" if autoscale else "0")
    return f"Y scale of {target.rpartition('|')[2]}: " + ("autoscale" if autoscale else f"{ymin}..{ymax}")


def legend(target: str, names: str) -> str:
    """Name the plots of a waveform chart, waveform graph or XY graph and show one legend row per name: names
    `SP, PV`. Saves the VI (runs vendor/Legend.vi or LegendGraph.vi)."""
    _target_allowed(target)
    try:
        _helper("Legend.vi", target=target, names=names)  # waveform charts
    except RuntimeError as e:
        if "1057" not in str(e):  # 1057: not a chart; graphs have their own legend properties
            raise
        _helper("LegendGraph.vi", target=target, names=names)  # waveform and XY graphs
    return f"legend of {target.rpartition('|')[2]}: {names}"


def find(query: str, limit: int = 30) -> str:
    """Search everything LabVIEW offers: palette objects (functions, structures, controls; placed by name) and the
    ~15k library VIs in vi.lib/instr.lib plus examples. Returns `name | kind | how to use`."""
    hits = catalog.search(query, limit)
    return "\n".join(f"{n} | {k} | {r}" for n, k, r in hits) or f"nothing matches {query!r}"


def terms(vi_path: str, label: str = "") -> str:
    """Terminals of a placed node (`label`), with index, name, direction (isSource) and wire state. Without `label`,
    the connector pane of the VI file itself (cell = Terms[] index when it is used as a subVI)."""
    target = f"{vi_path}%GObject|{label}" if label else vi_path
    _guard(target)
    return _call("getNode", target, "terms")


def connector(vi_path: str, label: str, cell: int) -> str:
    """Put front-panel control/indicator `label` on connector-pane `cell` (0-11 on the default 4x2x2x4 pane) so the
    VI works as a subVI; `label` "" disconnects the cell."""
    return _write("connector", vi_path, "", f"L:{label}" if label else "disconnect", str(cell))


STRING_ARRAY_TYPE = "26,16448,1,-1,-1,8,48,-1,-1,1875,29810,16754,29233"  # 1D array of string, as getval reports it


def _frame_names(arg: str) -> list[str]:
    """'red, green, Default, blue' -> ['red', 'green, Default', 'blue'] (Default marks the frame before it)."""
    names: list[str] = []
    for n in (p.strip() for p in arg.split(",")):
        if n.lower() == "default":
            if not names:
                raise ValueError("'Default' must follow a frame name, e.g. 'red, Default, green'")
            names[-1] += ", Default"
        elif n:
            names.append(n)
    if not names:
        raise ValueError("no frame names given")
    return names


def case(target: str, action: str, arg: str = "") -> str:
    """Case structure frames. target `a.vi%GObject|CS1`. action `getFrames`, `addFrame` (arg `<frame>,<1 after|0
    before>`), `delFrame` (arg frame index) or `setFrameNames` (arg comma-separated names, one per frame, matching
    the selector type; add `Default` to one name: `red, green, blue, Default`)."""
    if action == "getFrames":
        _guard(target)
        return _call("case", target, action, arg)
    if action == "setFrameNames":
        names = _frame_names(arg)
        data = len(names).to_bytes(4) + b"".join(len(n.encode()).to_bytes(4) + n.encode() for n in names)
        arg = lv_flat.wrap_xml(STRING_ARRAY_TYPE, data.hex())
    return _write("case", target, action, arg)


def guide(topic: str = "") -> str:
    """How to build VIs with these tools: rules, terminal orders and recipes learned on LabVIEW 2026. Read it before
    building. topic filters sections, e.g. `case`, `shift register`, `subvi`, `values`, `errors`."""
    sections = GUIDE.read_text().split("\n## ")
    if not topic:
        return GUIDE.read_text()
    hit = [sec for sec in sections[1:] if topic.lower() in sec.splitlines()[0].lower()]
    return "\n\n".join("## " + sec for sec in hit) or "topics: " + ", ".join(s.splitlines()[0] for s in sections[1:])


def batch(steps: list[dict]) -> str:
    """Run many tool calls in one request, in order: steps = [{"tool": "place", "args": {...}}, ...].
    Stops at the first failure and reports which step failed."""
    tools = {fn.__name__: fn for fn in REGISTERED if fn is not batch}
    out = []
    for i, step in enumerate(steps, 1):
        name = step.get("tool", "") if isinstance(step, dict) else ""
        try:
            args = step.get("args", {}) if isinstance(step, dict) else None
            if name not in tools or not isinstance(args, dict):
                raise ValueError(f"step must be {{'tool': <name>, 'args': {{...}}}}, got {step!r}"[:200])
            out.append(f"{i} {name}: ok {tools[name](**args)[:200]}")
        except Exception as e:
            out.append(f"{i} {name}: {type(e).__name__}: {e}")
            out.append(f"stopped at step {i} of {len(steps)}")
            break
    return "\n".join(out)


def raw(verb: str, vi_path: str = "", arg1: str = "", arg2: str = "", arg3: str = "") -> str:
    """Send any Gateway verb with its 5 fields (write verbs still go through the allow-list)."""
    if verb.lower() == "newvi":
        return _write(verb, arg1)
    if verb.lower() in {v.lower() for v in WRITE_VERBS}:
        return _write(verb, vi_path, arg1, arg2, arg3)
    _guard(vi_path)
    return _call(verb, vi_path, arg1, arg2, arg3)


TOOLS = {ping: "ping", new_vi: "newvi", place: "place", wire: "wire", set_value: "setval",
         get_value: "getval", delete: "delete", analyze: "analyze", wires: "wires",
         errors: "errors", loop: "loop", cleanup: "BD", open: None, run: None, close: None, save_defaults: None,
         start_bridge: None, move: None, chart_scale: None, legend: None, create: None, find: None, terms: "getNode", connector: "connector", case: "case", guide: None,
         batch: None, raw: None}

mcp = MCPServer("lv-mcp", instructions=(
    "Build and run LabVIEW VIs as text. Read `guide` first (terminal orders, wire kinds, recipes). Use `find` to look "
    "up functions and library VIs, `terms` to see a node's terminals before wiring, `batch` for many steps, and check "
    "every build with `wires` (no 'broken: 1') and `errors` (empty list). If Bridge is not reachable, call `start_bridge`."))
_implemented = json.loads(VERBS_FILE.read_text()) if VERBS_FILE.exists() else {}


def _reasons(fn):
    """MCP hides plain exception text from the client; ToolError passes the reason on."""
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if not isinstance(e, (RuntimeError, PermissionError, FileNotFoundError, ValueError)):
                log.exception("%s crashed", fn.__name__)  # keep the traceback for real bugs
            raise ToolError(f"{type(e).__name__}: {e}") from e
    return wrapped


REGISTERED = [fn for fn, verb in TOOLS.items() if verb is None or _implemented.get(verb, True)]
for fn in REGISTERED:
    mcp.tool()(_reasons(fn))

if __name__ == "__main__":
    mcp.run()
