"""VID-like face dialect for reb, driving the pylua_gui (wxPython) module.

Example:

    view [
        window "Demo" 400x300
        text "Hello"
        name: field "world"
        across
        button "Greet" [ print join "Hello, " entry_get name ]
        button "Quit"  [ quit ]
    ]

Layout words: window, panel, across, below, return.
Widget words: text, field, area, button, check, radio, drop, slider,
progress, table. `do [...]` runs a block after layout, before events.
Attribute words apply to the most recent widget: size, color, bg, tooltip,
columns, data, on-click, on-change, on-select, on-enter. For tables,
data sets the rows; for dropdowns, the items.

A `word:` set-word directly before a widget word binds that name to the
created widget inside the script's context, so callbacks can use it.
"""
from .values import NONE, Block, Pair, RebolError, SetWord, Word, truthy

_GUI = None


def _gui_module():
    global _GUI
    if _GUI is None:
        try:
            import pylua_gui as gui
        except ImportError as e:
            raise RebolError(
                "view requires wxPython and pylua_gui.py on the path "
                f"(pip install wxPython): {e}")
        _GUI = gui
    return _GUI


def do_events():
    gui = _gui_module()
    _enter_mainloop(gui)
    return NONE


_MAINLOOP_ACTIVE = False


def _enter_mainloop(gui):
    """Run the wx event loop once; nested calls (second view, do-events)
    return immediately instead of recursing into wx."""
    global _MAINLOOP_ACTIVE
    if _MAINLOOP_ACTIVE:
        return
    _MAINLOOP_ACTIVE = True
    try:
        gui.mainloop()
    finally:
        _MAINLOOP_ACTIVE = False


def _evaluate_operand(block, i, ctx):
    return ctx.eval_ref.eval_operand(block, i, ctx)


