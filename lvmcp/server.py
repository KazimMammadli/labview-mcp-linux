"""MCP tools for LabVIEW: Gateway.vi verbs via Bridge.vi, plus catalog search, run/open/close and helpers."""
import functools
import html
import json
import os
import logging
import re
import struct
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from lvmcp import catalog, config, lv_flat, runner, safety, types
from lvmcp.client import send

ALLOWED = [*config.ROOTS, config.CACHE]  # LVMCP_ROOTS, see lvmcp/config.py
VERBS_FILE = Path(__file__).with_name("verbs.json")
# palette name -> style code (byName, see lvmcp/vendor/gateway/LICENSE)
STYLES = {k.lower(): v for k, v in json.loads(Path(__file__).with_name("style_codes.json").read_text()).items()}


WRITE_VERBS = ("newvi", "place", "wire", "delete", "loop", "setval", "connector", "BD", "case")
GATEWAY_TYPES = ("numctl", "numind", "strctl", "strind", "numconst", "strconst", "add", "multiply")
GUIDE = Path(__file__).with_name("guide.md")
VENDOR = Path(__file__).with_name("vendor")
log = logging.getLogger(__name__)


def _call(*fields: str) -> str:
    out = send(*fields)
    if out.startswith("ERROR: Bridge.vi not reachable") and fields[0] != "ping":
        start_bridge()  # LabVIEW or Bridge stopped: bring it back once, then repeat the request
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


_verified: set[Path] = set()  # paths checked against the VI LabVIEW actually holds, once per session


def _guard(vi_path: str) -> None:
    if not (base := _split(vi_path)[0]):
        return
    p = Path(base).expanduser().resolve()
    if why := runner.conflict(p):
        raise RuntimeError(why)
    if p in _verified or p.is_relative_to(VENDOR) or p.is_relative_to(PROPS) or not p.is_file():
        return
    # LabVIEW holds one VI per name: opening `p` returns a same-named VI already in memory (a subVI of an open VI,
    # no window) instead. Ask the VI it returns where it lives.
    actual = re.search(r'= "(.*)" \(Path\)', _get_prop(str(p), "VI Path"))
    if actual and Path(actual.group(1)).resolve() != p:
        raise RuntimeError(f"{p.name} from {actual.group(1)} is in LabVIEW's memory (maybe as a subVI of an open "
                           f"VI); LabVIEW holds one VI per name, so this call would act on that VI. Close the VIs "
                           f"that use it first.")
    runner.remember(p)
    _verified.add(p)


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
    """Create and save a new empty VI at `path` (for a type definition `.ctl` use new_typedef)."""
    if Path(path).suffix == ".ctl":
        raise ValueError("Gateway saves a plain VI under a .ctl name; use new_typedef(path, type, label)")
    out = _write("newvi", path)
    _verified.add(Path(path).expanduser().resolve())  # just created here: nothing else can be loaded under it
    return out


def new_typedef(path: str, type: str, label: str) -> str:
    """Create a type definition `.ctl` holding one control of `type` (create() grammar: `enum(Idle, Run, Stop)`,
    `cluster(DBL, string)`, ...). Place it in VIs with place(vi + "|FP", path, "x,y", label): every instance is
    linked to the typedef (get_prop(..., "Is Typedef?"))."""
    p = safety.check_path(path, ALLOWED)
    if p.suffix != ".ctl":
        raise ValueError("path must end in .ctl")
    if p.exists():
        raise FileExistsError(f"{p.name} exists")
    _guard(str(p))
    p.write_bytes((TPL / "TypeDef.ctl").read_bytes())  # an empty control VI of type "typedef"
    _verified.add(p.resolve())
    create(str(p), type, "20,20", label, what="control")
    return f"created typedef {p.name} with {label}: {type}"


def _place_type(type: str) -> str:
    crashers = {n.lower() for n, why in catalog.PLACEABLE.items() if "crashed" in str(why)}
    if type.lower() in crashers or type.lower() + " #1" in crashers:
        raise ValueError(f"{type!r} crashed LabVIEW when placed by script; not placing it")
    if type.lower() == "free label":
        raise ValueError("Free Label: Gateway cannot create one; use note(vi_path, text, location)")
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
    `a.vi%WhileLoop|L1` or `a.vi%GObject|CS1%Case#|0`. Decorations (boxes, frames, lines) and panel labels have no
    label of their own; they are created without one."""
    ptype = _place_type(type)
    try:
        return _write("place", vi_path, ptype, location, label or "-")
    except RuntimeError as e:  # Gateway labels every new object; objects without a label fail with 1055
        base, rest = _split(vi_path)
        if "1055: Property Node in Gateway" not in str(e) or not ptype.startswith("any:") or rest not in ("", "|FP", "|BD"):
            raise
        x, y = (int(v) for v in location.split(",")[:2])
        _new_object(base, "GObject", "Position:Left", "I32", rest == "|FP", int(ptype[4:]), x, y, str(x))
        return f"place ok type={ptype} at {x},{y} (unlabelled: this kind of object has no label)"


def wire(vi_path: str, labels: str, terminals: str) -> str:
    """Wire `srcLabel|dstLabel` using `srcKind|srcIdx|dstKind|dstIdx`.
    Kinds: c = control/indicator/constant, n = node terminal Terms[idx] (outputs may come first: Wait (ms) is n|0 out, n|1 in),
    i = loop iteration terminal, st1 = While Loop stop terminal (dst only, e.g. `c|0|st1|0`).
    A wire crossing a loop border makes an auto-indexed tunnel: set it Regular with `loop`."""
    return _write("wire", vi_path, labels, terminals)


END = re.compile(r"(.*?)\(UID:\d+\) \[([^\]]*)\]\[([^\]]*)\] of \w+\{ UID:\d+, Label: ([^}]*)\}")


def _wire_list(text: str) -> list[tuple[str, tuple[str, str, str], list[tuple[str, str, str]]]]:
    """(wire UID, source, sinks) per wire in a `wires` reply; ends are (label, terminal name, class). A panel
    terminal has its label in brackets and the diagram as owner. A branched wire lists several sinks."""
    out = []
    for line in text.splitlines():
        m = re.match(r"Wire: .*?UID:(\d+)->\s*(.*?)-->(.*)", line)
        if not m:
            continue
        ends = [(label or own, name.strip(), cls) for name, own, cls, label in
                (e.groups() for e in END.finditer(m.group(2) + "\n" + m.group(3)))]
        if len(ends) >= 2:
            out.append((m.group(1), ends[0], ends[1:]))
    return out


def _term(vi_path: str, label: str, name: str, cls: str) -> str:
    """`kind|idx` of terminal `name` on `label` (class `cls` from a wires line)."""
    if "Constant" in cls or "Terminal" in cls or cls == "TopLevelDiagram":
        return "c|0"
    for m in re.finditer(r"Term\[(\d+)\][^,]*, name='([^']*)'", terms(vi_path, label)):
        if m.group(2) == name:
            return f"n|{m.group(1)}"
    raise ValueError(f"{label} has no terminal {name!r}")


def insert(vi_path: str, src: str, dst: str, node: str, node_in: str, node_out: str) -> str:
    """Put the already placed object `node` into the wire from `src` to `dst` (labels): the wire is replaced by
    src -> node_in and node_out -> dst (`n|idx` or `c|0`, see terms)."""
    lines = [w for w in _wire_list(wires(vi_path)) if w[1][0] == src and any(e[0] == dst for e in w[2])]
    if len(lines) != 1:
        raise ValueError(f"{len(lines)} wires from {src} to {dst}; need exactly one")
    uid, (_, src_name, src_cls), sinks = lines[0]
    src_t = _term(vi_path, src, src_name, src_cls)
    ends = {label: _term(vi_path, label, name, cls) for label, name, cls in sinks}
    delete(vi_path, "U:" + uid, "Wire")  # the whole wire, branches included
    wire(vi_path, f"{src}|{node}", f"{src_t}|{node_in}")
    wire(vi_path, f"{node}|{dst}", f"{node_out}|{ends.pop(dst)}")
    for label, t in ends.items():  # the other branches keep their source
        wire(vi_path, f"{src}|{label}", f"{src_t}|{t}")
    return f"{node} inserted between {src} and {dst}"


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
    for a front-panel control (its live value: the VI is opened first if it is closed, since a closed VI forgets it;
    save_defaults keeps it). fmt dec|frc|str|bool|XML, or `expr` for any type: `[1, 2, 3]` (array),
    `c:(1.5, s:text, b:true)` (cluster), numbers, `s:text`."""
    if "%Control|" in target:
        _ensure_labview()
    if "%Control|" in target and runner.state(Path(base := _split(target)[0]).expanduser()) == "closed":
        open(base)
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
    try:
        return _write("delete", vi_path, cls, target)
    except RuntimeError as e:
        if "Traverse" not in str(e) or not target.startswith("L:"):
            raise
        # a .ctl has no block diagram, so Gateway's search fails: delete the panel object through VI Server
        invoke(f"{_split(vi_path)[0]}%Control|{target[2:]}", "Delete", cls="Control")
        return "Delete ok"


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
    p = _vi_file(vi_path)
    _ensure_labview()
    return runner.open_vi(p)


