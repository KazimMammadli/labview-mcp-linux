# lv-mcp guide (LabVIEW 2026 Q3, verified live)

## Workflow
1. `ping` (or `start_bridge` if Bridge.vi is not reachable).
2. `new_vi(path)`: absolute `.vi` path under the folders in LVMCP_ROOTS (default ~/Projects).
3. `place` objects with unique labels; `terms(vi, label)` to see a node's terminals; `wire`.
4. Check: `wires` must show no `broken: 1`, `errors` must show `Errors list = ''`. Then `cleanup`.
5. `run(vi, seconds)` then `get_value("vi%Control|<indicator>")`; `set_value` on controls while it runs.
6. `save_defaults` keeps control values; `close` before `new_vi` reuses the same file name.
Use `batch` for long builds: one request, stops at the first failing step.

## Placing objects
- `type` = palette name (`While Loop`, `Add`, `Wait (ms)`, `Numeric Control (modern)`), a library VI name
  (`Simple Error Handler`), an absolute subVI path, or `any:<style code>`. `find(query)` lists all of them.
- Front-panel objects (controls, indicators, charts, buttons) need `x,y,w,h`; that location is used on the front panel
  AND as their place in the diagram, so pick panel-friendly positions.
- Structures and growable nodes need `x,y,w,h` too.
- Target part of the VI: `vi|BD` (default) or `vi|FP`; then the resolver.
- Inside a structure: `vi%WhileLoop|L1`, `vi%ForLoop|L1`, `vi%GObject|CS1%Case#|0` (frame 0 of case CS1). Positions
  are relative to that diagram. Front-panel objects placed this way get their terminal inside the structure.
- Charts: use `Waveform Chart (modern)` (21717). `Waveform Chart` (21010) is a palette category and fails (1061).
- Growable nodes: the height sets the input count, 8 px per element (`Bundle` at `x,y,20,16` = 2 elements).
- Constants: `numconst` (I32 unless set with fmt `frc`), `strconst`; a boolean constant is `create(vi, "bool", ...)`
  then `set_value(..., "true", "expr")`. Typed constants: `create(vi, "U16", ...)`, `create(vi, "enum(Idle, Run)", ...)`.
- Typed elements: `create(vi, "U8", "x,y", "B", what="control")`, `"SGL"`, `"enum(Idle, Run, Stop)"` (panel and
  diagram); any number type, bool, string, enum.
- Arrays and clusters (constants, controls, indicators): `create(vi, "DBL[]", "x,y", "Arr")`,
  `create(vi, "cluster(DBL, string)", "x,y", "G", what="control")`, `what="indicator"` for results. Elements get the
  labels `<label>_e` (array) and `<label>_0`, `<label>_1`, ... (cluster). `T[][]` works anywhere, also inside clusters
  (a 2D constant is made from a cached typedef); nest arrays inside clusters or clusters inside them freely. By hand: place the shell
  (`Array (block diagram constant)`, `Cluster Constant`, `Array (modern)`, `Cluster (modern)`) on `vi|BD` or `vi|FP`,
  then place the element inside with `vi|FP%GObject|<shell label>`.
- `find` marks the 28 palette objects that cannot be placed by script; `Race Structure` and `Plug-In Control True`
  crash LabVIEW and are refused.

## Terminal order
Always confirm with `terms`. Outputs usually come first:
- Add / Subtract / Multiply / Divide: 0 = result, 1 = y, 2 = x (Subtract is x-y, Divide is x/y).
- Wait (ms): 0 = millisecond timer value (out), 1 = milliseconds to wait (in).
- Round Toward -Infinity: 0 = out, 1 = x. Random Number (0-1): 0 = number.
- In Range and Coerce: 0 = In Range?, 1 = coerced(x), 2 = lower limit, 3 = x, 4 = upper limit.
- Select: 0 = out, 1 = f, 2 = s (boolean), 3 = t.
- Bundle: 0 = output cluster, 1 = cluster input (leave unwired), 2.. = elements.
- SubVIs: Terms[] index = connector-pane cell; `terms(subvi_path)` shows the pane.

## Wire kinds
`wire(vi, "src|dst", "srcKind|srcIdx|dstKind|dstIdx")`, labels of the two objects:
- `c|0` control, indicator or constant terminal. `n|<i>` node terminal i.
- `i|0` loop iteration counter (source label = loop label). `st1|0` While Loop stop terminal (stop if true).
- For Loop count: wire into the loop with `n|0` (`"C10|L1", "c|0|n|0"`).
- Case selector: `cs|-1` (outer selector terminal) from outside; `cs|<i>` is the selector value INSIDE frame i (source).
- Shift registers: see "shift register".
- A wire crossing a loop border creates an AUTO-INDEXED tunnel: afterwards `loop("vi%WhileLoop|L1", "tunnel:0", "0")`
  sets it Regular (`tunnel:0`, mode `-2` counts tunnels).

