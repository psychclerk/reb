# reb — a standalone Rebol-like dialect for Python

`reb` is a complete, standalone Rebol-style dialect interpreter: it does not
need pylua. It ships its own wxPython GUI library (`reb_gui.py`) and its own
transpiler (`rebcompiler.py`); the original `pylua_*` files still work as an
optional fallback backend:

- **Blocks are data.** `[print "hi"]` is a first-class value until you `do`
  or `reduce` it.
- **Words, set-words, get-words, lit-words, paths, pairs.** `name: value`,
  `:name`, `'name`, `np/mean`, `400x300`.
- **Python interop is untouched.** `import` returns real Python modules and
  paths reach into them: `math/sqrt 16`, `np/mean [1 2 3]`, `frame/describe`.
- **VID-style GUI in blocks.** `view [window "Demo" button "Go" [...]]`
  drives `reb_gui` (or `pylua_gui` if `reb_gui` is not importable).
- **Rebol vocabulary.** Core words like `case`, `switch`, `find`, `select`,
  `sort`, `foreach`, `attempt`, `throw`/`catch` and refinements like
  `copy/deep` behave the way Rebol scripts expect.

## Running

```bash
python reb.py examples/hello.reb
python reb.py examples/numpy.reb          # needs numpy + pandas
python reb.py examples/todo.reb           # sqlite3 + VID todo app (wxPython)
python reb.py examples/todo-pro.reb       # menus, child windows, status bar (wxPython)
python reb.py examples/gui-demo.reb       # needs wxPython (pip install wxPython)
python reb.py -e 'Rebol [] print 2 + 3'
python rebcompiler.py script.reb          # transpile to a standalone .py
python -m pytest tests/                   # test suite, headless (GUI tested via a mock)
```

## rebcompiler.py

```bash
python rebcompiler.py script.reb [output.py]
```