def _ensure_labview() -> None:
    if not runner.running():
        start_bridge()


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


def status(vi_path: str) -> str:
    """Whether a VI is running, idle (open, not running) or closed in Bridge's LabVIEW."""
    p = _vi_file(vi_path)
    return f"{p.name}: {runner.state(p) if runner.running() else 'closed'}"


def close(vi_path: str, unsaved: str = "cancel") -> str:
    """Close a VI that is open in LabVIEW (aborts it first). Needed before new_vi reuses the name of an open VI.
    If it has unsaved changes (hand edits, typed values): `unsaved` "cancel" (default: keep it open and report),
    "save" or "discard"."""
    if unsaved not in runner.SAVE_DIALOG:
        raise ValueError(f"unsaved must be one of {sorted(runner.SAVE_DIALOG)}")
    p = safety.check_path(vi_path, ALLOWED)
    if not runner.running():
        return f"{p.name} is not open (LabVIEW is not running)"
    return runner.close(p, unsaved)


def save_defaults(vi_path: str) -> str:
    """Make the current control values (e.g. set with set_value) the VI's saved defaults. The VI must be open."""
    p = _vi_file(vi_path)
    _helper("Defaults.vi", target=str(p))
    return f"saved current values of {p.name} as defaults"


def start_bridge() -> str:
    """Start LabVIEW with Bridge.vi and run it (use when tools report that Bridge.vi is not reachable)."""
    return runner.start_bridge(VENDOR / "Bridge.vi")


# element styles per type code, for constants / controls / indicators (numbers on panels are DBL)
ELEMENT = {
    "constant": {"num": "Numeric Constant", 0x21: "False Constant", 0x30: "String Constant", 0x32: "Path Constant",
                 0x40: "Array (block diagram constant)", 0x50: "Cluster Constant"},
    "control": {"num": "Numeric Control (modern)", 0x21: "Push Button", 0x30: "String Control (modern)", 0x32: "File Path Control (modern)",
                0x40: "Array (modern)", 0x50: "Cluster (modern)"},
    "indicator": {"num": "Numeric Indicator (modern)", 0x21: "Round LED (modern)", 0x30: "String Indicator (modern)", 0x32: "File Path Indicator (modern)",
                  0x40: "Array (modern)", 0x50: "Cluster (modern)"},
}


# type code -> index of the Numeric class's Representation enum (Extended Precision, Double Precision, ...)
REPRESENTATION = {0x0B: 0, 0x0A: 1, 0x09: 2, 0x03: 3, 0x02: 4, 0x01: 5, 0x07: 6, 0x06: 7, 0x05: 8, 0x04: 12,
                  0x08: 13}


def _multidim(td) -> bool:
    return (td.code == 0x40 and td.info["ndims"] > 1) or any(_multidim(c) for c in td.children)


def _check_creatable(td, what: str) -> None:
    if td.code in (0x40, 0x50):
        for child in td.children:
            _check_creatable(child, what)
    elif td.code not in (0x21, 0x30, 0x32, 0x16, *REPRESENTATION):
        raise ValueError(f"create makes numbers, bool, string and enum elements; not {td.kind()}")


def _create(vi: str, owner: str, td, what: str, x: int, y: int, label: str) -> None:
    style = ELEMENT[what].get(td.code, ELEMENT[what]["num"])
    if td.code == 0x40:
        place(owner, style, f"{x},{y},100,60", label)
        _create(vi, f"{owner}%GObject|{label}", td.children[0], what, 5, 5, label + "_e")
        if td.info["ndims"] > 1:  # the shell starts with one dimension
            set_prop(f"{vi}%Control|{label}", "Number Of Dimensions", str(td.info["ndims"]), "I32", cls="Array")
    elif td.code == 0x50:
        place(owner, style, f"{x},{y},160,{10 + 40 * len(td.children)}", label)
        for i, child in enumerate(td.children):
            _create(vi, f"{owner}%GObject|{label}", child, what, 5, 5 + 40 * i, f"{label}_{i}")
    elif td.code == 0x16 and what == "constant":
        place(owner, "Enum Constant", f"{x},{y},60,20", label)
        items = ", ".join(td.info["items"])
        set_prop(f"{vi}%GObject|{label}", "Items[]", f"[{items}]", "string[]", cls="EnumConstant")
    elif td.code == 0x16:
        place(owner, "Enum (modern)", f"{x},{y},80,30", label)
        items = ", ".join(td.info["items"])
        set_prop(f"{vi}%Control|{label}", "Strings[]", f"[{items}]", "string[]", cls="Enum")
    else:
        place(owner, style, f"{x},{y}," + ("40,20" if what == "constant" else "80,30"), label)
        if what == "constant" and td.code == 0x0A:  # a numeric constant starts as I32
            set_value(f"{vi}%NumericConstant|{label}", "0", "frc")
        elif what == "constant" and td.code in REPRESENTATION and td.code != 0x03:
            set_prop(f"{vi}%GObject|{label}", "Representation", str(REPRESENTATION[td.code]), "I32",
                     cls="NumericConstant")
        elif what != "constant" and td.code in REPRESENTATION and td.code != 0x0A:  # panel numbers start as DBL
            set_prop(f"{vi}%Control|{label}", "Representation", str(REPRESENTATION[td.code]), "I32", cls="Numeric")


def create(vi_path: str, type: str, location: str, label: str, what: str = "constant") -> str:
    """Create a constant, control or indicator, including arrays and clusters: elements of any number type, bool,
    string or `enum(a, b)`. `U8`, `DBL[]`, `cluster(I32, string)`,
    `cluster(DBL[], bool)[]`, `DBL[][]`, or a typedef `.ctl` path (a constant linked to it). Builds the array/cluster shell and its
    elements (labels `<label>_e`, `<label>_0`, `<label>_1`, ...). Set values afterwards with set_value fmt `expr`.
    location `x,y`; front-panel objects (control/indicator) go on the panel's top level."""
    if what not in ELEMENT:
        raise ValueError(f"what must be one of {sorted(ELEMENT)}")
    x, y = (int(v) for v in location.split(",")[:2])
    if type.endswith(".ctl") and what == "constant":
        return _typedef_constant(vi_path, str(safety.check_path(type, ALLOWED + [config.LABVIEW_DIR])), x, y,
                                 label, f"created typedef constant {label}: {Path(type).name}")
    td = types.tree(type)
    _check_creatable(td, what)
    if what == "constant" and _multidim(td):  # only a typedef gives a 2D constant
        ctl = PROPS / f"TD_{re.sub(r'[^A-Za-z0-9]+', '_', type)}_{re.sub(r'[^A-Za-z0-9]+', '_', label)}.ctl"
        if not ctl.exists():  # one per label too, so the elements get the usual <label>_e / <label>_0 names
            new_typedef(str(ctl), type, label)
            _done(ctl)
        _typedef_constant(vi_path, str(ctl), x, y, label)
        invoke(f"{vi_path}%Constant|{label}", "Disconnect From Typedef")
        return f"created constant {label}: {type}"
    _create(vi_path, vi_path + ("|BD" if what == "constant" else "|FP"), td, what, x, y, label)
    if what == "indicator" and td.code in (0x40, 0x50):  # the shell stays a control until told otherwise
        set_prop(f"{vi_path}%Control|{label}", "Indicator", "true", cls="Array" if td.code == 0x40 else "Cluster")
    return f"created {what} {label}: {type}"


