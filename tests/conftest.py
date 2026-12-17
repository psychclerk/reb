"""Shared test fixtures: a headless fake pylua_gui module."""
import sys
import types

import pytest

from reb import vid


class FakeGui:
    """Minimal stand-in for pylua_gui, recording calls headlessly."""

    def __init__(self):
        self.calls = []
        self.widgets = []
        self.callbacks = {}
        self.entry_values = {}
        self.selected_row = -1
        self.menu_callbacks = {}
        self.close_callbacks = {}
        self.closed = set()
        self.status_texts = []
        self.messages = []
        self.confirmed = True
        self.editor_values = {}
        self.open_path_answer = ""
        self.yesno_answer = "no"
        self.tabs_index = 0

    def _rec(self, name, *args):
        self.calls.append((name,) + tuple(args))
        widget = {"kind": name, "args": args[1:]}
        self.widgets.append(widget)
        return widget

    def window(self, title="PyLua GUI", width=800, height=600):
        return self._rec("window", "ROOT", title, width, height)

    def layout_vertical(self, parent=None):
        return {"kind": "vbox", "parent": parent}

    def layout_horizontal(self, parent=None):
        return {"kind": "hbox"}

    def layout_set_top(self, parent, sizer):
        self.calls.append(("layout_set_top", parent, sizer))

    def layout_add(self, sizer, widget, padding=5, expand=True, proportion=0):
        self.calls.append(("layout_add", sizer, widget, padding, expand, proportion))

    def label(self, parent, text):
        return self._rec("label", parent, text)

    def entry(self, parent, name="", default_val=""):
        widget = self._rec("entry", parent, name, default_val)
        self.entry_values[id(widget)] = str(default_val)
        return widget

    def entry_get(self, ent):
        return self.entry_values.get(id(ent), "")

    def entry_set(self, ent, val):
        self.entry_values[id(ent)] = str(val)
        self.calls.append(("entry_set", ent, val))

    def textarea(self, parent, name="", default_val=""):
        return self._rec("textarea", parent, name, default_val)

    def progress(self, parent, val=0):
        return self._rec("progress", parent, val)

    def slider(self, parent, name="", lo=0, hi=100):
        return self._rec("slider", parent, lo, hi)

    def radio(self, parent, group="", text="", value=None):
        return self._rec("radio", parent, text)

    def button(self, parent, text, callback=None):
        widget = self._rec("button", parent, text)
        if callback is not None:
            self.callbacks[id(widget)] = callback
        return widget

    def checkbox(self, parent, text, default_val=False):
        return self._rec("checkbox", parent, text, default_val)

    def radio(self, parent, group, text, value):
        return self._rec("radio", parent, group, text, value)

    def dropdown(self, parent, name="", items=None):
        return self._rec("dropdown", parent, name, items)

    def slider(self, parent, name="", min_val=0, max_val=100, default_val=None):
        return self._rec("slider", parent, name, min_val, max_val)

    def progress(self, parent, value=0, max_val=100):
        return self._rec("progress", parent, value, max_val)

    def panel(self, parent):
        return self._rec("panel", parent)

    def table(self, parent, columns=None):
        return self._rec("table", parent, columns)

    # ---- menus / statusbar / window lifecycle ----

    def menubar(self, owner):
        return self._rec("menubar", owner)

    def menubar_add(self, mb, title):
        return self._rec("menubar_add", mb, title)

    def menu_add(self, mnu, text, callback=None):
        item = self._rec("menu_add", mnu, text)
        if callback is not None:
            self.menu_callbacks[(id(mnu), str(text))] = callback
        return item

    def menu_add_separator(self, mnu):
        return self._rec("menu_add_separator", mnu)

    def menu_add_submenu(self, mnu, title):
        return self._rec("menu_add_submenu", mnu, title)

    def statusbar(self, win, num_fields=1):
        return self._rec("statusbar", win, num_fields)

    def statusbar_set_text(self, sb, text, idx=0):
        self.calls.append(("statusbar_set_text", sb, text, idx))
        self.status_texts.append(str(text))

    def window_get_size(self, win):
        # matches the 1280x820 main window declared in the VID view
        return (1280, 820)

    def window_center(self, win):
        self.calls.append(("window_center", win))

    def window_show(self, win):
        self.calls.append(("window_show", win))

    def window_close(self, win):
        self.closed.add(id(win))
        self.calls.append(("window_close", win))

    def window_is_open(self, win):
        return win is not None and id(win) not in self.closed

    def window_on_close(self, win, callback):
        self.close_callbacks[id(win)] = callback
        self.calls.append(("window_on_close", win))

    def window_on_resize(self, win, callback):
        self.callbacks[("window_resize", id(win))] = callback
        self.calls.append(("window_on_resize", win))

    def message(self, title="Message", text=""):
        self.messages.append((str(title), str(text)))

    def confirm(self, title="Confirm", text=""):
        self.messages.append((str(title), str(text)))
        return self.confirmed

    def table_rows(self, tbl, rows):
        widget = self._rec("table_rows", tbl, rows)
        widget["rows"] = rows

    def table_columns(self, tbl, columns):
        self._rec("table_columns", tbl, columns)

    def table_selected(self, tbl):
        return self.selected_row

    # ---- IDE-style widget families: tabs, splitter, editor, bindings ----

    def tabs(self, parent):
        return self._rec("tabs", parent)

    def tabs_add(self, nb, title):
        return self._rec("tabs_add", nb, title)

    def tabs_select(self, nb, idx):
        self.calls.append(("tabs_select", nb, idx))

    def tabs_set_title(self, nb, idx, title):
        self.calls.append(("tabs_set_title", nb, idx, title))

    def tabs_remove(self, nb, idx):
        self.calls.append(("tabs_remove", nb, idx))

    def tabs_on_change(self, nb, callback):
        self.calls.append(("tabs_on_change", nb))
        if callback is not None:
            self.callbacks[("tabs", id(nb))] = callback

    def tabs_selected(self, nb):
        return self.tabs_index

    def splitter_split_horizontal(self, sp, top, bottom, sash=200):
        self.calls.append(("splitter_split_horizontal", sp, top, bottom, sash))

    def splitter(self, parent, orientation="horizontal"):
        return self._rec("splitter", parent, orientation)

    def splitter_min_size(self, sp, size):
        self.calls.append(("splitter_min_size", sp, size))

    def splitter_position(self, sp, pos):
        self.calls.append(("splitter_position", sp, pos))

    def splitter_split_vertical(self, sp, left, right, sash=200):
        self.calls.append(("splitter_split_vertical", sp, left, right, sash))

    def editor(self, parent, text="", theme="light", language="pylua",
               face="Courier New", size=12):
        widget = self._rec("editor", parent, text, theme, language, face, size)
        self.editor_values[id(widget)] = str(text)
        return widget

    def editor_get_text(self, e):
        return self.editor_values.get(id(e), "")

    def editor_set_text(self, e, text):
        self.editor_values[id(e)] = str(text)
        self.calls.append(("editor_set_text", e, str(text)))

    def editor_get_cursor(self, e):
        return "1:1"

    def editor_set_theme(self, e, theme):
        self.calls.append(("editor_set_theme", e, theme))

    def editor_set_readonly(self, e, flag=True):
        self.calls.append(("editor_set_readonly", e, flag))

    def editor_set_modified(self, e, flag=False):
        self.calls.append(("editor_set_modified", e, flag))

    def editor_find(self, e, needle):
        self.calls.append(("editor_find", e, needle))

    def editor_goto_line(self, e, line):
        self.calls.append(("editor_goto_line", e, line))

    def editor_on_change(self, e, callback):
        self.calls.append(("editor_on_change", e))
        if callback is not None:
            self.callbacks[("editor_on_change", id(e))] = callback

    def editor_on_cursor(self, e, callback):
        self.calls.append(("editor_on_cursor", e))
        if callback is not None:
            self.callbacks[("editor_on_cursor", id(e))] = callback

    def editor_fold_all(self, e):
        self.calls.append(("editor_fold_all", e))

    def editor_unfold_all(self, e):
        self.calls.append(("editor_unfold_all", e))

    def button_size(self, btn, w, h):
        self.calls.append(("button_size", btn, w, h))

    def image(self, parent, filepath=""):
        return self._rec("image", parent, filepath)

    def image_load(self, img, filepath):
        self.calls.append(("image_load", img, filepath))

    def image_size(self, img, w, h):
        self.calls.append(("image_size", img, w, h))

    def table_on_double_click(self, tbl, callback):
        self.calls.append(("table_on_double_click", tbl))
        if callback is not None:
            self.callbacks[("table_dclick", id(tbl))] = callback

    def table_on_select(self, tbl, callback):
        self.calls.append(("table_on_select", tbl))
        if callback is not None:
            self.callbacks[("table_select", id(tbl))] = callback

    def entry_on_change(self, ent, callback):
        self.calls.append(("entry_on_change", ent))
        if callback is not None:
            self.callbacks[("entry_on_change", id(ent))] = callback

    def info(self, title, text=""):
        self.messages.append((str(title), str(text)))

    def warning(self, title, text=""):
        self.messages.append((str(title), str(text)))

    def error(self, title, text=""):
        self.messages.append((str(title), str(text)))

    def editor_replace_all(self, e, needle, repl):
        text = self.editor_values.get(id(e), "")
        n = text.count(str(needle))
        if n:
            self.editor_values[id(e)] = text.replace(str(needle), str(repl))
        self.calls.append(("editor_replace_all", e, needle, repl, n))
        return n

    def bind(self, win, event_type, shortcut, callback):
        self.calls.append(("bind", win, event_type, shortcut))
        if callback is not None:
            self.callbacks[("bind", str(shortcut))] = callback

    def openfile(self, title="Open", filter_str=""):
        return self.open_path_answer

    def savefile(self, title="Save", filter_str=""):
        return ""

    def ask_yesno(self, title="Question", text=""):
        self.messages.append((str(title), str(text)))
        return self.yesno_answer

    def quit(self):
        self.calls.append(("quit",))

    def mainloop(self):
        self.calls.append(("mainloop",))

    def __getattr__(self, name):
        if name.startswith(("label_", "entry_", "textarea_", "button_",
                            "checkbox_", "radio_", "dropdown_", "slider_",
                            "progress_", "panel_", "window_", "table_",
                            "menu", "statusbar", "toolbar")):
            def attr_fn(*args):
                self.calls.append((name,) + tuple(args))
                return None
            return attr_fn
        raise AttributeError(name)