Transpiles a reb script into a plain Python file (the same compilation
`--jit` performs) plus a bootstrap that builds the reb runtime. The generated
file needs only Python and the `reb` package next to rebcompiler.py — no
pylua — and behaves exactly like `reb.py script.reb` (including running from
the original script's folder).

A script must start with a `Rebol [...]` dialect header; the header block is
skipped (it can hold metadata).

`reb.py` runs a script **from the script's own folder**: relative paths
(`todo.db`, output files, ...) resolve next to the `.reb` file, no matter
where you launched the command from. Scripts can also read the location
explicitly via the `script-dir` word (also `__dir__` / `__file__`).

## Language

```rebol
Rebol [
    Title: "tour"
]

; set-words bind; words resolve at do time
count: 10
name: "reb"

; functions: spec block with optional type annotations and /local
greet: func [who [string!]] [
    return join "Hello, " who
]
print greet name

; infix operators are left-associative with no precedence; parens group
print (2 + 3) * 4          ; 20

; blocks are data until evaluated
code: [print "deferred"]
append code [print "!"]
do code

; control flow
either count > 5 [ print "big" ] [ print "small" ]
foreach v [a b c] [ prin v ]
repeat i 3 [ prin i ]
n: 0  while [n < 3] [ n: n + 1 ]
until [ n: n - 1  n = 0 ]

; series
b: copy [1 2 3]  append b 4  print length? b   ; 4
print pick b 2                                  ; 2
print first b                                   ; 1
print last b                                    ; 4

; reduce evaluates words at the top level; compose replaces parens
x: 10
probe reduce [x 20]           ; [10 20]
probe compose [x (1 + 2)]     ; [x 3]

; all / any
probe all [1 2 3]             ; 3
probe any [none 5]            ; 5
```

### Python interop

```rebol
math: import "math"
print math/sqrt 16              ; 4 — paths call into Python objects

np: import "numpy"
print np/mean [1 2 3 4 5]       ; blocks pass as data

pd: import "pandas"
frame: pd/DataFrame (dict [a [1 2 3] b [4 5 6]])
print frame/describe

os: import "os"
print os/getcwd                 ; zero-arg callables just evaluate
```

Callables with required parameters consume Rebol-style arguments from the
stream; operators bind tighter than call arguments, so `print 1 + 2` prints
`3`. Optional parameters bind an explicit following paren, which is how
sqlite3 parameter binding works:

```rebol
conn/execute "INSERT INTO todos (task) VALUES (?)" (reduce [text])
conn/commit
```

Every public `reb_gui` function is also reachable as a plain word
(`entry_get`, `table_rows`, `label_text`, ...) — words defined by the script
keep precedence. In VID faces, prefer the face-path style below.

### reb modules from PyLua

The interpreter (`pylua.py`) accepts `.reb` modules:

```python
; main.pylua
import utils.reb
print(utils.double(21))     ; reb functions are callable from PyLua
print(utils.greeting)
```

## GUI: the view dialect (VID)

`view` walks a block and drives `reb_gui`:

```rebol
Rebol []

view [
    window "Demo" 420x220
    text "Temperature converter"
    below
    celsius: field "20"
    across
    button "To Fahrenheit" [
        c: to-integer celsius/text
        fahrenheit/text: c * 9 / 5 + 32
    ]
    button "Quit" [ quit ]
    below
    fahrenheit: field "68" size 120x30
]
```

| Word | Effect |
|---|---|
| `window "T" 400x300` | create the main window (optional; defaults are used) |
| `panel` | new sub-panel with its own vertical layout |
| `across` / `below` / `return` | layout flow (horizontal row / back to vertical) |
| `text "..."` | label |
| `field "def"` / `area` / `entry` / `textarea` | input widgets |
| `button "Go" [ ... ]` | button; the block runs on click, in the script's context |
| `check "Label"` (+ `on`/`off`) | checkbox |
| `radio "Label"` | radio (grouped per window) |
| `drop data ["a" "b"]` | dropdown with items |
| `slider 0 100` / `progress 0` | slider / progress gauge |
| `table columns ["Id" "Task"]` | list-control table (see `examples/todo.reb`) |
| `richtext "initial"` | rich text editor (needs `reb_richtext`) |
| `sheet 10x5` / `datagrid` | spreadsheet grid, rows x cols (needs `reb_sheets`) |
| `size 200x30` `color "red"` `bg "#eee"` `tooltip "..."` | attributes on the last widget |
| `data [...]` | set table rows or dropdown items |
| `do [...]` | run a block after layout, before the event loop starts |
| `menu "File" [...]` | menu bar: `item "Label" [...]`, `separator`, `submenu "T" [...]` |
| `statusbar 2` | status bar with N fields (`sb: statusbar 2`, then `statusbar_set_text`) |
| `on-click [...]` `on-change [...]` `on-select [...]` `on-enter [...]` | event blocks |
| `word:` before a widget | binds the widget into the script context (e.g. `name: field`) |
| `quit` | exit the event loop |

### Face paths: `face/attribute` and `face/attribute: value`

Every widget created by VID is registered with its kind, so face attributes
read and write through the `reb_gui` getters/setters with path syntax —
no `entry_get`/`entry_set` calls needed:

```rebol
view [
    window "Todo" 470x420
    tasks: table size 445x240 columns ["Id" "Task" "Status"]
    new-task: field "" size 445x30
    status: text ""
    button "Add" [
        text: new-task/text              ; read an entry
        new-task/text: ""                ; clear it
        tasks/data: load-rows            ; set table rows
        status/text: rejoin ["open: " (task-count 0)]
    ]
]
```

Available attributes per face kind:

| Kind | Read (`face/attr`) | Write (`face/attr: value`) |
|---|---|---|
| `field` / `entry` | `text`, `value` | `text`, `value` |
| `area` / `textarea` | `text`, `value` | `text`, `value` |
| `text` (label) | — | `text` |
| `button` | — | `text` |
| `check` | `value`, `checked` | `value`, `checked`, `text` |
| `radio` | — | `text` |
| `drop` | `text`, `value`, `selected` | `text`, `value`, `items` |
| `slider` / `progress` | `value` | `value` |
| `table` | `selected` (first selected row index) | `data`, `rows` |
| `richtext` | `text`, `value`, `html`, `rtf` | `text`, `value`, `html`, `rtf` |
| `sheet` / `datagrid` | `rows`, `cols`, `selection` | `data`, `rows`, `cols`, `labels` |

Reads yield `none` when a gui getter returns nothing; `tasks/selected` is
`-1` when no row is selected. Set-paths also work on plain values:
`d/key: value` for dicts, `block/1: value` for series, and `obj/attr: value`
for Python objects.

Everything inside event blocks is the full dialect **plus Python**: imported
modules are usable directly in callbacks.

Window and panel surfaces use the classic Windows grey dialog background
(`wx.SYS_COLOUR_BTNFACE`), so apps match native Windows form/dialog windows
instead of plain white or wx's raw default.

Widgets never overlap: every widget is automatically placed into its parent's
current sizer when created (even if the script never calls `layout_add`), and
an explicit `layout_add` re-parents the widget into the target sizer. Widgets
created before the window's sizer is attached are adopted when the sizer is
set (`layout_vertical` / `layout_set_top`).

Beyond the VID words, every `reb_gui` function is a plain word, which is
how scripts do the full GUI lifecycle: child windows (`window "T" 360 220`,
`window_close`, `window_show`, `window_on_close`), dialogs (`message`,
`confirm`, `ask_input`), toolbars and status bars. Pass reb functions as
callbacks with `(...)` -- `(func [] [ ... ])`; gui callbacks may be declared
as `func []` or `func [evt]` (missing args bind `none`, extras are dropped).
See `examples/todo-pro.reb` for menus, a child details window with
open/close/reopen lifecycle, a status bar and a confirm dialog.

`view` blocks until the window is closed (it runs `reb_gui.mainloop()`);
closing the window or pressing a button wired to `quit` returns control to
the script. Use `do-events` only when you created windows manually with
`gui/window` and want to run the event loop yourself.

## GUI module stack (no pylua required)

The runtime ships its own reb-prefixed helpers and prefers them; the original
`pylua_*` modules are used only as a fallback when a `reb_*` module is not
importable. Every public function of the gui module becomes a plain word in
the dialect:

- `reb_gui.py` — the wxPython GUI library (windows, layouts, widgets, menus,
  dialogs, status bars). Bound as `gui` plus one word per function
  (`entry_get`, `table_rows`, `label_text`, ...).
- `reb_richtext.py` — rich text editor widget (`richtext`, `richtext_get/set_text`,
  `richtext_get/set_html`, `richtext_get/set_rtf`, `richtext_bold`,
  `richtext_font`, `richtext_on_change`, ...). In VID: `doc: richtext "hello"`,
  then `doc/text`, `doc/html`, `doc/rtf`; `on-change [...]` fires
  `richtext_on_change`.
- `reb_sheets.py` — spreadsheet grid (`datagrid`, `get/set_cell`,
  `get/set_row_count`, `get/set_col_count`, `set_col_labels`,
  `get_selection`, `load_csv`/`save_csv`, `sort_by_col`,
  `on_cell_change`, `on_cell_select`). In VID: `g: sheet 10x5`, then `g/rows`,
  `g/cols`, `g/labels`, `g/selection`, and `g/data: [["a" "b"] ["c"]]`
  fills cells row by row; `on-change [...]` fires `on_cell_change` and
  `on-select [...]` fires `on_cell_select`.
- `reb_idehelper.py` — code completion engine for editor widgets
  (`attach editor`, `complete editor`, `detach editor`, `get_completions`,
  `get_symbols`).
- `pyluacompiler` (optional) — PyLua → Python transpiler, still honoured for
  `--jit` pre-compilation of imported `.pylua` modules; only its entry points
  `compile_pylua_to_py` / `compile_to_native` are bound.

## JIT compilation (`--jit`)

```sh
python reb.py --jit examples/hello.reb
```

`--jit` compiles the script to Python before running it:

- set-words, arithmetic (reb's left-associative infix), `if`/`either`,
  `foreach`/`repeat`/`loop`/`while` and reb `func` definitions become real
  Python control flow and closures,
- natives with static arity (`print`, `rejoin`, `append`, `import`,
  `view`, ...) become direct runtime calls,
- everything the static compiler cannot prove - calls to script-defined
  functions or Python callables with arguments (dynamic arity), paths
  followed by arguments - falls back to the normal interpreter for the
  remainder of that block, so a compiled run is always semantically
  identical to the interpreted one.

The generated source is cached as `<script>.jit.py` next to the script
(and regenerated automatically when the source changes), so you can read
what was compiled. Hot numeric/loop code typically runs 2-3x faster;
GUI scripts compile their top level and run widget callbacks through the
interpreter as before.

`--jit` also uses `pyluacompiler`: when a script does `import foo` and a
`foo.pylua` source exists next to the script (and no `foo` Python module
is installed), it is transpiled once to native `foo.py` via
`pyluacompiler.compile_pylua_to_py`, so the import runs as compiled
Python.

## Architecture

```
reb/
  values.py     value types: Word, SetWord, GetWord, LitWord, Path, Block,
                Paren, Pair, NONE + form/mold; RebolFunction (callable from
                Python, so PyLua can call reb functions)
  lexer.py      source -> values (newline-insensitive; ; comments; ".." and
                {..} strings; NxM pairs; a/b/c paths)
  evaluator.py  do-semantics: words resolve to values, callables consume
                arguments, infix ops left-associative, blocks are data;
                Python callables invoked via signature introspection
  natives.py    native words (control flow, series, strings, import, view,
                Rebol core vocabulary, refinements)
  vid.py        the view dialect walker over reb_gui (pylua_gui fallback)
  compiler.py   --jit: compiles reb statements to Python (static subset,
                interpreter fallback for the rest) + .jit.py cache
  jitrt.py      runtime helpers for JIT-compiled code (word access with
                Context semantics, operators, control-flow fallbacks)
reb.py          CLI runner
rebcompiler.py  reb -> Python transpiler (standalone .py output)
reb_gui.py      the standalone wxPython GUI library used by vid.py
reb_richtext.py rich text editor widget (VID word `richtext`)
reb_sheets.py   spreadsheet grid (VID words `sheet`/`datagrid`)
reb_idehelper.py    code completion engine (`attach`, `complete`)
pylua.py / pylua_*.py   the original PyLua stack (optional fallback backend;
                pyluacompiler is used by --jit for imported .pylua modules)
```

Status: experimental prototype. Implemented Rebol vocabulary includes
`case`, `switch`/`switch/default`, `find`, `select`, `remove`, `clear`,
`sort`, `reverse`, `unique`, `replace`, `uppercase`/`lowercase`/`trim`,
`absolute`, `negate`, `round`, `power`, `random`, `attempt`, `throw`/`catch`,
type predicates (`block?`, `string?`, `integer?`, `decimal?`, `word?`,
`logic?`) and the `copy/deep` refinement (refinement dispatch happens
through path syntax, so `switch/default` works the same way). Not
implemented (yet): general refinements on all natives, `parse`, tags/urls
as literal types, `bind`, contexts as values.

## Files

- `reb/` — the dialect package (interpreter, natives, VID, JIT compiler)
- `reb.py` — CLI runner (interpret, `--jit`, `-e`)
- `rebcompiler.py` — reb → Python transpiler
- `reb_gui.py`, `reb_richtext.py`, `reb_sheets.py`, `reb_idehelper.py` — the
  standalone GUI stack
- `examples/` — hello, numpy/pandas interop, VID GUI demo, todo apps
- `tests/` — pytest suite (headless; VID tested against mock gui/side modules)
