"""VID-like face dialect for reb, driving the reb_gui (wxPython) module.

Example:

    view [
        window "Demo" 400x300
        text "Hello"
        name: field "world"
        across
        button "Greet" [ print join "Hello, " entry_get name ]
        button "Quit"  [ quit ]
    ]

Layout words: window, panel (with optional body block), across, below,
return, splitter (with a body block of exactly two panels), tabs.
Widget words: text/lab, field/fld, area, editor, button/btn, check,
radio, drop/drop-list, slider, progress, table, text-list, base/box,
image. As in Rebol VID, an optional size (pair or width integer) may
follow a face:  button "OK" 100x30  /  field 200.

Rebol color words (red, blue, teal, ...) after a face color it:
font color for widgets, background for panel/base. `space <n>` sets
the gap between faces, `pad <n>` offsets the next face.

`data` sets a face's principal value (table rows, entry text,
checkbox state, dropdown items, image file).

Window modifiers: title "...", min-size <pair>, center.
`do [...]` runs a block after layout, before events.

Absolute positioning (`at`, `origin`) is not supported by the sizer
layout and raises a clear error.
Attribute words apply to the most recent widget: size, color, bg, tooltip,
columns, data, on-click, on-change, on-select, on-enter. For tables,
data sets the rows; for dropdowns, the items.

A `word:` set-word directly before a widget word binds that name to the
created widget inside the script's context, so callbacks can use it.
"""
from .values import NONE, Block, Pair, RebolError, SetWord, Word, truthy

_GUI = None


def _import_first(*names):
    """Import the first available module (reb_* preferred, pylua_* fallback)."""
    import importlib
    for name in names:
        try:
            return importlib.import_module(name)
        except ImportError:
            continue
    return None


def _gui_module():
    global _GUI
    if _GUI is None:
        gui = _import_first("reb_gui", "pylua_gui")
        if gui is None:
            raise RebolError(
                "view requires wxPython and reb_gui.py on the path "
                "(pip install wxPython)")
        _GUI = gui
    return _GUI


_SIDE_MODULES = {}
_SIDE_REQUIREMENTS = {
    "richtext": "richtext",
    "sheets": "sheet",
}


def _side_module(logical):
    mod = _SIDE_MODULES.get(logical)
    if mod is None:
        mod = _import_first(f"reb_{logical}", f"pylua_{logical}")
        if mod is None:
            feature = _SIDE_REQUIREMENTS.get(logical, logical)
            raise RebolError(
                f"'{feature}' requires reb_{logical}.py on the path "
                "(needs wxPython)")
        _SIDE_MODULES[logical] = mod
    return mod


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


# ---------- face attribute registry ----------
# Widgets created by VID are registered here so that face paths
# (`new-task/text`, `tasks/data: rows`, ...) map onto the gui
# getter/setter functions of pylua_gui.

MISSING = object()
_VID_KEYWORDS = {
    "window", "panel", "across", "below", "return", "text", "label",
    "lab", "txt", "field", "fld", "entry", "area", "textarea", "table",
    "listview", "button", "btn", "check", "radio", "drop", "drop-down",
    "dropdown", "drop-list", "slider", "progress", "size", "color", "bg",
    "tooltip", "columns", "data", "do", "menu", "statusbar", "quit",
    "richtext", "rich-text", "sheet", "datagrid", "grid", "item",
    "menu-item", "separator", "submenu", "tabs", "splitter", "editor",
    "min-size", "center", "space", "pad", "text-list", "base",
    "box", "image", "bold",
    # Rebol VID color words (applied to the preceding face)
    "black", "white", "gray", "grey", "silver", "red", "green", "blue",
    "yellow", "orange", "pink", "maroon", "purple", "navy", "aqua",
    "cyan", "magenta", "teal", "olive", "lime", "brown", "gold", "beige",
    "ivory", "tan", "khaki", "lavender", "mint", "snow", "coal", "coffee",
    "forest", "leaf", "linen", "sage", "brick", "steel", "violet",
}