@pytest.fixture()
def fake_gui(monkeypatch):
    gui = FakeGui()

    class FakeModule(types.ModuleType):
        def __getattr__(self, name):
            if not name.startswith("_"):
                return getattr(gui, name)
            raise AttributeError(name)

        def __dir__(self):
            return list(super().__dir__()) + [
                n for n in dir(gui) if not n.startswith("_")]

    module = FakeModule("pylua_gui")
    monkeypatch.setitem(sys.modules, "pylua_gui", module)
    monkeypatch.setattr(vid, "_GUI", module)
    yield gui
    monkeypatch.setattr(vid, "_GUI", None)


class FakeRichtext:
    """Stand-in for pylua_richtext."""

    def __init__(self, calls):
        self.calls = calls
        self.texts = {}
        self.change_callbacks = {}

    def richtext(self, parent, name="", default_val=""):
        widget = {"kind": "richtext", "args": (parent, default_val)}
        self.calls.append(("richtext", parent, default_val))
        self.texts[id(widget)] = str(default_val)
        return widget

    def richtext_get_text(self, rt):
        return self.texts.get(id(rt), "")

    def richtext_set_text(self, rt, val):
        self.texts[id(rt)] = str(val)
        self.calls.append(("richtext_set_text", rt, val))

    def richtext_get_html(self, rt):
        return "<p>" + self.richtext_get_text(rt) + "</p>"

    def richtext_set_html(self, rt, val):
        self.calls.append(("richtext_set_html", rt, val))

    def richtext_get_rtf(self, rt):
        return "{rtf " + self.richtext_get_text(rt) + "}"

    def richtext_set_rtf(self, rt, val):
        self.calls.append(("richtext_set_rtf", rt, val))

    def richtext_on_change(self, rt, callback):
        self.change_callbacks[id(rt)] = callback
        self.calls.append(("richtext_on_change", rt))

    def richtext_bold(self, rt):
        self.calls.append(("richtext_bold", rt))