def _typedef_constant(vi_path: str, ctl: str, x: int, y: int, label: str, out: str = "") -> str:
    """A DBL constant `label` replaced by an instance of the typedef `ctl` (Replace keeps the label)."""
    _create(vi_path, vi_path + "|BD", types.tree("DBL"), "constant", x, y, label)
    invoke(f"{vi_path}%Constant|{label}", "Replace", {"path": ctl}, {"path": "path"})
    return out


def _helper(name: str, **inputs: str) -> str:
    """Run a vendor helper VI (property writes the Gateway lacks): string controls in, `result` = error text or ""."""
    if "/" not in name:
        vi = PROPS / name
        if not vi.exists():
            PROPS.mkdir(parents=True, exist_ok=True)
            vi.write_bytes((VENDOR / name).read_bytes())
    else:
        vi = Path(name)
    open(str(vi))  # control values only live in an open VI; set them there, then run it
    for control, value in inputs.items():
        set_value(f"{vi}%Control|{control}", value)
    run(str(vi), 1.0)
    err = get_value(f"{vi}%Control|result").removesuffix(" (string)").strip()
    if err:
        raise RuntimeError(err)
    return "ok"


def _done(vi: Path) -> None:
    """Close a generated helper after reading its results, so LabVIEW does not collect open windows."""
    try:
        close(str(vi), "discard")  # only control values changed: the helper file stays as built
    except RuntimeError as e:
        log.warning("could not close %s: %s", vi.name, e)


def move(target: str, x: int, y: int) -> str:
    """Move an existing object, e.g. `a.vi%Control|Weather` (front panel) or `a.vi%GObject|L1` (diagram), to x,y and
    save the VI. Runs Props.vi in LabVIEW (a few seconds)."""
    _target_allowed(target)
    _helper("Props.vi", target=target, x=str(x), y=str(y))
    return f"moved {target.rpartition('|')[2]} to {x},{y}"


def _target_allowed(target: str) -> None:
    safety.check_path(_split(target)[0], ALLOWED)
    _guard(target)


def chart_scale(target: str, ymin: float, ymax: float, autoscale: bool = False) -> str:
    """Set a chart's or graph's Y scale (`a.vi%Control|Chart`): fixed ymin..ymax, or autoscale=True for continuous
    autoscaling. Saves the VI (runs Chart.vi)."""
    if ymin >= ymax:
        raise ValueError("ymin must be below ymax")
    _target_allowed(target)
    _helper("Chart.vi", target=target, ymin=str(ymin), ymax=str(ymax), autoscale="2" if autoscale else "0")
    return f"Y scale of {target.rpartition('|')[2]}: " + ("autoscale" if autoscale else f"{ymin}..{ymax}")


def legend(target: str, names: str) -> str:
    """Name the plots of a waveform chart, waveform graph or XY graph and show one legend row per name: names
    `SP, PV`. Saves the VI (runs Legend.vi or LegendGraph.vi)."""
    _target_allowed(target)
    try:
        _helper("Legend.vi", target=target, names=names)  # waveform charts
    except RuntimeError as e:
        if "1057" not in str(e):  # 1057: not a chart; graphs have their own legend properties
            raise
        _helper("LegendGraph.vi", target=target, names=names)  # waveform and XY graphs
    return f"legend of {target.rpartition('|')[2]}: {names}"


TPL = VENDOR / "tpl"  # helper VIs per VI Server class: resolver -> To More Specific -> Property Node -> chained one
PROPS = config.CACHE / "props"
_methods_file = Path(__file__).with_name("methods.json")  # class -> long names (MethodList.vi)
METHODS = json.loads(_methods_file.read_text()) if _methods_file.exists() else {}
PROPERTIES = json.loads(Path(__file__).with_name("properties.json").read_text())  # class -> long names (PropList.vi)  # generated property writers, reused per class/property/type
# class in `analyze` output -> template class (first match wins); anything else is Control (panel) or GObject (diagram)
CLASS_OF = [("EnumConstant", "EnumConstant"), ("NumericConstant", "NumericConstant"), ("Constant", "Constant"), ("Enum", "Enum"), ("Ring", "Ring"), ("Digital", "Digital"), ("Multicolumn", "MulticolumnListbox"), ("ListBox", "ListBox"),
            ("Tree", "TreeControl"), ("TimeStamp", "AbsTime"), ("AbsTime", "AbsTime"), ("Knob", "Knob"), ("Slide", "Slide"), ("Tab", "TabControl"), ("Radio", "RadioButtonsControl"),
            ("Numeric", "Numeric"), ("ComboBox", "ComboBox"), ("String", "String"), ("Boolean", "Boolean"),
            ("Array", "Array"), ("Cluster", "Cluster"), ("Chart", "GraphChart"), ("Graph", "GraphChart"),
            ("EventStructure", "EventStructure"), ("Formula", "Formula"), ("Loop", "Structure"),
            ("Structure", "Structure"), ("Sequence", "Structure"),
            ("Function", "Node"), ("SubVI", "Node"), ("Property", "Node"),
            ("Invoke", "Node")]


def _class(target: str) -> str:
    """Template class for `a.vi%Control|N` / `a.vi%GObject|L1`, from the object's class in `analyze`."""
    base, rest = _split(target)
    if not rest:
        return "VI"  # a bare VI path: the VI itself
    label = rest.rpartition("|")[2]
    panel = "%Control|" in target or rest.startswith("|FP")
    for line in analyze(base, "FP" if panel else "").splitlines():
        m = re.match(r"\d+: (\w+) \[(.*)\] UID", line)
        if m and m.group(2) == label:
            if (TPL / f"{m.group(1)}.vi").exists():  # a template for exactly this class
                return m.group(1)
            return next((t for key, t in CLASS_OF if key in m.group(1)), "Control" if panel else "GObject")
    raise ValueError(f"no object labelled {label!r} in {base}")


def _value_type(value: str, type: str) -> str:
    if type != "auto":
        return type
    if value.lower() in ("true", "false"):
        return "bool"
    if value.startswith("["):
        return "DBL[]" if re.fullmatch(r"\[[-+0-9.eE,\s]*\]", value) else "string[]"
    try:
        float(value)
        return "DBL"
    except ValueError:
        return "string"


# runtime state, not part of the VI file: writing it must not save the (maybe running) VI
RUNTIME = ("Value", "Value (Signaling)", "Key Focus", "Execution Highlighting?", "Block Diagram Window:Open",
           "Front Panel Window:Open", "Front Panel Window:State", "Front Panel Window:Is Frontmost")


def _writer(cls: str, prop: str, vtype: str, save: bool = True) -> Path:
    """A VI that writes `prop` (one level of chaining: `Label.Text`) of a `cls` object; built once, then reused."""
    name = f"{cls}_{re.sub(r'[^A-Za-z0-9]+', '_', prop)}_{re.sub(r'[^A-Za-z0-9]+', '_', vtype)}"
    vi = PROPS / f"{name}{'' if save else '_nosave'}.vi"
    if vi.exists():
        return vi
    tmp = vi.with_name("_" + vi.name)
    node = _build_prop_vi(cls, prop, tmp, read=False)
    t = str(tmp)
    create(t, vtype, "560,300", "V")
    wire(t, "V|" + node, "c|0|n|4")
    if not save:  # drop Save Instrument; its error input goes straight to the result
        delete(t, "L:IN", "GObject")
        for uid in re.findall(r"broken: 1\s+UID:(\d+)->", wires(t)):
            delete(t, "U:" + uid, "Wire")
        wire(t, f"{node}|E2S", "n|3|n|8")
    if "Errors list = ''" not in (e := errors(t)):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"{prop} of {cls} cannot be written with a {vtype} value: {e}")
    tmp.rename(vi)
    return vi