# Rebol VID color words -> hex strings understood by reb_gui
REBOL_COLORS = {
    "black": "#000000", "white": "#ffffff", "gray": "#808080",
    "grey": "#808080", "silver": "#c0c0c0", "red": "#ff0000",
    "green": "#00ff00", "blue": "#0000ff", "yellow": "#ffff00",
    "orange": "#ff6600", "pink": "#ff99cc", "maroon": "#800000",
    "purple": "#800080", "navy": "#000080", "aqua": "#00ffff",
    "cyan": "#00ffff", "magenta": "#ff00ff", "teal": "#008080",
    "olive": "#808000", "lime": "#00ff00", "brown": "#a52a2a",
    "gold": "#ffd700", "beige": "#f5f5dc", "ivory": "#fffff0",
    "tan": "#d2b48c", "khaki": "#f0e68c", "lavender": "#e6e6fa",
    "mint": "#b0e0b0", "snow": "#fffafa", "coal": "#404040",
    "coffee": "#6f4e37", "forest": "#228b22", "leaf": "#40a040",
    "linen": "#faf0e6", "sage": "#bcb88a", "brick": "#b22222",
    "steel": "#4682b4", "violet": "#ee82ee",
}

_FACE_KINDS = {}
# keep a reference per registered id so ids are never reused by a
# different (newly created) widget while still registered
_FACE_WIDGETS = {}
_FACE_GETTERS = {
    "entry": {"text": "entry_get", "value": "entry_get"},
    "textarea": {"text": "textarea_get", "value": "textarea_get"},
    "checkbox": {"value": "checkbox_get", "checked": "checkbox_get"},
    "slider": {"value": "slider_get"},
    "progress": {"value": "progress_get"},
    "dropdown": {"text": "dropdown_get", "value": "dropdown_get",
                 "selected": "dropdown_selected_index"},
    "table": {"selected": "table_selected"},
    "editor": {"text": "editor_get_text", "value": "editor_get_text",
               "cursor": "editor_get_cursor",
               "modified": "editor_get_modified",
               "selection": "editor_get_selected_text"},
    "tabs": {"selected": "tabs_selected", "count": "tabs_count"},
    "image": {"text": "image_load"},
    "richtext": {"text": "richtext_get_text", "value": "richtext_get_text",
                 "html": "richtext_get_html", "rtf": "richtext_get_rtf"},
    "datagrid": {"rows": "get_row_count", "cols": "get_col_count",
                 "selection": "get_selection"},
}
_FACE_SETTERS = {
    "label": {"text": "label_text"},
    "button": {"text": "button_text"},
    "entry": {"text": "entry_set", "value": "entry_set"},
    "textarea": {"text": "textarea_set", "value": "textarea_set"},
    "checkbox": {"text": "checkbox_text", "value": "checkbox_set",
                 "checked": "checkbox_set"},
    "radio": {"text": "radio_text"},
    "slider": {"value": "slider_set"},
    "progress": {"value": "progress_set"},
    "dropdown": {"text": "dropdown_set", "value": "dropdown_set",
                 "items": "dropdown_items"},
    "table": {"data": "table_rows", "rows": "table_rows"},
    "editor": {"text": "editor_set_text", "value": "editor_set_text",
               "theme": "editor_set_theme",
               "language": "editor_set_language",
               "readonly": "editor_set_readonly",
               "modified": "editor_set_modified"},
    "image": {"data": "image_load"},
    "richtext": {"text": "richtext_set_text", "value": "richtext_set_text",
                 "html": "richtext_set_html", "rtf": "richtext_set_rtf"},
    "datagrid": {"rows": "set_row_count", "cols": "set_col_count",
                 "labels": "set_col_labels"},
}
# face kinds whose getter/setter functions live in a side module
# instead of reb_gui (logical names; reb_* is preferred, pylua_* fallback)
_FACE_MODULES = {
    "richtext": "richtext",
    "datagrid": "sheets",
}


def _face_module(kind):
    modname = _FACE_MODULES.get(kind)
    if modname is None:
        return _gui_module()
    return _side_module(modname)


