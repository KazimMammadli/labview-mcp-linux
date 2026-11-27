# lv-mcp guide (LabVIEW 2026 Q3, verified live)

## Workflow
1. `ping` (or `start_bridge` if Bridge.vi is not reachable).
2. `new_vi(path)`: absolute `.vi` path under ~/Projects or ~/.cache/lvmcp-spike.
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
- Constants: `numconst` (I32 unless set with fmt `frc`), `strconst`, `False Constant`/`True Constant`.
- Arrays and clusters (constants, controls, indicators): `create(vi, "DBL[]", "x,y", "Arr")`,
  `create(vi, "cluster(DBL, string)", "x,y", "G", what="control")`, `what="indicator"` for results. Elements get the
  labels `<label>_e` (array) and `<label>_0`, `<label>_1`, ... (cluster). Arrays are 1D (`T[][]` is refused);
  nest them inside clusters or clusters inside them freely. By hand: place the shell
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
- These run helper VIs from vendor/ (a few seconds each) and save the target VI, including any unsaved edits made
  to it by hand in LabVIEW.
- Resizing is not possible: LabVIEW's VI Server has no writable size for generic controls (Bounds is read-only).
  Give `w,h` when placing.

## Errors
- 1054: unknown style/class for place. 1055: wrong terminal index or resolver target. 1057: wrong class in resolver.
- 1061: object cannot be placed (palette category). 1073: VI is running (stop it first).
- 1357 on new_vi: a VI with that name is open (`close` it). 60 on Bridge start: port still in TIME_WAIT.
- "is open in LabVIEW from ...": another VI with the same name is open; `close` it.