def _build_prop_vi(cls: str, prop: str, vi: Path, read: bool) -> str:
    """Copy the class template to `vi` and point its Property Node(s) at `prop`; returns the node that has it."""
    first, _, second = prop.partition(".")
    PROPS.mkdir(parents=True, exist_ok=True)
    close(str(vi))
    vi.write_bytes((TPL / "read" / f"R{cls}.vi" if read else TPL / f"{cls}.vi").read_bytes())
    t = str(vi)
    try:
        _helper("PropSetup.vi", target=t + "%GObject|PN", names=first)
        if second:
            try:  # diagram templates lost this wire; the item now returns a reference
                wire(t, "PN|P2", "n|4|n|0")
            except RuntimeError:
                pass  # already wired
            _helper("PropSetup.vi", target=t + "%GObject|P2", names=second)
            return "P2"
        delete(t, "L:P2", "GObject")
        for uid in re.findall(r"broken: 1\s+UID:(\d+)->", wires(t)):  # loose ends of the wires P2 had
            delete(t, "U:" + uid, "Wire")
        wire(t, "PN|IN", "n|3|n|2")
        return "PN"
    except RuntimeError as e:
        vi.unlink(missing_ok=True)
        if "1077" in str(e):
            raise ValueError(f"{cls} has no property {prop!r}; list them with props({cls!r})") from None
        raise


def _reader(cls: str, prop: str) -> Path:
    """A VI that reads `prop` of a `cls` object into `td` (type string) and `data` (flattened value)."""
    vi = PROPS / f"R{cls}_{re.sub(r'[^A-Za-z0-9]+', '_', prop)}.vi"
    if vi.exists():
        return vi
    tmp = vi.with_name("_" + vi.name)
    node = _build_prop_vi(cls, prop, tmp, read=True)
    t = str(tmp)
    place(t, "To Variant", "640,300", "TV")
    place(t, "Variant To Flattened String", "700,300", "VF")
    create(t, "DBL[]", "400,300", "td", what="indicator")
    place(t + "|FP", "String Indicator (modern)", "400,420,200,30", "data")
    for labels, terms in ((f"{node}|TV", "n|4|n|1"), ("TV|VF", "n|0|n|0"), ("VF|td", "n|1|c|0"),
                          ("VF|data", "n|2|c|0")):
        wire(t, labels, terms)
    if "Errors list = ''" not in (e := errors(t)):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"cannot read {prop} of {cls}: {e}")
    tmp.rename(vi)
    return vi


def get_prop(target: str, prop: str, cls: str = "auto") -> str:
    _guard(target)
    return _get_prop(target, prop, cls)


def _get_prop(target: str, prop: str, cls: str = "auto") -> str:
    cls = _class(target) if cls == "auto" else cls
    vi = _reader(cls, prop)
    try:
        _helper(str(vi), target=target)
        return f"{prop} = {_read_flat(vi, 'td', 'data')}"
    finally:
        _done(vi)


def _invoke_base(cls: str, vi: Path) -> None:
    """Copy the class template to `vi` with an Invoke Node `IV` (class from the To More Specific wire) in place of the
    Property Nodes."""
    PROPS.mkdir(parents=True, exist_ok=True)
    close(str(vi))
    vi.write_bytes((TPL / ("VI" if cls == "App" else cls)).with_suffix(".vi").read_bytes())
    t = str(vi)
    delete(t, "L:P2", "GObject")
    if cls == "App":  # the application that owns the target VI: VI.vi's Property Node reads it
        _helper("PropSetup.vi", target=t + "%GObject|PN", names="Owning Application")
        for uid in re.findall(r"broken: 1\s+UID:(\d+)->", wires(t)):
            delete(t, "U:" + uid, "Wire")
        place(t, "Invoke Node", "540,120,80,40", "IV")
        wire(t, "PN|IV", "n|4|n|0")
        wire(t, "PN|IV", "n|3|n|2")
        wire(t, "IV|IN", "n|3|n|2")
        return
    delete(t, "L:PN", "GObject")
    for uid in re.findall(r"broken: 1\s+UID:(\d+)->", wires(t)):
        delete(t, "U:" + uid, "Wire")
    place(t, "Invoke Node", "540,120,80,40", "IV")
    for terms_ in (("RR|IV", "n|1|n|0"), ("RR|IV", "n|0|n|2")) if cls == "VI" else (("TM|IV", "n|0|n|0"),
                                                                                      ("TM|IV", "n|1|n|2")):
        wire(t, *terms_)
    wire(t, "IV|IN", "n|3|n|2")


def _params(vi: str, node: str = "IV") -> tuple[dict, list]:
    """Invoke Node parameters: ({input name: index}, [(output index, name)]) without reference/error ones."""
    ins, outs = {}, []
    for m in re.finditer(r"Term\[(\d+)\] UID: \d+, name='([^']*)', isSource: (\d)", terms(vi, node)):
        i, name, src = int(m.group(1)), m.group(2), m.group(3) == "1"
        if i < 4:
            continue
        key = re.sub(r"\s*\(.*\)\s*$", "", name).replace(" ", "").lower()
        if src:
            outs.append((i, name))
        else:
            ins[key] = i
    return ins, outs


# LabVIEW's words for a terminal type in "The type of the sink is ..." -> create() type
SINK_TYPES = {"unsigned long": "U32", "long": "I32", "unsigned word": "U16", "word": "I16", "unsigned byte": "U8",
              "byte": "I8", "unsigned quad": "U64", "quad": "I64", "double precision": "DBL",
              "single precision": "SGL", "string": "string", "boolean (TRUE or FALSE)": "bool", "boolean": "bool",
              "path": "path"}


def _invoker(cls: str, steps: list[tuple]) -> Path:
    """A VI that calls steps[0]'s method on a `cls` object, each further method on the previous one's return value
    (IV, IV1, ...), with typed argument constants (A0.. for the first step, A<k>_<n> after) and reads every output
    of the last call."""
    steps = [st if len(st) == 3 else (*st, "result") for st in steps]
    key = "__".join(m + ("_same" if on == "same" else "") + "_" + "_".join(f"{k}-{v}" for k, v in sorted(ty.items()))
                    for m, ty, on in steps)
    vi = PROPS / f"I{cls}_{re.sub(r'[^A-Za-z0-9]+', '_', key)}.vi"
    if vi.exists():
        return vi
    tmp = vi.with_name("_" + vi.name)
    t = str(tmp)
    _invoke_base(cls, tmp)
    try:
        node = ""
        for k, (method, types_, on) in enumerate(steps):
            prev, node = node, "IV" if k == 0 else f"IV{k}"
            if k:  # call this method on what the previous one returned (or on the same object); errors move along
                place(t, "Invoke Node", f"{540 + 160 * k},120,80,40", node)
                wire(t, f"{prev}|{node}", ("n|1" if on == "same" else "n|5") + "|n|0")
                last = re.search(rf"UID:(\d+)->[^;]*Label: {prev}\}}\s*-->\s*error in[^;]*Label: IN\}}", wires(t))
                delete(t, "U:" + last.group(1), "Wire")
                wire(t, f"{prev}|{node}", "n|3|n|2")
                wire(t, f"{node}|IN", "n|3|n|2")
            try:
                _helper("MethodSetup.vi", target=t + f"%GObject|{node}", names=method)
            except RuntimeError as e:
                if "1077" in str(e) or "1069" in str(e):
                    raise ValueError(f"no method {method!r} here; list them with methods(cls)") from None
                raise
            ins, outs = _params(t, node)
            for n, (name, vtype) in enumerate(types_.items()):
                arg = f"A{n}" if k == 0 else f"A{k}_{n}"
                key = name.replace(" ", "").lower()
                if key not in ins:
                    raise ValueError(f"{method} has no input {name!r}; inputs: {', '.join(ins)}")
                create(t, vtype, f"{380 + 160 * k},{240 + 40 * n}", arg)
                wire(t, f"{arg}|{node}", f"c|0|n|{ins[key]}")
                sink = re.search(r"The type of the sink is ([^.\[]+)", errors(t))
                if sink and (fix := SINK_TYPES.get(sink.group(1).strip())):  # a guessed type LabVIEW refuses
                    delete(t, f"L:{arg}", "GObject")
                    for uid in re.findall(r"broken: 1\s+UID:(\d+)->", wires(t)):
                        delete(t, "U:" + uid, "Wire")
                    create(t, fix, f"{380 + 160 * k},{240 + 40 * n}", arg)
                    wire(t, f"{arg}|{node}", f"c|0|n|{ins[key]}")
        for n, (i, name) in enumerate(outs):
            if name.lower().startswith(("reference out", "error out")):
                continue
            place(t, "To Variant", f"900,{240 + 60 * n}", f"TV{n}")
            place(t, "Variant To Flattened String", f"960,{240 + 60 * n}", f"VF{n}")
            create(t, "DBL[]", f"20,{300 + 60 * n}", f"td{n}", what="indicator")
            place(t + "|FP", "String Indicator (modern)", f"200,{300 + 60 * n},200,30", f"data{n}")
            for labels, terms_ in ((f"{node}|TV{n}", f"n|{i}|n|1"), (f"TV{n}|VF{n}", "n|0|n|0"),
                                   (f"VF{n}|td{n}", "n|1|c|0"), (f"VF{n}|data{n}", "n|2|c|0")):
                wire(t, labels, terms_)
        # every parameter also lists an output twin; only real outputs (and a non-void return) can be read
        for n in sorted(set(re.findall(r"To Variant 'TV(\d+)'", errors(t)))):
            for label in (f"TV{n}", f"VF{n}"):
                delete(t, "L:" + label, "GObject")
            for label in (f"td{n}", f"data{n}"):
                delete(t + "|FP", "L:" + label, "GObject")
        for uid in re.findall(r"broken: 1\s+UID:(\d+)->", wires(t)):
            delete(t, "U:" + uid, "Wire")
        if "Errors list = ''" not in (e := errors(t)):
            raise RuntimeError(f"cannot call {[st[0] for st in steps]} of {cls}: {e}")
    except Exception:
        close(t, "discard")
        tmp.unlink(missing_ok=True)
        raise
    tmp.rename(vi)
    return vi