## Shift register
1. `loop("vi%WhileLoop|L1", "addSR", "<y>")` once per register (SR0, SR1, ... in creation order).
2. Wire the right side right away (an unwired right terminal breaks the VI). Kinds, `|<n>` picks register n:
   - `sli0|<n>` previous value (source, inside), `sri0|<n>` new value (sink, inside),
   - `slo0|<n>` initial value (sink, outside, unwired = 0), `sro0|<n>` final value (source, outside).
   Example: `("L1|AddI", "sli0|1|n|2")`, `("AddI|L1", "n|0|sri0|1")`.

## Case structure
1. `place(vi_or_loop, "Case Structure", "x,y,w,h", "CS1")`, wire the selector: `("Floor|CS1", "n|0|cs|-1")`.
   A numeric selector gives frames `0, Default` and `1`; a boolean gives False/True.
2. More frames: `case("vi%GObject|CS1", "addFrame", "<frame>,1")`; list them with `getFrames`.
3. Names for string/enum selectors: `case(..., "setFrameNames", "red, green, blue, Default")`.
4. Put code in a frame: `place("vi%GObject|CS1%Case#|<n>", ...)` (inside a loop the resolver still finds CS1).
5. Output: wire each frame's value to the same outside terminal; LabVIEW reuses one output tunnel. Every frame must
   wire it, or `errors` reports "Missing assignment to tunnel".

## Values
- Constants: `set_value("vi%NumericConstant|N", "15")` (fmt `frc` for DBL), `("vi%StringConstant|S", "text", "str")`.
- Controls: `set_value("vi%Control|SP", "50")` sets the live value (VI open); `save_defaults` makes it stick.
- Any type with fmt `expr`: `[1, 2, 3]`, `[[1,2],[3,4]]`, `c:(1.5, s:text, b:true)`; enums by item name.
- `get_value` returns `5.0 (DBL)`, `[1.0, 2.0] (Array)`, `{a=1, b="x"} (Cluster)`; live while the VI is open.
- `create` builds DBL, bool and string elements (I32 too for constants); panel numbers are always DBL. Wire
  arrays straight to array indicators or to `Add Array Elements`, `Index Array`, ...
- Two separate reads of a running VI can come from different loop iterations.

## SubVI
1. Build the VI with front-panel controls/indicators, then `connector(vi, "<label>", <cell>)` for each
   (default 4x2x2x4 pane: cells 0-11; inputs usually left cells, outputs right cells).
2. In the caller: `place(caller, "/abs/path/sub.vi", "x,y", "S1")`, check `terms(caller, "S1")`, wire by index.
3. Caller and subVI copies must stay in the same folder relation (the caller finds the subVI by relative path).

## Library VIs
- `find("error handler")`, `find("pid")`, `find("spreadsheet")`, `find("fft")`: kind `vi` can be placed by name or
  path, kind `palette` by name, kind `example` is a complete program to `open`/`run`.
- Polymorphic and toolkit VIs (e.g. PID.vi) place fine; `terms` shows their inputs. Cluster inputs (PID gains) take a
  `Bundle` with matching element types.

## Front panel
- `move("vi%Control|Weather", x, y)` moves a front-panel object; `move("vi%GObject|L1", x, y)` a diagram object.
- `chart_scale("vi%Control|Chart", 0, 100)` fixes the Y range of a waveform chart, waveform graph or XY graph;
  `autoscale=True` turns autoscale on.
- `legend("vi%Control|Chart", "SP, PV")` names the plots (in Bundle order) and shows one legend row per name; works
  for charts and graphs.
- `save_defaults(vi)` stores the current control values (set with `set_value`) as defaults.
- These run helper VIs from lvmcp/vendor/ (a few seconds each) and save the target VI, including any unsaved edits made
  to it by hand in LabVIEW.
- Resizing: generic controls have no writable size (Bounds is read-only); give `w,h` when placing. Some classes
  have one: String `Size`, Boolean `Button Size`, structures via `invoke(s, "Auto Size")`.

## Properties and methods (any object)
- `set_prop(target, prop, value)` / `get_prop(target, prop)`: every VI Server property by its long name.
  `props(cls, query)` lists them for Control, Numeric, Digital, Enum, Ring, String, Boolean, Array, Cluster,
  GraphChart, GObject, Node, Constant, NumericConstant, EnumConstant, Structure, EventStructure, Formula, VI.
  The class comes from the object; pass `cls` to override.
- Sub-properties use `:` (`Position:Left`, `Data Entry Limits:Maximum`); `.` follows a returned object
  (`Label.Text` renames, `Caption.Text`, `Label.BG Color`).
- Examples: `Visible false`, `Disabled 2` (I32: 0 enabled, 1 disabled, 2 greyed), `Indicator true` (control ->
  indicator), `Representation 6` (Extended, Double, Single, Long, Word, Byte, Unsigned Long, Unsigned Word,
  Unsigned Byte, ... index), `Strings[] [Off, On]` (enum/ring items), `Tip Strip`, `Value (Signaling) true` (fires
  Value Change events in a running VI), `Formula Expression "y = x*x;"`, `Breakpoint Status`.
- The VI itself: target is the bare path: `set_prop("a.vi", "VI Description", "...")`,
  `Front Panel Window:Title`, `Execution:Is Reentrant`.
