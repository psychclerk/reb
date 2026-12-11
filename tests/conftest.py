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

    module = FakeModule("pylua_gui")
    monkeypatch.setitem(sys.modules, "pylua_gui", module)
    monkeypatch.setattr(vid, "_GUI", module)
    yield gui
    monkeypatch.setattr(vid, "_GUI", None)