def _read_flat(vi: Path, td_label: str, data_label: str) -> str:
    td = [int(float(v)) for v in re.findall(r"-?\d+(?:\.\d+)?", get_value(f"{vi}%Control|{td_label}").split("(")[0])]
    raw = re.findall(r"<Val>([^<]*)</Val>", _call("getval", f"{vi}%Control|{data_label}"))[-1]
    if len(td) > 1 and td[1] & 0xFF == 0x70:
        return "a reference (a new or existing object)"
    try:
        t, _ = lv_flat.parse_td(lv_flat.i16_bytes(",".join(map(str, td))), 0)
        value, _ = lv_flat.dec_data(t, bytes.fromhex(raw)[4:], 0)
        return f"{lv_flat.fmt(value)} ({t.kind()})"
    except Exception as e:  # a type lv_flat does not know (variants, ...): show the raw form
        return f"type {td}, data {raw[8:]} ({type(e).__name__}: {e})"


def invoke(target: str, method: str, args: dict | None = None, types: dict | None = None, cls: str = "auto",
           then: list | None = None) -> str:
    """Call any VI Server method of an object and save its VI: `invoke("a.vi%GObject|F1", "Add Input")`,
    `("a.vi%Control|Chart", "Reinitialize to Default")`. `args` maps input names to values
    (`{"Name": "x"}`); their types are guessed like set_prop or given in `types` (`{"Name": "string"}`).
    `cls="App"` calls LabVIEW application methods (target: any VI). `then` calls more methods, each on the
    previous one's return value (`"on": "same"`: on the same object as the previous call):
    `[{"method": "Save:Library", "args": {...}, "types": {...}, "on": "same"}]`. Returns every output
    of the last call. List the methods with methods(cls)."""
    _target_allowed(target)
    cls = _class(target) if cls == "auto" else cls
    calls = [{"method": method, "args": args or {}, "types": types or {}}] + list(then or [])
    steps, values = [], []
    for c in calls:
        a = c.get("args") or {}
        typed = {k: (c.get("types") or {}).get(k) or _value_type(str(v), "auto") for k, v in a.items()}
        steps.append((c["method"], typed, c.get("on", "result")))
        values.append((a, typed))
    vi = _invoker(cls, steps)
    open(str(vi))
    for k, (a, typed) in enumerate(values):
        for n, (name, value) in enumerate(a.items()):
            arg = f"A{n}" if k == 0 else f"A{k}_{n}"
            set_value(f"{vi}%Constant|{arg}", str(value), "str" if typed[name] == "string" else "expr")
    try:
        _helper(str(vi), target=target)
        outs = sorted({m.group(1) for m in re.finditer(r"\[td(\d+)\]", analyze(str(vi), "FP"))}, key=int)
        last = "IV" if len(steps) == 1 else f"IV{len(steps) - 1}"
        names = [name for i, name in _params(str(vi), last)[1]
                 if not name.lower().startswith(("reference out", "error out"))]
        lines = [f"{names[int(n)] if int(n) < len(names) else 'out' + n} = {_read_flat(vi, 'td' + n, 'data' + n)}"
                 for n in outs]
    finally:
        _done(vi)
    return f"{' > '.join(st[0] for st in steps)} called on {target.rpartition('|')[2]}" + (
        "\n" + "\n".join(lines) if lines else "")


EVENTS = json.loads(Path(__file__).with_name("events.json").read_text())  # Event Structure event codes, in order


def _event_vi(event: str, control: bool) -> Path:
    """A VI that makes frame A0 of an Event Structure handle one event (of a control when `control`)."""
    vi = PROPS / f"Event_{re.sub(r'[^A-Za-z0-9]+', '_', event)}_{'ctl' if control else 'vi'}.vi"
    if vi.exists():
        return vi
    tmp = vi.with_name("_" + vi.name)
    t = str(tmp)
    PROPS.mkdir(parents=True, exist_ok=True)
    close(t)
    tmp.write_bytes((TPL / "EventBase.vi").read_bytes())
    place(t, "Invoke Node", "540,120,80,40", "IV")
    for terms_ in ("n|0|n|0", "n|1|n|2"):
        wire(t, "TM|IV", terms_)
    wire(t, "IV|IN", "n|3|n|2")
    _helper("MethodSetup.vi", target=t + "%GObject|IV", names="Set Handled Events")
    ins, _ = _params(t)
    create(t, "I32", "380,240", "A0")
    wire(t, "A0|IV", f"c|0|n|{ins['frameindex']}")
    create(t, "enum(" + ", ".join(EVENTS) + ")", "300,560", "EV")
    set_prop(f"{t}%GObject|EV", "Representation", "6", "I32", cls="EnumConstant")  # the event code is an EU32
    set_value(f"{t}%Constant|EV", event, "expr")
    elements = ["EV"] + (["TM2"] if control else []) + ["LIM", "LCK"]
    create(t, "I32", "300,620", "LIM")
    set_value(f"{t}%Constant|LIM", "-1", "expr")
    create(t, "bool", "300,660", "LCK")
    place(t, "Bundle", f"420,560,20,{8 * len(elements)}", "BU")
    for k, label in enumerate(elements):
        wire(t, f"{label}|BU", ("n|0" if label == "TM2" else "c|0") + f"|n|{k + 2}")
    place(t, "Build Array", "480,560", "BA")
    wire(t, "BU|BA", "n|0|n|1")
    wire(t, "BA|IV", f"n|0|n|{ins['staticcontrolevents' if control else 'staticappvievents']}")
    if not control:
        delete(t, "L:TM2", "GObject")
    if "Errors list = ''" not in (e := errors(t)):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"cannot build the event setup: {e}")
    tmp.rename(vi)
    return vi