- Values: guessed as bool, DBL, string, DBL[] or string[]; give `type` otherwise (`I32`, `U32` for colors,
  `cluster(I32, I32)`). Colors are 0xRRGGBB numbers.
- `invoke(target, method, args, types)` calls a method (`methods(cls)` lists them): `invoke(f, "Add Input",
  {"Name": "x", "Position": "0"})` on a Formula Node, `"Change to Control"` on a constant, `"Create:Local Variable"`
  on a control, `"Add Frame"` on an Event Structure, `"Reinitialize To Default"`, `"Get Handled Events"`.
  Input names are matched without spaces; a guessed number type LabVIEW refuses is corrected automatically.
- `configure_node(target, names)`: point a Property Node / Invoke Node in your VI at properties / a method (wire
  its reference first, the class comes from that wire).
- The first call for a class/property/type builds a small helper VI (~7 s, cached in
  the cache's props folder); later calls take ~2-3 s.

## Formula Node
`place(vi, "Formula Node", ...)`, `invoke(f, "Add Input", {"Name": "x", "Position": "0"})`, `"Add Output"` likewise,
`set_prop(f, "Formula Expression", "y = x*x + 1;")`; `terms(vi, "F1")` then lists x (input) and y (output).

## Event Structure
1. Inside a While Loop: `place("vi%WhileLoop|L1", "Event Structure", ...)`; frame 0 is Timeout (wire a numconst to
   the structure's terminal `n|2` for the timeout in ms).
2. `invoke("vi%GObject|EV", "Add Frame")`, then `event_case("vi%GObject|EV", 1, "Value Change", "vi%Control|Stop")`;
   VI/app events without control: `event_case(..., 0, "Panel Close?")`.
3. `place` cannot reach event frames: place at top level, then `move_into(obj, "vi%GObject|EV", frame, x, y)`
   (`copy=True` copies). Wire from there as usual; output tunnels use the default value in other frames.
4. Test it: `run(vi, 0)`, `set_prop("vi%Control|Stop", "Value (Signaling)", "true")`, `status(vi)`.

## Type definitions
`new_typedef("/abs/State.ctl", "enum(Idle, Run, Stop)", "State")` creates the typedef; `place(vi + "|FP",
"/abs/State.ctl", "x,y", "S")` adds a linked instance (control; its terminal is on the diagram);
`create(vi, "/abs/State.ctl", "x,y", "C")` a linked constant. Edit the typedef's control with set_prop/delete on the
.ctl path (it has no block diagram). Strict typedefs cannot be scripted (LabVIEW ignores Control VI Type writes).

## Classes
`new_class("/abs/Motor.lvclass", ["/abs/Start.vi"])` makes the VIs member VIs; `place(vi + "|FP",
"/abs/Motor.lvclass", "x,y", "Motor in")` adds a class control. Private data cannot be scripted.

## Comments
`note(vi, "text", "x,y")` puts a free label on the block diagram, `panel=True` on the front panel (`place` cannot
make one).

## Editing existing code
- Put a node into a wire: place it, then `insert(vi, "Src", "Dst", "Node", "n|<in>", "n|<out>")` (indices from
  `terms`).
- Replace an object: `invoke("vi%GObject|X", "Replace", {"path": "/abs/sub.vi"}, {"path": "path"})` or a style.
- Icon: `invoke(vi, "VI Icon:Set From File", {"imagefile": "/abs/icon.png"}, {"imagefile": "path"})`.
- Connector pane pattern: `set_prop(vi, "Connector Pane:Reference.Pattern", "4835", "U32")`.
- Tab Control: `invoke(tab, "Add Page", {"page": "1", "after": "true"}, {"page": "I32", "after": "bool"})`;
  `place(vi + "|FP%Control|Tab", ...)` puts objects on the first page; `to_page(vi, "Obj", "Tab", 2, "x,y")` moves
  one to another page.

## Debugging
- Breakpoint: `set_prop("vi%GObject|A1", "Breakpoint Status", ...)` (props("Node", "Breakpoint")).
- Highlight execution: keep the VI open with its diagram: `open(vi)`, `set_prop(vi, "Block Diagram Window:Open",
  "true")`, `set_prop(vi, "Execution Highlighting?", "true")`; it is not saved and ends when the VI closes.
- Stepping and undo are VI methods: `invoke(vi, "Debugging:Step Over")`, `invoke(vi, "Transaction:Undo")`.
- Documentation: `invoke(vi, "Print:VI To Text", {"Text File Path": "/abs/out.txt"}, {"Text File Path": "path"})`.

## Projects and undo
- `new_project("/abs/p.lvproj", [vi paths])` writes a project file listing them.
- `restore(vi)` puts back the `.bak.vi` saved before this server first changed the VI.
- `status(vi)`: running, idle or closed.

## Errors
- 1054: unknown style/class for place. 1055: wrong terminal index or resolver target. 1057: wrong class in resolver.
- 1061: object cannot be placed (palette category). 1073: VI is running (stop it first).
- 1357 on new_vi: a VI with that name is open (`close` it). 60 on Bridge start: port still in TIME_WAIT.
- "is open in LabVIEW from ...": another VI with the same name is open; `close` it.
