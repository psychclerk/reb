"""VID walker tests against the shared fake gui fixture (conftest.py)."""
import sys

import pytest

from reb import RebolError, lex, make_global_context
from reb.natives import run_values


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
    from reb import vid
    monkeypatch.setitem(sys.modules, "pylua_gui", None)
    monkeypatch.setattr(vid, "_GUI", None)
    ctx = make_global_context()
    with pytest.raises(RebolError):
        run_ctx(ctx, 'view [ button "x" ]')