class FakeSheets:
    """Stand-in for pylua_sheets."""

    def __init__(self, calls):
        self.calls = calls
        self.cells = {}
        self.counts = {}

    def datagrid(self, parent, rows=10, cols=5, name=""):
        widget = {"kind": "datagrid", "args": (rows, cols)}
        self.calls.append(("datagrid", rows, cols))
        self.counts[id(widget)] = [rows, cols]
        return widget

    def set_cell(self, grid, row, col, value):
        self.cells[(id(grid), row, col)] = value
        self.calls.append(("set_cell", row, col, value))

    def get_cell(self, grid, row, col):
        return self.cells.get((id(grid), row, col))

    def get_row_count(self, grid):
        return self.counts[id(grid)][0]

    def get_col_count(self, grid):
        return self.counts[id(grid)][1]

    def set_row_count(self, grid, count):
        self.counts[id(grid)][0] = int(count)
        self.calls.append(("set_row_count", count))

    def set_col_count(self, grid, count):
        self.counts[id(grid)][1] = int(count)
        self.calls.append(("set_col_count", count))

    def set_col_labels(self, grid, labels):
        self.calls.append(("set_col_labels", [str(x) for x in labels]))

    def get_selection(self, grid):
        return (0, 0)

    def on_cell_change(self, grid, callback):
        self.calls.append(("on_cell_change", grid))

    def on_cell_select(self, grid, callback):
        self.calls.append(("on_cell_select", grid))


class FakeIdeHelper:
    """Stand-in for pylua_idehelper."""

    def __init__(self, calls):
        self.calls = calls

    def attach(self, editor, auto_trigger=True):
        self.calls.append(("attach", editor, auto_trigger))

    def detach(self, editor):
        self.calls.append(("detach", editor))

    def complete(self, editor):
        self.calls.append(("complete", editor))


@pytest.fixture()
def side_modules(fake_gui, monkeypatch):
    """Inject fake pylua_richtext / pylua_sheets / pylua_idehelper modules."""
    import sys
    calls = fake_gui.calls
    rt, sheets, ide = FakeRichtext(calls), FakeSheets(calls), FakeIdeHelper(calls)
    fake_gui.richtext = rt
    fake_gui.sheets = sheets
    monkeypatch.setitem(sys.modules, "pylua_richtext", rt)
    monkeypatch.setitem(sys.modules, "pylua_sheets", sheets)
    monkeypatch.setitem(sys.modules, "pylua_idehelper", ide)
    vid._SIDE_MODULES.clear()
    yield fake_gui
    vid._SIDE_MODULES.clear()
