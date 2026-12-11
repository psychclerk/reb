import sys
import types

import pytest

from reb import Block, RebolError, lex, make_global_context
from reb.natives import run_values
from reb import vid


class FakeGui:
    """Minimal stand-in for pylua_gui, recording calls headlessly."""

    def __init__(self):
        self.calls = []
        self.widgets = []
        self.callbacks = {}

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
        return self._rec("entry", parent, name, default_val)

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

    def quit(self):
        self.calls.append(("quit",))

    def mainloop(self):
        self.calls.append(("mainloop",))

    def __getattr__(self, name):
        if name.startswith(("label_", "entry_", "textarea_", "button_",
                            "checkbox_", "radio_", "dropdown_", "slider_",
                            "progress_", "panel_", "window_")):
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


def run_ctx(ctx, source):
    run_values(lex(f"Rebol []\n{source}"), ctx=ctx)


def test_view_creates_window_and_widgets(fake_gui, capsys):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "Demo" 400x300
    text "Hello"
    name: field "world"
    across
    button "Greet" [ print "greeted" ]
    button "Quit" [ quit ]
]
""")
    kinds = [c[0] for c in fake_gui.calls]
    assert "window" in kinds and "label" in kinds and kinds.count("button") == 2
    # view must enter the gui event loop so the window stays open
    assert "mainloop" in kinds
    win = fake_gui.widgets[0]
    assert win["args"][0] == "Demo" and win["args"][1] == 400
    # set-word bound the field into the script context
    assert ctx.get("name") is fake_gui.widgets[2]
    # first button's action block runs through the evaluator
    fake_gui.callbacks[id(fake_gui.widgets[3])]()
    assert "greeted" in capsys.readouterr().out


def test_view_attributes_apply_to_last_widget(fake_gui):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "Attr"
    entry "" size 200x30 bg "#ff0000" tooltip "type here"
]
""")
    names = [c[0] for c in fake_gui.calls]
    assert "entry_size" in names and "entry_bgcolor" in names and "entry_tooltip" in names


def test_view_dropdown_data_and_on_select(fake_gui):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "DD"
    pick: drop data ["a" "b"] on-select [ print "picked" ]
]
""")
    names = [c[0] for c in fake_gui.calls]
    assert "dropdown_items" in names and "dropdown_on_select" in names


def test_view_unknown_word(fake_gui):
    ctx = make_global_context()
    with pytest.raises(RebolError):
        run_ctx(ctx, 'view [ window "X" blorp "hi" ]')


def test_view_requires_gui_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "pylua_gui", None)
    monkeypatch.setattr(vid, "_GUI", None)
    ctx = make_global_context()
    with pytest.raises(RebolError):
        run_ctx(ctx, 'view [ button "x" ]')