def event_case(target: str, frame: int, event: str, control: str = "") -> str:
    """Make frame `frame` of an Event Structure (`a.vi%GObject|EV`) handle `event`: of a front-panel control
    (`control="a.vi%Control|Stop"`, event "Value Change", "Mouse Down", ...) or, without control, of the VI/app
    ("Timeout", "Panel Close?", ...). Replaces that frame's events. Add frames first with
    invoke(target, "Add Frame"). An unknown name lists them all."""
    _target_allowed(target)
    if event not in EVENTS:
        raise ValueError(f"unknown event {event!r}; events: {', '.join(EVENTS[1:])}")
    vi = _event_vi(event, bool(control))
    open(str(vi))
    set_value(f"{vi}%Constant|A0", str(frame), "expr")
    if control:
        set_value(f"{vi}%Control|control", control)
    try:
        _helper(str(vi), target=target)
    finally:
        _done(vi)
    return f"frame {frame} of {target.rpartition('|')[2]} handles {event}" + (
        f" of {control.rpartition('|')[2]}" if control else "")


def _move_vi() -> Path:
    """A VI that moves (or copies, A2) object `target` into frame A0 of structure `owner` at position A1."""
    vi = PROPS / "MoveInto.vi"
    if vi.exists():
        return vi
    tmp = vi.with_name("_" + vi.name)
    t = str(tmp)
    PROPS.mkdir(parents=True, exist_ok=True)
    close(t)
    tmp.write_bytes((TPL / "MoveBase.vi").read_bytes())
    place(t, "Invoke Node", "540,120,80,40", "IV")
    for terms_ in ("n|0|n|0", "n|1|n|2"):
        wire(t, "TM|IV", terms_)
    wire(t, "IV|IN", "n|3|n|2")
    _helper("MethodSetup.vi", target=t + "%GObject|IV", names="Move")
    place(t, "Property Node", "420,400,80,40", "PD")
    wire(t, "TM2|PD", "n|0|n|0")
    _helper("PropSetup.vi", target=t + "%GObject|PD", names="Diagrams[]")
    place(t, "Index Array", "520,400", "IA")
    wire(t, "PD|IA", "n|4|n|0")
    ins, _ = _params(t)
    for n, (label, vtype) in enumerate((("A0", "I32"), ("A1", "cluster(I32, I32)"), ("A2", "bool"))):
        create(t, vtype, f"380,{500 + 40 * n}", label)
    wire(t, "A0|IA", "c|0|n|2")
    wire(t, "IA|IV", f"n|1|n|{ins['owner']}")
    wire(t, "A1|IV", f"c|0|n|{ins['position']}")
    wire(t, "A2|IV", f"c|0|n|{ins['duplicate']}")
    if "Errors list = ''" not in (e := errors(t)):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"cannot build the move helper: {e}")
    tmp.rename(vi)
    return vi


def move_into(target: str, owner: str, frame: int = 0, x: int = 20, y: int = 20, copy: bool = False) -> str:
    """Move a diagram object (`a.vi%GObject|K1`) into frame `frame` of a structure (`a.vi%GObject|EV`: Event,
    Case, Sequence, loops use frame 0) at x,y; `copy=True` leaves the original and puts a copy there. Use it for
    Event Structure frames, which place() cannot reach."""
    _target_allowed(target)
    _target_allowed(owner)
    vi = _move_vi()
    open(str(vi))
    set_value(f"{vi}%Control|owner", owner)
    set_value(f"{vi}%Constant|A0", str(frame), "expr")
    set_value(f"{vi}%Constant|A1", f"c:({x}, {y})", "expr")
    set_value(f"{vi}%Constant|A2", "true" if copy else "false", "expr")
    try:
        _helper(str(vi), target=target)
    finally:
        _done(vi)
    return f"{'copied' if copy else 'moved'} {target.rpartition('|')[2]} into frame {frame} of {owner.rpartition('|')[2]}"


def _page_move_vi() -> Path:
    """A VI that moves the front-panel object with UID A3 onto page A0 of Tab Control `target` at position A1."""
    vi = PROPS / "MoveToPage.vi"
    if vi.exists():
        return vi
    tmp = vi.with_name("_" + vi.name)
    t = str(tmp)
    try:
        _build_prop_vi("TabControl", "Pages", tmp, read=True)
        uid = re.search(r"UID:(\d+)->\s*error out\([^;]*Label: PN\}\s*-->\s*error in[^;]*Label: IN\}", wires(t))
        delete(t, "U:" + uid.group(1), "Wire")  # the error chain now runs through the Move call
        place(t, str(TRAVERSE), "200,420", "TR")
        place(t, str(VENDOR / "gateway" / "SelectByUID.vi"), "330,420", "SU")
        create(t, "string", "100,480", "CN")
        set_value(t + "%Constant|CN", "GObject", "str")
        for label, vtype in (("A0", "I32"), ("A1", "cluster(I32, I32)"), ("A2", "U16"), ("A3", "I32")):
            create(t, vtype, f"100,{520 + 40 * int(label[1])}", label)
        place(t, "Index Array", "520,400", "IA")
        place(t, "Invoke Node", "600,420,80,40", "IV")
        for labels, terms_ in (("RR|TR", "n|1|n|11"), ("CN|TR", "c|0|n|10"), ("A2|TR", "c|0|n|7"),
                               ("TR|SU", "n|2|n|11"), ("A3|SU", "c|0|n|10"), ("SU|IV", "n|3|n|0"),
                               ("PN|IA", "n|4|n|0"), ("A0|IA", "c|0|n|2"), ("PN|IV", "n|3|n|2"),
                               ("IV|IN", "n|3|n|2")):
            wire(t, labels, terms_)
        _helper("MethodSetup.vi", target=t + "%GObject|IV", names="Move")
        ins, _ = _params(t)
        wire(t, "IA|IV", f"n|1|n|{ins['owner']}")
        wire(t, "A1|IV", f"c|0|n|{ins['position']}")
        if "Errors list = ''" not in (e := errors(t)):
            raise RuntimeError(f"cannot build the page helper: {e}")
    except Exception:
        close(t, "discard")
        tmp.unlink(missing_ok=True)
        raise
    tmp.rename(vi)
    return vi


def to_page(vi_path: str, label: str, tab: str, page: int, location: str) -> str:
    """Move front-panel object `label` onto page `page` (0 = first) of Tab Control `tab`, at `x,y` on that page."""
    _target_allowed(vi_path)
    x, y = (int(v) for v in location.split(",")[:2])
    uid = next((m.group(2) for line in analyze(vi_path, "FP").splitlines()
                if (m := re.match(r"\d+: \w+ \[(.*)\] UID: (\d+)", line)) and m.group(1) == label), None)
    if uid is None:
        raise ValueError(f"no front-panel object labelled {label!r}")
    vi = _page_move_vi()
    try:
        open(str(vi))
        for name, value in (("A0", str(page)), ("A1", f"c:({x}, {y})"), ("A2", "0"), ("A3", uid)):
            set_value(f"{vi}%Constant|{name}", value, "expr")
        _helper(str(vi), target=f"{vi_path}%Control|{tab}")
    finally:
        _done(vi)
    return f"{label} is on page {page} of {tab}"


def configure_node(target: str, names: str) -> str:
    """Point a Property Node or Invoke Node in your VI (`a.vi%GObject|PN`) at properties or a method by name:
    `"Value, Visible"` for a Property Node, `"Reinitialize To Default"` for an Invoke Node. The node takes its class
    from the reference wired into it, so wire that first. Names: props(cls) / methods(cls)."""
    _target_allowed(target)
    base, rest = _split(target)
    label = rest.rpartition("|")[2]
    kind = next((m.group(1) for line in analyze(base).splitlines()
                 if (m := re.match(r"\d+: (\w+) \[(.*)\] UID", line)) and m.group(2) == label), None)
    if kind not in ("Property", "Invoke"):
        raise ValueError(f"{label!r} is a {kind or 'missing object'}, not a Property or Invoke Node")
    _helper("PropSetup.vi" if kind == "Property" else "MethodSetup.vi", target=target, names=names)
    return f"{label} now uses {names}"


