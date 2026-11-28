# lv-mcp

An MCP server that edits LabVIEW VIs through VI Scripting, on Linux. Every action is text in, text out: no
screenshots. Editing goes through VI Scripting; only `open`/`run`/`close` send key events to LabVIEW windows. An AI client can create a VI, place loops and functions, wire them, set constants and read back
compile errors and broken wires.

```
MCP client --stdio--> lvmcp (Python) --TCP 127.0.0.1:6340--> Bridge.vi --> Gateway.vi (VI Scripting)
```

Tested on LabVIEW 2026 Q3 Community Edition, Fedora 44.

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install "mcp>=2.3" python-xlib pytest
```

1. Start Bridge: `.venv/bin/python -c "from lvmcp import server; print(server.start_bridge())"` (or the
   `start_bridge` tool). It opens `vendor/Bridge.vi` in LabVIEW and runs it; Bridge listens on port 6340 and serves
   one request at a time. Stop it with the Abort button.
2. LabVIEW's TCP listener has no bind address, so block the port from the network (loopback stays open):

   ```bash
   sudo firewall-cmd --permanent --add-rich-rule='rule family="ipv4" port port="6340" protocol="tcp" reject'
   sudo firewall-cmd --reload
   ```
3. Register the server in your MCP client: command `.venv/bin/python -m lvmcp.server`, run from this folder.
4. Check: `.venv/bin/python -c "from lvmcp.client import send; print(send('ping'))"` prints ` pong<timestamp>`.

## Tools

| Tool | Gateway verb | What it does |
|---|---|---|
| `ping` | ping | Bridge and LabVIEW alive |
| `new_vi(path)` | newvi | create and save an empty VI |
| `place(vi_path, type, location, label)` | place | place an object; `type` is a palette name (`While Loop`, `Wait (ms)`), a library VI name (`Simple Error Handler`), a subVI path or `any:<style code>` |
| `wire(vi_path, "src\|dst", "kind\|idx\|kind\|idx")` | wire | connect two terminals |
| `set_value(target, value, fmt)` / `get_value(target)` | setval / getval | constant or control value (controls via `a.vi%Control|SP`, live value while open); any type with fmt `expr` (`[1,2]`, `c:(1, s:x)`); `get_value` decodes scalars, arrays and clusters |
| `delete(vi_path, "L:label" or "U:uid", cls)` | delete | remove an object or wire |
| `loop(target, action, mode, label)` | loop | shift registers, tunnel index mode |
| `cleanup(vi_path)` | BD | Block Diagram Clean Up |
| `analyze(vi_path, part)` / `wires` / `errors` | same | list objects (`part="FP"` for the front panel), wires (with `broken`), IDE error list |
| `run(vi_path, seconds)` | - | run the VI in Bridge's LabVIEW process (refused if it has compile errors), abort after `seconds` (0-600, 0 = keep running); then read indicators with `get_value("a.vi%Control|Out")` |
| `open(vi_path)` | - | open the VI's front panel in Bridge's LabVIEW without running it (watch edits live) |
| `save_defaults(vi_path)` | Defaults.vi | make the current control values the saved defaults |
| `start_bridge()` | - | start LabVIEW with Bridge.vi and run it (or just run it if it is open); no-op when it already listens |
| `close(vi_path, unsaved)` | - | abort and close a VI open in LabVIEW; `unsaved` answers the save dialog (`cancel`, `save`, `discard`) |
| `create(vi_path, type, location, label, what)` | place + set_prop | constants, controls or indicators: any number type, bool, string, path, `enum(a, b)`, arrays (2D+ too) and clusters (`U8`, `DBL[][]`, `cluster(I32, string)[]`); a typedef `.ctl` path gives a linked constant |
| `set_prop(target, prop, value, type, cls)` / `get_prop(target, prop)` | PropSetup.vi + class templates | write/read any VI Server property by name: `Visible`, `Label.Text`, `Strings[]`, `Representation`, `Formula Expression`, `Value (Signaling)`, VI properties on a bare VI path |
| `props(cls, query)` / `methods(cls, query)` | - | every property / method name of 38 classes (Control ... IntensityGraph, Knob, Slide, TabControl, ComboBox, RadioButtonsControl, Text, VI) plus `App`, read from LabVIEW |
| `invoke(target, method, args, types, cls, then)` | MethodSetup.vi | call any VI Server method with arguments and read its outputs: `Add Input` on a Formula Node, `Change to Control`, `Add Frame`, `Print:VI To Text`; `cls="App"` for application methods; `then` chains calls on the returned reference |
| `new_typedef(path, type, label)` | TypeDef.ctl template | a type definition `.ctl` with one control |
| `label_object(vi, uid, label, panel)` | LabelByUID | give an unlabelled or duplicate object a label so other tools can address it |
| `new_library(path, files)` | App methods | create a `.lvlib` and add VIs as members |
| `note(vi_path, text, location)` | Note helper (New VI Object) | a free label (comment) on the block diagram |
| `event_case(target, frame, event, control)` | EventBase template | make an Event Structure frame handle an event (`Value Change` of a control, `Timeout`, `Panel Close?`) |
| `move_into(target, owner, frame, x, y, copy)` | MoveBase template | move or copy a diagram object into a structure frame (Event Structure frames included) |
| `configure_node(target, names)` | PropSetup / MethodSetup | point your own Property / Invoke Node at properties or a method |
| `status(vi_path)` / `restore(vi_path)` | - | running / idle / closed; put back the `.bak.vi` |
| `new_project(path, files)` | - | write a `.lvproj` listing VIs and controls |
| `move(target, x, y)` | Props.vi | move an existing front-panel or diagram object and save the VI |
| `chart_scale(target, ymin, ymax, autoscale)` | Chart.vi | Y range or autoscale of a chart or graph |
| `legend(target, names)` | Legend.vi / LegendGraph.vi | plot names and legend rows of a chart or graph |
| `find(query)` | - | search everything LabVIEW offers: ~1,170 palette objects (marked if they cannot be placed) and ~19k library/example VIs |
| `terms(vi_path, label)` | getNode | a node's terminals (index, name, direction, wire state), or a VI file's connector pane |
| `connector(vi_path, label, cell)` | connector | put a control/indicator on a connector-pane cell, so the VI can be called as a subVI |
| `case(target, action, arg)` | case | Case Structure frames: getFrames, addFrame, delFrame, setFrameNames |
| `guide(topic)` | - | the rules and recipes learned on LabVIEW 2026 (terminal orders, wire kinds, structures, values, errors) |
| `batch(steps)` | - | many tool calls in one request; stops at the first failure |
| `raw(verb, ...)` | any | send any Gateway verb |

`target` is a VI path with a resolver suffix: `a.vi%WhileLoop|L1`, `a.vi%NumericConstant|N`.
Placing with a resolver puts the object inside that structure.

Errors (a Gateway `ERROR ...` reply, a refused path, Bridge not running) come back to the MCP client as tool errors
with the reason in the text.

`tools/weather_station.py` (Case Structure with three frames) and `tools/pid_control.py` (PID loop with a simulated
first-order plant, shift registers, chart) are larger examples built the same way.

`tools/live_check.py` checks the whole toolset against LabVIEW (32 checks, ~3.5 min from an empty helper cache:
subVI call, arrays, clusters, string case structure, library VI, graphs, typed and 2D controls, enum constants,
properties, Formula Node, an Event Structure stopped by a signalled Value Change); `tools/probe_palette.py` re-checks which palette objects can be placed.

`tools/demo.py` builds a full example (While Loop, Random Number, Wait 100 ms, indicator, Stop button) and checks
that it has no broken wires and no errors.

## Safety

- Write tools (and write verbs sent through `raw`) only touch absolute `.vi`/`.vit`/`.ctl` paths under `~/Projects` and `~/.cache/lvmcp-spike` (`ALLOWED` in `lvmcp/server.py`).
- Before the first write to an existing VI, a copy is saved as `<name>.bak.vi` (`.bak.ctl`, `.bak.vit`). An existing
  backup is never overwritten, so it keeps the oldest state.
- LabVIEW holds one VI per name. If `x.vi` is open from one folder, Gateway would silently edit that VI when asked
  for `x.vi` in another folder and save it over that file. Every call is refused while a same-named VI is open from
  a different path, or from a path this server did not open, or when LabVIEW reports another file under that name
  (a subVI loaded by an open caller); `close` it first. Which VI was opened from where is
  kept in `~/.cache/lvmcp/opened.json` (tied to Bridge's pid), so new server sessions know it too.
- LabVIEW listens on IPv4 only (`0.0.0.0:6340`); on Fedora the `libvirt` zone already rejects it, so the rule above
  for the default zone is enough. Check with `firewall-cmd --get-active-zones` if you add zones.

## Limits

- One request at a time. A request that times out (30 s) may still finish inside LabVIEW.
- Bridge closes each connection itself, so for ~60 s after a Bridge stops, the port has TIME_WAIT entries and a new
  Bridge fails with error 60. `start_bridge` waits for them to clear first.
- `labview64 <file>` (or a double click) starts a new LabVIEW process with its own copy of the VI, which does not see
  the edits. Open VIs with the `open` tool instead: it uses Ctrl+O in Bridge's process. A VI you open there by hand
  blocks calls until you close it, because the server cannot tell its path.
- `new_vi` fails with `ERROR 1357` (Save:Instrument) while a VI with the same name is open: `close` it first.
- Terminal indices differ per node (Wait (ms) has its output at index 0). Check with `wires` after wiring.
- A wire that crosses a loop border creates an auto-indexed tunnel; set it Regular with `loop(target, "tunnel:0", "0")`.
- `open`/`run`/`close` send key events to LabVIEW windows (X11/XWayland, no screenshots): it needs a desktop session and the
  stock LabVIEW file dialog.
- Property writes the Gateway lacks run through helper VIs in vendor/ (Props, Chart, Legend, Defaults): each one
  resolves the target with Gateway's ReferenceResolver, writes the property or calls the method, and saves the VI.
- `set_prop`, `get_prop` and `invoke` generalise that: `vendor/tpl/<Class>.vi` resolves the target and casts it to a
  VI Server class; `PropSetup.vi` (Property Node `Set Properties[]`) and `MethodSetup.vi` (Invoke Node
  `Set Method`) point a copy at the property or method by name, and the copy is cached in
  `~/.cache/lvmcp-spike/props`. Building the class templates needed LabVIEW's "Show VI Scripting functions,
  properties and methods" option (Tools > Options > VI Server). `tools/catalog_props.py` regenerates
  `lvmcp/properties.json` and `methods.json`.
- Resizing generic controls is impossible through VI Server (Bounds is read-only); set sizes when placing.
- Free labels: Gateway's `place` fails on them, so `place` refuses them; `note` creates them with New VI Object
  (block diagram only).
- 2D+ array constants are made from a cached typedef (`~/.cache/lvmcp-spike/props/TD_*.ctl`) and then disconnected
  from it; 2D+ arrays inside clusters are refused. Typedefs are plain: LabVIEW ignores a scripted Control VI Type
  write, so `set_prop` refuses it (make strict typedefs in the Control Editor). Application builds are not covered: LabVIEWCLI needs VI Server TCP enabled.
- Set `LVMCP_TIMEOUT` (seconds) for Gateway calls longer than 30 s. If Bridge stops, the next call restarts it.

`lvmcp/guide.md` (served by the `guide` tool, and summarized in the server instructions) holds what an AI client needs
to build VIs without trial and error.

## License

[MIT](LICENSE). Third-party components in `vendor/gateway/`, `lvmcp/lv_flat.py` and `lvmcp/style_codes.json` are
under the MIT License (see `vendor/gateway/LICENSE`).
