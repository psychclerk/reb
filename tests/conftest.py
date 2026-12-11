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
                            "progress_", "panel_", "window_", "table_")):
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