def restore(vi_path: str) -> str:
    """Undo every change made through this server: put back `<name>.bak.vi`, the copy saved before the first write,
    and keep the current file as `<name>.before-restore.vi`."""
    p = safety.check_path(vi_path, ALLOWED)
    bak = p.with_name(f"{p.stem}.bak{p.suffix}")
    if not bak.is_file():
        raise FileNotFoundError(f"no backup {bak.name}")
    close(str(p))
    if p.exists():
        p.replace(p.with_name(f"{p.stem}.before-restore{p.suffix}"))
    bak.replace(p)
    safety._backed_up.discard(p)
    return f"restored {p.name} from {bak.name}"


PROJECT = """\ufeff<?xml version='1.0' encoding='UTF-8'?>
<Project Type="Project" LVVersion="26008000">
\t<Property Name="NI.LV.All.SaveVersion" Type="Str">Editor version</Property>
\t<Property Name="NI.LV.All.SourceOnly" Type="Bool">true</Property>
\t<Item Name="My Computer" Type="My Computer">
\t\t<Property Name="server.app.propertiesEnabled" Type="Bool">true</Property>
\t\t<Property Name="server.control.propertiesEnabled" Type="Bool">true</Property>
\t\t<Property Name="server.tcp.enabled" Type="Bool">false</Property>
\t\t<Property Name="server.tcp.port" Type="Int">0</Property>
\t\t<Property Name="server.tcp.serviceName" Type="Str">My Computer/VI Server</Property>
\t\t<Property Name="server.tcp.serviceName.default" Type="Str">My Computer/VI Server</Property>
\t\t<Property Name="server.vi.callsEnabled" Type="Bool">true</Property>
\t\t<Property Name="server.vi.propertiesEnabled" Type="Bool">true</Property>
\t\t<Property Name="specify.custom.address" Type="Bool">false</Property>
{items}\t\t<Item Name="Dependencies" Type="Dependencies"/>
\t\t<Item Name="Build Specifications" Type="Build"/>
\t</Item>
</Project>
"""
ITEM_TYPES = {".vi": "VI", ".vit": "VI", ".ctl": "VI", ".lvlib": "Library", ".lvclass": "LVClass"}


def new_project(path: str, files: list[str]) -> str:
    """Write a LabVIEW project (`.lvproj`) under My Computer that lists `files` (VIs, controls, libraries), stored as
    paths relative to the project like LabVIEW does. Open it in LabVIEW with File > Open Project."""
    p = Path(path).expanduser()
    if p.suffix != ".lvproj" or not p.is_absolute():
        raise ValueError("path must be an absolute .lvproj path")
    safety.check_path(str(p.with_suffix(".vi")), ALLOWED)  # same folders as VIs
    rows = []
    for f in files:
        fp = Path(f).expanduser().resolve()
        if not fp.is_file() or fp.suffix not in ITEM_TYPES:
            raise FileNotFoundError(f"not a VI/control/library file: {f}")
        rel = os.path.relpath(fp, p.parent)
        url = "../" + rel.replace(os.sep, "/")  # LabVIEW URLs are relative to the project file itself
        rows.append(f'\t\t<Item Name="{html.escape(fp.name)}" Type="{ITEM_TYPES[fp.suffix]}" URL="{html.escape(url)}"/>\n')
    p.write_text(PROJECT.format(items="".join(rows)), encoding="utf-8")
    return f"wrote {p.name} with {len(rows)} items"


TRAVERSE = catalog.LABVIEW / "vi.lib/Utility/traverseref.llb/Traverse for GObjects.vi"


def _label_vi(cls: str, prop: str = "Label.Text") -> Path:
    """A VI that finds `cls` object A0 (UID) on the diagram (A2 = 1) or panel (A2 = 0) of `target` and writes the
    string A1 to its `prop`."""
    vi = PROPS / ("LabelByUID_" + cls + ".vi" if prop == "Label.Text" else f"ByUID_{cls}_{re.sub(r'[^A-Za-z0-9]+', '_', prop)}.vi")
    if vi.exists():
        return vi
    tmp = vi.with_name("_" + vi.name)
    t = str(tmp)
    try:
        node = _build_prop_vi(cls, prop, tmp, read=False)
        uid = re.search(r"UID:(\d+)->[^;]*Label: RR\}\s*-->\s*reference\([^;]*Label: TM\}", wires(t))
        delete(t, "U:" + uid.group(1), "Wire")  # TM now gets the object found by UID instead
        place(t, str(TRAVERSE), "200,420", "TR")
        place(t, str(VENDOR / "gateway" / "SelectByUID.vi"), "330,420", "SU")
        create(t, "string", "100,480", "CN")
        set_value(t + "%Constant|CN", "GObject", "str")
        for n, vtype in enumerate(("I32", "string", "U16")):
            create(t, vtype, f"100,{520 + 40 * n}", f"A{n}")
        for labels, terms_ in (("RR|TR", "n|1|n|11"), ("CN|TR", "c|0|n|10"), ("A2|TR", "c|0|n|7"),
                               ("TR|SU", "n|2|n|11"), ("A0|SU", "c|0|n|10"), ("SU|TM", "n|3|n|3"),
                               (f"A1|{node}", "c|0|n|4")):
            wire(t, labels, terms_)
        if "Errors list = ''" not in (e := errors(t)):
            raise RuntimeError(f"cannot build the by-UID helper: {e}")
    except Exception:
        close(t, "discard")
        tmp.unlink(missing_ok=True)
        raise
    tmp.rename(vi)
    return vi


def _by_uid(vi_path: str, uid: int, text: str, panel: bool, cls: str, prop: str = "Label.Text") -> None:
    vi = _label_vi(cls, prop)
    try:
        open(str(vi))
        set_value(f"{vi}%Constant|A0", str(uid), "expr")
        set_value(f"{vi}%Constant|A1", text, "str")
        set_value(f"{vi}%Constant|A2", "0" if panel else "1", "expr")
        _helper(str(vi), target=vi_path)
    finally:
        _done(vi)


def _new_object_vi(cls: str, prop: str, vtype: str, panel: bool) -> Path:
    """A VI that creates an object (New VI Object, class `cls`, style ST) on the block diagram or the front panel's
    pane of `target` at P, then writes V to its `prop`; for objects Gateway cannot place (they have no label)."""
    vi = PROPS / f"New_{cls}_{re.sub(r'[^A-Za-z0-9]+', '_', prop)}_{'FP' if panel else 'BD'}.vi"
    if vi.exists():
        return vi
    tmp = vi.with_name("_" + vi.name)
    t = str(tmp)
    close(t)
    tmp.write_bytes(_writer(cls, prop, vtype).read_bytes())
    try:
        w = wires(t)
        for src, dst in (("GObject", "reference"), ("error out", "error in")):  # TM gets the new object instead
            uid = re.search(rf"UID:(\d+)->\s*{src}\([^;]*Label: RR\}}\s*-->\s*{dst}\([^;]*Label: TM\}}", w)
            delete(t, "U:" + uid.group(1), "Wire")
        place(t, "any:8015", "300,420", "NV")  # New VI Object
        place(t, "Property Node", "200,300", "PB")
        wire(t, "RR|PB", "n|1|n|0")
        configure_node(t + "%GObject|PB", "Front Panel" if panel else "Block Diagram")
        owner = "PB|NV"
        if panel:  # panel objects belong to its first pane
            place(t, "Property Node", "200,360", "PP")
            wire(t, "PB|PP", "n|4|n|0")
            configure_node(t + "%GObject|PP", "Panes[]")
            place(t, "Index Array", "260,360", "IA")
            wire(t, "PP|IA", "n|4|n|0")
            owner = "IA|NV"
        create(t, "I32", "200,560", "ST")
        create(t, "cluster(I32, I32)", "200,620", "P")
        for labels, terms_ in ((owner, ("n|1" if panel else "n|4") + "|n|9"), ("RR|NV", "n|0|n|6"),
                               ("CC|NV", "c|0|n|5"), ("ST|NV", "c|0|n|8"), ("P|NV", "c|0|n|7"),
                               ("NV|TM", "n|1|n|3"), ("NV|TM", "n|0|n|4")):
            wire(t, labels, terms_)
        if "Errors list = ''" not in (e := errors(t)):
            raise RuntimeError(f"cannot build the object helper: {e}")
    except Exception:
        close(t, "discard")
        tmp.unlink(missing_ok=True)
        raise
    tmp.rename(vi)
    return vi