class _View:
    def __init__(self, block, ctx):
        self.block = block
        self.ctx = ctx
        self.gui = _gui_module()
        self.win = None
        self.parent = None
        self.top = None
        self.cur = None
        self.pending_name = None
        self.last_widget = None
        self.last_kind = None
        self.post = []

    # ---------- helpers ----------

    def _ensure_window(self, title="Rebol View", width=640, height=480):
        if self.win is None:
            self.win = self.gui.window(title, width, height)
            self.parent = self.win
            self.top = self.gui.layout_vertical(self.win)
            self.gui.layout_set_top(self.win, self.top)
            self.cur = self.top
        return self.win

    def _take_arg(self, i, default=None, want=None):
        # `i` is the position right after whatever the caller has already
        # consumed. Returns (value-or-default, next index); when no argument
        # is taken the index is unchanged.
        if i < len(self.block):
            v = self.block[i]
            if not isinstance(v, SetWord):
                if want is None or isinstance(v, want):
                    if isinstance(v, Word):
                        if self.ctx.has(v.name):
                            return self.ctx.get(v.name), i + 1
                    else:
                        return v, i + 1
        return default, i

    def _add(self, widget, expand=False):
        self.gui.layout_add(self.cur, widget, padding=5, expand=expand,
                            proportion=1 if expand else 0)
        self._bind(widget)
        self.last_widget = widget
        return widget

    def _bind(self, widget):
        if self.pending_name is not None:
            self.ctx.set(self.pending_name, widget)
            self.pending_name = None

    def _kind_fn(self, kind, attr):
        fn = getattr(self.gui, f"{kind}_{attr}", None)
        if fn is None:
            raise RebolError(f"view: '{attr}' not supported for '{kind}' faces")
        return fn

    # ---------- walker ----------

    def run(self):
        i = 0
        n = len(self.block)
        while i < n:
            v = self.block[i]
            if isinstance(v, SetWord):
                self.pending_name = v.name
                i += 1
                continue
            if isinstance(v, Block):
                raise RebolError("view: unexpected block; blocks must follow "
                                 "a widget or on-* word")
            if not isinstance(v, Word):
                raise RebolError(f"view: unexpected value {v!r}")
            i = self._handle(v, i)
        self._ensure_window()
        for body in self.post:
            self.ctx.eval_ref.do_block(body, self.ctx)
        return self.win

    def _handle(self, word, i):
        name = word.name
        n = len(self.block)
        gui = self.gui

        if name == "window":
            title, i = self._take_arg(i + 1, "Rebol View", want=(str,))
            size, i = self._take_arg(i, None, want=(Pair,))
            w, h = (size.x, size.y) if isinstance(size, Pair) else (640, 480)
            self._ensure_window(str(title), w, h)
            self._bind(self.win)
            return i

        if name == "panel":
            self._ensure_window()
            pnl = gui.panel(self.parent)
            sizer = gui.layout_vertical(pnl)
            gui.layout_set_top(pnl, sizer)
            self.gui.layout_add(self.cur, pnl, padding=5, expand=True, proportion=1)
            self.parent = pnl
            self.top = sizer
            self.cur = sizer
            self._bind(pnl)
            self.last_widget = pnl
            self.last_kind = "panel"
            return i + 1

        if name == "across":
            self._ensure_window()
            row = gui.layout_horizontal()
            gui.layout_add(self.cur, row, padding=0, expand=True, proportion=0)
            self.cur = row
            return i + 1

        if name in ("below", "return"):
            self._ensure_window()
            self.cur = self.top
            return i + 1

        if name == "text":
            arg, i = self._take_arg(i + 1, "")
            w = gui.label(self._ensure_window(), str(arg))
            self._add(w)
            self.last_kind = "label"
            return i

        if name in ("field", "entry"):
            arg, i = self._take_arg(i + 1, "")
            default = arg if isinstance(arg, str) else ""
            w = gui.entry(self._ensure_window(), "", default)
            self._add(w, expand=True)
            self.last_kind = "entry"
            return i

        if name in ("area", "textarea"):
            arg, i = self._take_arg(i + 1, "")
            default = arg if isinstance(arg, str) else ""
            w = gui.textarea(self._ensure_window(), "", default)
            self._add(w, expand=True)
            self.last_kind = "textarea"
            return i

        if name in ("table", "listview"):
            cols, i = self._take_arg(i + 1, None, want=(Block,))
            columns = [str(c) for c in cols] if isinstance(cols, Block) else []
            w = gui.table(self._ensure_window(), columns)
            self._add(w, expand=True)
            self.last_kind = "table"
            return i

        if name == "button":
            label, i = self._take_arg(i + 1, "OK")
            action, i = self._take_arg(i, None)
            cb = None
            if isinstance(action, Block):
                body, ctx = action, self.ctx
                cb = lambda _w=None, _b=body, _c=ctx: _c.eval_ref.do_block(_b, _c)
            w = gui.button(self._ensure_window(), str(label), cb)
            self._add(w)
            self.last_kind = "button"
            return i

        if name == "check":
            label, i = self._take_arg(i + 1, "")
            state, i = self._take_arg(i, False)
            w = gui.checkbox(self._ensure_window(), str(label), truthy(state))
            self._add(w)
            self.last_kind = "checkbox"
            return i

        if name == "radio":
            label, i = self._take_arg(i + 1, "")
            w = gui.radio(self._ensure_window(), "radio-group", str(label), label)
            self._add(w)
            self.last_kind = "radio"
            return i

        if name in ("drop", "drop-down", "dropdown"):
            w = gui.dropdown(self._ensure_window(), "", [])
            self._add(w)
            self.last_kind = "dropdown"
            return i + 1

        if name == "slider":
            lo, i = self._take_arg(i + 1, 0)
            hi, i = self._take_arg(i, 100)
            w = gui.slider(self._ensure_window(), "", int(lo), int(hi))
            self._add(w, expand=True)
            self.last_kind = "slider"
            return i

        if name == "progress":
            val, i = self._take_arg(i + 1, 0)
            w = gui.progress(self._ensure_window(), int(val))
            self._add(w)
            self.last_kind = "progress"
            return i

        if name == "size":
            self._require_widget(name)
            arg, i = self._take_arg(i + 1)
            if isinstance(arg, Pair):
                self._kind_fn(self.last_kind, "size")(self.last_widget, arg.x, arg.y)
            else:
                raise RebolError("view: size expects a pair like 200x30")
            return i

        if name == "color":
            self._require_widget(name)
            arg, i = self._take_arg(i + 1, "black")
            self._kind_fn(self.last_kind, "fgcolor")(self.last_widget, arg)
            return i

        if name == "bg":
            self._require_widget(name)
            arg, i = self._take_arg(i + 1, "white")
            self._kind_fn(self.last_kind, "bgcolor")(self.last_widget, arg)
            return i

        if name == "tooltip":
            self._require_widget(name)
            arg, i = self._take_arg(i + 1, "")
            self._kind_fn(self.last_kind, "tooltip")(self.last_widget, arg)
            return i

        if name == "columns":
            self._require_widget(name)
            arg, i = self._take_arg(i + 1, want=(Block,))
            if isinstance(arg, Block):
                self._kind_fn(self.last_kind, "columns")(self.last_widget,
                                                          [str(x) for x in arg])
            else:
                raise RebolError("view: columns expects a block of names")
            return i

        if name == "data":
            self._require_widget(name)
            arg, i = self._take_arg(i + 1, want=(Block,))
            if not isinstance(arg, Block):
                raise RebolError("view: data expects a block")
            if self.last_kind == "table":
                rows = [list(r) if isinstance(r, Block) else r for r in arg]
                self.gui.table_rows(self.last_widget, rows)
            else:
                self._kind_fn(self.last_kind, "items")(self.last_widget,
                                                       [str(x) for x in arg])
            return i

        if name == "do":
            arg, i = self._take_arg(i + 1, want=(Block,))
            if isinstance(arg, Block):
                self.post.append(arg)
            else:
                raise RebolError("view: do expects a block to run after layout")
            return i

        if name.startswith("on-"):
            self._require_widget(name)
            event = name[3:]
            arg, i = self._take_arg(i + 1)
            if not isinstance(arg, Block):
                raise RebolError(f"view: {name} expects an action block")
            body, ctx = arg, self.ctx
            cb = lambda _w=None, _b=body, _c=ctx: _c.eval_ref.do_block(_b, _c)
            kind = self.last_kind
            mapping = {
                "action": ("on_click", ("button", "checkbox", "label", "radio")),
                "click": ("on_click", ("button", "checkbox", "label", "radio")),
                "change": ("on_change", ("entry", "textarea", "slider")),
                "select": ("on_select", ("dropdown",)),
                "enter": ("on_enter", ("entry",)),
            }
            if event not in mapping:
                raise RebolError(f"view: unknown event '{name}'")
            attr, kinds = mapping[event]
            if kind not in kinds:
                raise RebolError(f"view: {name} not supported for '{kind}' faces")
            getattr(gui, f"{kind}_{attr}")(self.last_widget, cb)
            return i

        if name == "quit":
            gui.quit()
            return i + 1

        raise RebolError(f"view: unknown word '{name}'")

    def _require_widget(self, word_name):
        if self.last_widget is None:
            raise RebolError(f"view: '{word_name}' needs a preceding widget")


def view(block, ctx):
    if not isinstance(block, Block):
        raise RebolError("view expects a block of faces")
    v = _View(block, ctx)
    win = v.run()
    _enter_mainloop(v.gui)
    return win