def face_getattr(widget, name):
    kind = _FACE_KINDS.get(id(widget))
    if kind is None:
        return MISSING
    getter = _FACE_GETTERS.get(kind, {}).get(name)
    if getter is None:
        return MISSING
    fn = getattr(_face_module(kind), getter, None)
    if fn is None:
        return MISSING
    try:
        value = fn(widget)
    except Exception:
        return MISSING
    if value is None:
        return NONE
    return value


def face_setattr(widget, name, value):
    kind = _FACE_KINDS.get(id(widget))
    if kind is None:
        return False
    if kind == "datagrid" and name == "data" and isinstance(value, Block):
        mod = _side_module("sheets")
        for r, row in enumerate(value):
            cells = row if isinstance(row, Block) else [row]
            for c, val in enumerate(cells):
                mod.set_cell(widget, r, c, val)
        return True
    setter = _FACE_SETTERS.get(kind, {}).get(name)
    if setter is None:
        return False
    fn = getattr(_face_module(kind), setter, None)
    if fn is None:
        return False
    if kind == "table" and name in ("data", "rows") and isinstance(value, Block):
        value = [list(r) if isinstance(r, Block) else r for r in value]
    fn(widget, value)
    return True


class _View:
    def __init__(self, block, ctx):
        self.block = block
        self.ctx = ctx
        self.gui = _gui_module()
        self.win = None
        self.parent = None
        self.top = None
        self.cur = None
        self.stack = []
        self.pending_name = None
        self.last_widget = None
        self.last_kind = None
        self.menubar = None
        self.kind_modules = {}
        self.post = []
        # stack of (splitter-widget, [child panels]) for nested splitters
        self._splitter_stack = []
        # VID spacing: `space` sets the gap, `pad` offsets the next face
        self.padding = 5
        self.next_pad = 0
        self.pending_title = None
        # True while the sizer being filled has an expanding child; a
        # body-panel only stretches when its own content stretches
        self.sub_expand = False

    # ---------- helpers ----------

    def _ensure_window(self, title="Rebol View", width=640, height=480):
        if self.win is None:
            if title == "Rebol View" and self.pending_title:
                title = self.pending_title
            self.win = self.gui.window(title, width, height)
            self.parent = self.win
            self.top = self.gui.layout_vertical(self.win)
            self.gui.layout_set_top(self.win, self.top)
            self.cur = self.top
        return self.win

    def _take_arg(self, i, default=None, want=None):
        return self._take_from(self.block, i, default, want)

    def _take_from(self, block, i, default=None, want=None):
        # `i` is the position right after whatever the caller has already
        # consumed. Returns (value-or-default, next index); when no argument
        # is taken the index is unchanged.
        if i < len(block):
            v = block[i]
            if not isinstance(v, SetWord):
                if isinstance(v, Word):
                    if v.name in _VID_KEYWORDS or v.name.startswith("on-"):
                        return default, i
                    if not self.ctx.has(v.name):
                        return default, i
                    v = self.ctx.get(v.name)
                if want is None or isinstance(v, want):
                    return v, i + 1
        return default, i

    def _container(self):
        self._ensure_window()
        return self.parent

    def _add(self, widget, expand=False, proportion=None):
        if proportion is None:
            proportion = 1 if expand else 0
        padding = self.padding + self.next_pad
        self.next_pad = 0
        if expand:
            self.sub_expand = True
        self.gui.layout_add(self.cur, widget, padding=padding, expand=expand,
                            proportion=proportion)
        self._bind(widget)
        self.last_widget = widget
        return widget

    def _take_size(self, i):
        """VID-style inline size after a face: a pair like 100x30 sets
        width and height; a plain integer sets the width. Returns
        ((w, h) or None, next index)."""
        arg, i2 = self._take_arg(i, None)
        if isinstance(arg, Pair):
            return (arg.x, arg.y), i2
        if isinstance(arg, int) and not isinstance(arg, bool):
            return (arg, -1), i2
        return None, i

    def _take_text_and_size(self, i):
        """VID-style face spec: an optional text string and an optional
        inline size (pair or width int), in either order."""
        text, i = self._take_arg(i, None, want=(str,))
        size, i = self._take_size(i)
        if text is None:
            text2, i = self._take_arg(i, None, want=(str,))
            if isinstance(text2, str):
                text = text2
        return (text if isinstance(text, str) else ""), size, i

    def _take_spacing(self, i):
        """VID-style optional spacing after across/below: a literal int
        or pair sets the gap for subsequent faces."""
        if i < len(self.block):
            v = self.block[i]
            if isinstance(v, Pair):
                self.padding = max(0, int(v.x))
                return i + 1
            if isinstance(v, int) and not isinstance(v, bool):
                self.padding = max(0, int(v))
                return i + 1
        return i

    def _apply_size(self, size):
        if size is None:
            return
        kind = self.last_kind
        if kind == "base":
            kind = "panel"
        fn = getattr(self.gui, f"{kind}_size", None)
        if fn is None:
            fn = getattr(self.gui, "widget_size", None)
        if fn is None:
            raise RebolError(f"view: size not supported for '{kind}' faces")
        fn(self.last_widget, int(size[0]), int(size[1]))

    def _bind(self, widget):
        if self.pending_name is not None:
            self.ctx.set(self.pending_name, widget)
            self.pending_name = None

    def _face(self, widget, kind):
        wid = id(widget)
        if kind in _FACE_MODULES:
            self.kind_modules[kind] = _side_module(_FACE_MODULES[kind])
        _FACE_KINDS[wid] = kind
        _FACE_WIDGETS[wid] = widget
        self.last_widget = widget
        self.last_kind = kind
        return widget

    def _kind_fn(self, kind, attr):
        fn = getattr(self.gui, f"{kind}_{attr}", None)
        if fn is None:
            raise RebolError(f"view: '{attr}' not supported for '{kind}' faces")
        return fn

    # ---------- walker ----------

    def run(self):
        self._walk(self.block)
        self._ensure_window()
        for body in self.post:
            self.ctx.eval_ref.do_block(body, self.ctx)
        return self.win

    def _walk(self, block):
        saved = self.block
        self.block = block
        try:
            i = 0
            n = len(block)
            while i < n:
                v = block[i]
                if isinstance(v, SetWord):
                    self.pending_name = v.name
                    i += 1
                    continue
                if isinstance(v, Block):
                    raise RebolError("view: unexpected block; blocks must "
                                     "follow a widget or on-* word")
                if isinstance(v, (Pair, int)) and not isinstance(v, bool):
                    # VID-style stray size after a face or its options
                    if self.last_widget is None:
                        raise RebolError(f"view: unexpected value {v!r}")
                    size = (v.x, v.y) if isinstance(v, Pair) else (v, -1)
                    self._apply_size(size)
                    i += 1
                    continue
                if not isinstance(v, Word):
                    raise RebolError(f"view: unexpected value {v!r}")
                i = self._handle(v, i)
        finally:
            self.block = saved

    def _handle(self, word, i):
        name = word.name
        n = len(self.block)
        gui = self.gui

        if name == "window":
            title, i = self._take_arg(i + 1, "Rebol View", want=(str,))
            size, i = self._take_arg(i, None, want=(Pair,))
            if isinstance(size, Pair):
                w, h = size.x, size.y
            else:
                w, i = self._take_arg(i, 640, want=(int,))
                h, i = self._take_arg(i, 480, want=(int,))
            self._ensure_window(str(title), w, h)
            self._bind(self.win)
            return i

        if name == "panel":
            self._ensure_window()
            body, j = self._take_arg(i + 1, None, want=(Block,))
            in_split_top = (bool(self._splitter_stack)
                            and self.parent is self._splitter_stack[-1][0])
            pnl = gui.panel(self.parent)
            sizer = gui.layout_vertical(pnl)
            gui.layout_set_top(pnl, sizer)
            self._bind(pnl)
            self._face(pnl, "panel")
            if in_split_top:
                self._splitter_stack[-1][1].append(pnl)
            if isinstance(body, Block):
                saved = (self.parent, self.cur)
                mark = len(self.stack)
                saved_expand = self.sub_expand
                self.sub_expand = False
                self.parent = pnl
                self.cur = sizer
                self._walk(body)
                expand = self.sub_expand
                self.sub_expand = saved_expand or expand
                self.parent, self.cur = saved
                del self.stack[mark:]
                if self.cur is not None:
                    self.gui.layout_add(self.cur, pnl, padding=5,
                                        expand=expand,
                                        proportion=1 if expand else 0)
                return j
            if self.cur is not None:
                self.gui.layout_add(self.cur, pnl, padding=5, expand=True,
                                    proportion=1)
            self.stack.append((self.parent, self.cur))
            self.parent = pnl
            self.cur = sizer
            return i + 1

        if name == "tabs":
            self._ensure_window()
            nb = gui.tabs(self._container())
            if self.cur is not None:
                self.sub_expand = True
                gui.layout_add(self.cur, nb, padding=0, expand=True,
                               proportion=1)
            self._bind(nb)
            self._face(nb, "tabs")
            return i + 1

        if name == "splitter":
            self._ensure_window()
            orient, i = self._take_arg(i + 1, "vertical", want=(str,))
            sash, i = self._take_arg(i, None, want=(int,))
            body, i = self._take_arg(i, None, want=(Block,))
            if not isinstance(body, Block):
                raise RebolError("view: splitter expects an orientation and "
                                 "a block containing two panels")
            sp = gui.splitter(self.parent, str(orient))
            if self.cur is not None:
                self.sub_expand = True
                gui.layout_add(self.cur, sp, padding=0, expand=True,
                               proportion=1)
            self._bind(sp)
            self._face(sp, "splitter")
            self._splitter_stack.append((sp, []))
            saved = (self.parent, self.cur)
            mark = len(self.stack)
            self.parent = sp
            self.cur = None
            try:
                self._walk(body)
            finally:
                self.parent, self.cur = saved
                del self.stack[mark:]
                _sp, kids = self._splitter_stack.pop()
            if len(kids) != 2:
                raise RebolError("view: splitter body must contain exactly "
                                 "two panels")
            pos = sash if isinstance(sash, int) and not isinstance(sash, bool) \
                else 200
            if str(orient).startswith("v"):
                gui.splitter_split_vertical(sp, kids[0], kids[1], pos)
            else:
                gui.splitter_split_horizontal(sp, kids[0], kids[1], pos)
            return i

        if name == "editor":
            self._ensure_window()
            arg, i = self._take_arg(i + 1, "")
            default = arg if isinstance(arg, str) else ""
            lang, i = self._take_arg(i, "text", want=(str,))
            w = gui.editor(self._container(), default, "qbasic", str(lang),
                           "Consolas", 12)
            self._add(w, expand=True)
            self._face(w, "editor")
            return i

        if name == "min-size":
            self._ensure_window()
            arg, i = self._take_arg(i + 1)
            if isinstance(arg, Pair):
                gui.window_min_size(self.win, arg.x, arg.y)
            elif isinstance(arg, int) and not isinstance(arg, bool):
                h, i = self._take_arg(i, None, want=(int,))
                if not isinstance(h, int) or isinstance(h, bool):
                    raise RebolError("view: min-size expects a pair like "
                                     "950x600 or two integers")
                gui.window_min_size(self.win, arg, h)
            else:
                raise RebolError("view: min-size expects a pair like 950x600")
            return i

        if name == "center":
            self._ensure_window()
            gui.window_center(self.win)
            return i + 1

        if name == "across":
            self._ensure_window()
            row = gui.layout_horizontal()
            self.stack.append((self.parent, self.cur))
            gui.layout_add(self.cur, row, padding=0, expand=True, proportion=0)
            self.cur = row
            return self._take_spacing(i + 1)

        if name in ("below", "return"):
            if self.stack:
                self.parent, self.cur = self.stack.pop()
            else:
                self._ensure_window()
                self.cur = self.top
            return self._take_spacing(i + 1)

        if name in ("text", "label", "lab", "txt"):
            arg, size, i = self._take_text_and_size(i + 1)
            w = gui.label(self._container(), str(arg))
            self._add(w)
            self._face(w, "label")
            self._apply_size(size)
            return i

        if name in ("field", "fld", "entry"):
            arg, size, i = self._take_text_and_size(i + 1)
            w = gui.entry(self._container(), "", arg)
            self._add(w, expand=True, proportion=0)
            self._face(w, "entry")
            self._apply_size(size)
            return i

        if name in ("area", "textarea"):
            arg, size, i = self._take_text_and_size(i + 1)
            w = gui.textarea(self._container(), "", arg)
            self._add(w, expand=True)
            self._face(w, "textarea")
            self._apply_size(size)
            return i

        if name in ("table", "listview"):
            cols, i = self._take_arg(i + 1, None, want=(Block,))
            columns = [str(c) for c in cols] if isinstance(cols, Block) else []
            w = gui.table(self._container(), columns)
            self._add(w, expand=True)
            self._face(w, "table")
            size, i = self._take_size(i)
            self._apply_size(size)
            return i

        if name == "text-list":
            w = gui.table(self._container(), ["Items"])
            self._add(w, expand=True)
            self._face(w, "table")
            size, i = self._take_size(i + 1)
            self._apply_size(size)
            return i

        if name in ("button", "btn"):
            label, i = self._take_arg(i + 1, "OK")
            action, i = self._take_arg(i, None)
            cb = None
            if isinstance(action, Block):
                body, ctx = action, self.ctx
                cb = lambda *_a, _b=body, _c=ctx: _c.eval_ref.do_block(_b, _c)
            w = gui.button(self._container(), str(label), cb)
            self._add(w)
            self._face(w, "button")
            size, i = self._take_size(i)
            self._apply_size(size)
            return i

        if name == "check":
            label, i = self._take_arg(i + 1, "")
            state, i = self._take_arg(i, False)
            w = gui.checkbox(self._container(), str(label), truthy(state))
            self._add(w)
            self._face(w, "checkbox")
            size, i = self._take_size(i)
            self._apply_size(size)
            return i

        if name == "radio":
            label, i = self._take_arg(i + 1, "")
            w = gui.radio(self._container(), "radio-group", str(label), label)
            self._add(w)
            self._face(w, "radio")
            size, i = self._take_size(i)
            self._apply_size(size)
            return i

        if name in ("drop", "drop-down", "dropdown", "drop-list"):
            w = gui.dropdown(self._container(), "", [])
            self._add(w)
            self._face(w, "dropdown")
            size, i = self._take_size(i + 1)
            self._apply_size(size)
            return i

        if name == "slider":
            lo, i = self._take_arg(i + 1, 0)
            hi, i = self._take_arg(i, 100)
            w = gui.slider(self._container(), "", int(lo), int(hi))
            self._add(w, expand=True, proportion=0)
            self._face(w, "slider")
            size, i = self._take_size(i)
            self._apply_size(size)
            return i

        if name == "progress":
            val, i = self._take_arg(i + 1, 0)
            w = gui.progress(self._container(), int(val))
            self._add(w)
            self._face(w, "progress")
            size, i = self._take_size(i)
            self._apply_size(size)
            return i

        if name in ("base", "box"):
            self._ensure_window()
            w = gui.panel(self._container())
            self._add(w)
            self._face(w, "base")
            size, i = self._take_size(i + 1)
            self._apply_size(size)
            return i

        if name == "image":
            self._ensure_window()
            arg, size, i = self._take_text_and_size(i + 1)
            w = gui.image(self._container(), arg)
            self._add(w, expand=True, proportion=0)
            self._face(w, "image")
            self._apply_size(size)
            return i

        if name == "title":
            arg, i = self._take_arg(i + 1, "", want=(str,))
            if self.win is not None:
                gui.window_title(self.win, str(arg))
            else:
                self.pending_title = str(arg)
            return i

        if name == "space":
            arg, i = self._take_arg(i + 1)
            if isinstance(arg, Pair):
                self.padding = max(0, int(arg.x))
            elif isinstance(arg, int) and not isinstance(arg, bool):
                self.padding = max(0, int(arg))
            else:
                raise RebolError("view: space expects an integer or a pair")
            return i

        if name == "pad":
            arg, i = self._take_arg(i + 1)
            if isinstance(arg, Pair):
                self.next_pad = max(0, int(arg.x))
            elif isinstance(arg, int) and not isinstance(arg, bool):
                self.next_pad = max(0, int(arg))
            else:
                raise RebolError("view: pad expects an integer or a pair")
            return i

        if name == "size":
            self._require_widget(name)
            arg, i = self._take_arg(i + 1)
            if isinstance(arg, Pair):
                self._kind_fn(self.last_kind, "size")(self.last_widget, arg.x, arg.y)
            elif isinstance(arg, int) and not isinstance(arg, bool):
                h, i = self._take_arg(i, None, want=(int,))
                if not isinstance(h, int) or isinstance(h, bool):
                    raise RebolError("view: size expects a pair like 200x30 "
                                     "or two integers")
                self._kind_fn(self.last_kind, "size")(self.last_widget, arg, h)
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
            arg, i = self._take_arg(i + 1)
            kind = self.last_kind
            if kind == "table":
                if not isinstance(arg, Block):
                    raise RebolError("view: data expects a block")
                # VID-style flat data (text-list data ["a" "b"]) is
                # wrapped into single-cell rows
                rows = [list(r) if isinstance(r, (Block, list, tuple)) else [r]
                        for r in arg]
                self.gui.table_rows(self.last_widget, rows)
            elif kind == "datagrid":
                if not isinstance(arg, Block):
                    raise RebolError("view: data expects a block")
                mod = self.kind_modules["datagrid"]
                for r, row in enumerate(arg):
                    cells = row if isinstance(row, Block) else [row]
                    for c, val in enumerate(cells):
                        mod.set_cell(self.last_widget, r, c, val)
            elif kind in ("entry", "textarea"):
                self._kind_fn(kind, "set")(self.last_widget, arg)
            elif kind == "checkbox":
                self._kind_fn("checkbox", "set")(self.last_widget,
                                                  truthy(arg))
            elif kind in ("label", "button", "radio"):
                self._kind_fn(kind, "text")(self.last_widget, str(arg))
            elif kind in ("slider", "progress"):
                self._kind_fn(kind, "set")(self.last_widget, int(arg))
            elif kind == "dropdown" and isinstance(arg, Block):
                self._kind_fn(kind, "items")(self.last_widget,
                                             [str(x) for x in arg])
            elif kind == "dropdown":
                self._kind_fn(kind, "set")(self.last_widget, str(arg))
            elif kind == "image":
                self._kind_fn("image", "data")(self.last_widget, str(arg))
            else:
                raise RebolError(
                    f"view: data not supported for '{kind}' faces")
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
            cb = lambda *_a, _b=body, _c=ctx: _c.eval_ref.do_block(_b, _c)
            kind = self.last_kind
            mapping = {
                "action": ("on_click", ("button", "checkbox", "label", "radio")),
                "click": ("on_click", ("button", "checkbox", "label", "radio",
                                       "image")),
                "change": ("on_change", ("entry", "textarea", "slider",
                                         "richtext", "datagrid", "tabs",
                                         "editor")),
                "cursor": ("on_cursor", ("editor",)),
                "select": ("on_select", ("dropdown", "datagrid", "table")),
                "double-click": ("on_double_click", ("table",)),
                "dclick": ("on_double_click", ("table",)),
                "activate": ("on_double_click", ("table",)),
                "enter": ("on_enter", ("entry",)),
            }
            if event not in mapping:
                raise RebolError(f"view: unknown event '{name}'")
            attr, kinds = mapping[event]
            if kind not in kinds:
                raise RebolError(f"view: {name} not supported for '{kind}' faces")
            mod = self.kind_modules.get(kind, gui)
            fn_name = f"{kind}_{attr}"
            if mod is not gui:
                fn_name = {"datagrid": {"change": "on_cell_change",
                                        "select": "on_cell_select"},
                           }.get(kind, {}).get(event, fn_name)
            getattr(mod, fn_name)(self.last_widget, cb)
            return i

        if name in ("richtext", "rich-text"):
            mod = _side_module("richtext")
            arg, i = self._take_arg(i + 1, "")
            default = arg if isinstance(arg, str) else ""
            w = mod.richtext(self._container(), "", default)
            self._add(w, expand=True)
            self._face(w, "richtext")
            return i

        if name in ("sheet", "datagrid", "grid"):
            mod = _side_module("sheets")
            size, i = self._take_arg(i + 1, None, want=(Pair,))
            rows, cols = (size.x, size.y) if isinstance(size, Pair) else (10, 5)
            w = mod.datagrid(self._container(), rows, cols)
            self._add(w, expand=True)
            self._face(w, "datagrid")
            return i

        if name == "menu":
            self._ensure_window()
            title, i = self._take_arg(i + 1, "", want=(str,))
            body, i = self._take_arg(i, None, want=(Block,))
            if not isinstance(body, Block):
                raise RebolError("view: menu expects a title string and a "
                                 "block of items")
            if self.menubar is None:
                self.menubar = gui.menubar(self.win)
            mnu = gui.menubar_add(self.menubar, str(title))
            self._bind(mnu)
            if mnu is not None:
                self._walk_menu(mnu, body)
            return i

        if name == "statusbar":
            self._ensure_window()
            fields, i = self._take_arg(i + 1, 1, want=(int,))
            sb = gui.statusbar(self.win, int(fields))
            self._bind(sb)
            return i

        if name == "quit":
            gui.quit()
            return i + 1

        if name in REBOL_COLORS:
            self._require_widget(name)
            hexs = REBOL_COLORS[name]
            if self.last_kind in ("panel", "base"):
                self._kind_fn("panel", "bgcolor")(self.last_widget, hexs)
            else:
                self._kind_fn(self.last_kind, "fgcolor")(self.last_widget,
                                                          hexs)
            return i + 1

        if name == "bold":
            self._require_widget(name)
            if self.last_kind == "label":
                gui.label_bold(self.last_widget, True)
            return i + 1

        if name in ("at", "origin"):
            raise RebolError(
                f"view: '{name}' absolute positioning is not supported; "
                "use the across/below layout")

        raise RebolError(f"view: unknown word '{name}'")

    def _walk_menu(self, mnu, body):
        i = 0
        n = len(body)
        pending = None
        while i < n:
            v = body[i]
            if isinstance(v, SetWord):
                pending = v.name
                i += 1
                continue
            if not isinstance(v, Word):
                raise RebolError(f"view: unexpected menu item {v!r}")
            name = v.name
            if name == "separator":
                self.gui.menu_add_separator(mnu)
                i += 1
            elif name in ("item", "menu-item"):
                label, i = self._take_from(body, i + 1, "", want=(str,))
                action, i = self._take_from(body, i, None, want=(Block,))
                cb = None
                if isinstance(action, Block):
                    b, c = action, self.ctx
                    cb = lambda *_a, _b=b, _c=c: _c.eval_ref.do_block(_b, _c)
                res = self.gui.menu_add(mnu, str(label), cb)
                if pending is not None:
                    self.ctx.set(pending, res)
                    pending = None
            elif name == "submenu":
                title, i = self._take_from(body, i + 1, "", want=(str,))
                sub_body, i = self._take_from(body, i, None, want=(Block,))
                if not isinstance(sub_body, Block):
                    raise RebolError("view: submenu expects a title and a "
                                     "block of items")
                sub = self.gui.menu_add_submenu(mnu, str(title))
                if pending is not None:
                    self.ctx.set(pending, sub)
                    pending = None
                if sub is not None:
                    self._walk_menu(sub, sub_body)
            else:
                raise RebolError(f"view: unknown menu word '{name}' "
                                 "(use item, separator, submenu)")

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