def _new_object(vi_path: str, cls: str, prop: str, vtype: str, panel: bool, style: int, x: int, y: int,
                value: str) -> None:
    vi = _new_object_vi(cls, prop, vtype, panel)
    try:
        open(str(vi))
        set_value(f"{vi}%Constant|ST", str(style), "expr")
        set_value(f"{vi}%Constant|V", value, "str" if vtype == "string" else "expr")
        set_value(f"{vi}%Constant|P", f"c:({x}, {y})", "expr")
        _helper(str(vi), target=vi_path)
    finally:
        _done(vi)


def note(vi_path: str, text: str, location: str, panel: bool = False) -> str:
    """Put a free label (a comment) with `text` on the block diagram of `vi_path` at `x,y` (panel=True: on the
    front panel)."""
    _target_allowed(vi_path)
    x, y = (int(v) for v in location.split(",")[:2])
    style = STYLES["label (modern)" if panel else "free label"]
    _new_object(vi_path, "Text", "Text", "string", panel, style, x, y, text)
    return f"note at {x},{y} in {Path(vi_path).name}"


def label_object(vi_path: str, uid: int, label: str, panel: bool = False) -> str:
    """Give an object without a usable label (UID from analyze/wires) a visible label, so every other tool can
    address it as `vi%GObject|<label>` (panel=True for front-panel objects, then `vi%Control|<label>`)."""
    _target_allowed(vi_path)
    for cls in ("Control",) if panel else ("Node", "Constant"):  # the classes that have a Label
        try:
            _by_uid(vi_path, uid, label, panel, cls)
            break
        except RuntimeError as e:
            if "1057" not in str(e) or cls == "Constant":  # 1057: not a Node, try a constant
                raise
    return f"UID {uid} is now labelled {label!r}"


def new_class(path: str, files: list[str]) -> str:
    """Create a LabVIEW class (`.lvclass`) and make the VIs in `files` its member VIs (`Motor.lvclass:Start.vi`).
    place(vi + "|FP", "/abs/Motor.lvclass", "x,y", "Motor in") then adds a class control to a member VI. The private
    data stays empty: LabVIEW keeps it read-only to scripting (edit it in the class's Motor.ctl window)."""
    cls = Path(path).expanduser()
    if cls.suffix != ".lvclass" or not cls.is_absolute():
        raise ValueError("path must be an absolute .lvclass path")
    safety.check_path(str(cls.with_suffix(".vi")), ALLOWED)
    if cls.exists():
        raise FileExistsError(f"{cls.name} exists")
    vis = [str(_vi_file(f)) for f in files]
    if not vis:
        raise ValueError("give at least one VI")
    invoke(vis[0], "LabVIEW Class:Create", {"name": cls.name, "path": str(cls)}, {"name": "string", "path": "path"},
           cls="App", then=[{"method": "Save:Library", "args": {"Path": str(cls)}, "types": {"Path": "path"}}])
    for vi in vis:
        item = {"method": "Add Item", "args": {"Path": vi, "Type": "VI", "Name": Path(vi).name},
                "types": {"Path": "path", "Type": "string", "Name": "string"}}
        save = {"method": "Save:Library", "args": {"Path": str(cls)}, "types": {"Path": "path"}, "on": "same"}
        invoke(vi, "LabVIEW Class:Open", {"path": str(cls)}, {"path": "path"}, cls="App", then=[item, save])
        invoke(vi, "Save:Instrument")  # the VI file records its owning class
    return f"created {cls.name} with {len(vis)} member VIs"


def new_library(path: str, files: list[str]) -> str:
    """Create a project library (`.lvlib`) and make the VIs in `files` its members (each VI is saved, so it knows its
    library). Its items are then named `My.lvlib:a.vi` inside LabVIEW."""
    lib = Path(path).expanduser()
    if lib.suffix != ".lvlib" or not lib.is_absolute():
        raise ValueError("path must be an absolute .lvlib path")
    safety.check_path(str(lib.with_suffix(".vi")), ALLOWED)
    if lib.exists():
        raise FileExistsError(f"{lib.name} exists")
    vis = [str(_vi_file(f)) for f in files]
    if not vis:
        raise ValueError("give at least one VI")
    add = {"method": "Add Item", "args": {"Path": "", "Type": "VI", "Name": ""},
           "types": {"Path": "path", "Type": "string", "Name": "string"}}
    save = {"method": "Save:Library", "args": {"Path": str(lib)}, "types": {"Path": "path"}, "on": "same"}
    for n, vi in enumerate(vis):
        item = {**add, "args": {"Path": vi, "Type": "VI", "Name": Path(vi).name}}
        if n == 0:
            invoke(vi, "Library:Create", {}, cls="App", then=[item, save])
        else:
            invoke(vi, "Library:Open", {"Path": str(lib)}, {"Path": "path"}, cls="App", then=[item, save])
        invoke(vi, "Save:Instrument")  # the VI file records its owning library
    return f"created {lib.name} with {len(vis)} VIs"


def methods(cls: str, query: str = "") -> str:
    """Method names of a VI Server class for invoke; `query` filters them."""
    names = METHODS.get(cls)
    if names is None:
        raise ValueError(f"cls must be one of {sorted(METHODS)}")
    return "\n".join(n for n in names if query.lower() in n.lower())


def props(cls: str, query: str = "") -> str:
    """Property names of a VI Server class (Control, Numeric, Enum, Ring, String, Boolean, Array, Cluster,
    GraphChart, GObject, Node, Constant, Structure) for set_prop/get_prop; `query` filters them."""
    names = PROPERTIES.get(cls)
    if names is None:
        raise ValueError(f"cls must be one of {sorted(PROPERTIES)}")
    return "\n".join(n for n in names if query.lower() in n.lower())


def set_prop(target: str, prop: str, value: str, type: str = "auto", cls: str = "auto") -> str:
    """Write any VI Server property of an object and save its VI: `set_prop("a.vi%Control|N", "Visible", "false")`,
    `("a.vi%Control|N", "Label.Text", "Speed")`, `("a.vi%Control|Mode", "Strings[]", "[Off, On]")`,
    `("a.vi%Control|N", "Position:Left", "40")`. `prop` is a property name (sub-properties with `:`), optionally
    followed by `.` and a property of the object it returns. `type` is guessed (bool, DBL, string, DBL[], string[])
    unless given (`I32`, `U32` for colors, ...). `cls` picks the class (Control, Numeric, Enum, Ring, String,
    Boolean, Array, Cluster, GraphChart, GObject, Node, Constant, Structure); auto reads it from the VI."""
    _target_allowed(target)
    if prop == "Control VI Type":
        raise ValueError("LabVIEW accepts a Control VI Type write but keeps the old type; make a strict typedef in "
                         "the Control Editor (Type Def. Status menu)")
    cls = _class(target) if cls == "auto" else cls
    if not (TPL / f"{cls}.vi").exists():
        raise ValueError(f"cls must be one of {sorted(p.stem for p in TPL.glob('*.vi') if p.stem != 'Chain')}")
    vtype = _value_type(value, type)
    vi = _writer(cls, prop, vtype, save=prop not in RUNTIME)
    open(str(vi))
    set_value(f"{vi}%Constant|V", value, "str" if vtype == "string" else "expr")
    try:
        _helper(str(vi), target=target)
    finally:
        _done(vi)
    return f"{prop} of {target.rpartition('|')[2]} = {value}"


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
         errors: "errors", loop: "loop", cleanup: "BD", open: None, run: None, status: None, close: None, save_defaults: None,
         start_bridge: None, move: None, chart_scale: None, legend: None, set_prop: None, get_prop: None, props: None, invoke: None, methods: None, event_case: None, move_into: None, configure_node: None, restore: None, new_project: None, new_typedef: None, label_object: None, note: None, insert: None, to_page: None, new_class: None, new_library: None, create: None, find: None, terms: "getNode", connector: "connector", case: "case", guide: None,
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

def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
