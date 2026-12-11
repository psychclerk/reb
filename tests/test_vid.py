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


def test_face_path_get_and_set(fake_gui):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "Paths"
    name: field "hello"
    out: text ""
    do [
        out/text: rejoin ["got: " (name/text)]
        name/text: "changed"
    ]
]
""")
    names = [c[0] for c in fake_gui.calls]
    assert "entry_set" in names and "label_text" in names
    # `name/text` read the constructor default "hello"
    label_calls = [c for c in fake_gui.calls if c[0] == "label_text"]
    assert any("got: hello" in str(c[2]) for c in label_calls)
    # `name/text: "changed"` wrote through entry_set
    sets = [c for c in fake_gui.calls if c[0] == "entry_set"]
    assert sets[-1][2] == "changed"


def test_table_data_set_path(fake_gui):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "Table"
    t: table columns ["A" "B"]
    do [ t/data: [["1" "x"] ["2" "y"]] ]
]
""")
    rows_calls = [c for c in fake_gui.calls if c[0] == "table_rows"]
    assert rows_calls[-1][2] == [["1", "x"], ["2", "y"]]


def test_face_path_selected_read(fake_gui):
    ctx = make_global_context()
    fake_gui.selected_row = 2
    run_ctx(ctx, """
view [
    window "Sel"
    t: table
    result: text ""
    do [ result/text: form t/selected ]
]
""")
    label_calls = [c for c in fake_gui.calls if c[0] == "label_text"]
    assert any("2" in str(c[2]) for c in label_calls)


def test_set_path_on_non_face_value_is_error(fake_gui):
    ctx = make_global_context()
    with pytest.raises(RebolError):
        run_ctx(ctx, """
view [
    window "Bad"
    name: field ""
    do [ x: 5  x/text: "red" ]
]
""")


def test_view_menu_and_statusbar(fake_gui, capsys):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "Menus"
    file-menu: menu "File" [
        item "New" [ print "new" ]
        separator
        submenu "Recent" [ item "a.reb" [ print "a" ] ]
        item "Exit" [ quit ]
    ]
    sb: statusbar 2
]
""")
    names = [c[0] for c in fake_gui.calls]
    assert "menubar" in names and "menubar_add" in names
    assert names.count("menu_add") == 3  # New, a.reb (submenu), Exit
    assert "menu_add_separator" in names and "menu_add_submenu" in names
    assert "statusbar" in names
    # set-word binds the menu and the statusbar
    menus = [w for w in fake_gui.widgets if w["kind"] == "menubar_add"]
    assert ctx.get("file-menu") is menus[0]
    # item callback runs through the evaluator in the script context
    fake_gui.menu_callbacks[(id(menus[0]), "New")]()
    assert "new" in capsys.readouterr().out
    exit_cb = fake_gui.menu_callbacks[(id(menus[0]), "Exit")]
    exit_cb()
    assert ("quit",) in fake_gui.calls


def test_view_menu_requires_items_block(fake_gui):
    ctx = make_global_context()
    with pytest.raises(RebolError):
        run_ctx(ctx, 'view [ window "M" menu "File" ]')


def _adds(fake_gui):
    return [c for c in fake_gui.calls if c[0] == "layout_add"]


def test_view_panel_container_and_below_returns_to_window(fake_gui):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "P" 400x300
    panel
    text "inside"
    below
    text "after"
]
""")
    win = fake_gui.widgets[0]
    pnl = next(w for w in fake_gui.widgets if w["kind"] == "panel")
    win_sizer = {"kind": "vbox", "parent": win}
    panel_sizer = {"kind": "vbox", "parent": pnl}
    adds = _adds(fake_gui)
    assert ("layout_add", win_sizer, pnl, 5, True, 1) in adds
    # the label inside the panel is parented to the panel, not the frame
    assert ("label", pnl, "inside") in fake_gui.calls
    inside = [c for c in adds if c[2]["kind"] == "label"][0]
    assert inside[1] == panel_sizer
    # `below` must escape the panel back to the window sizer
    assert ("label", win, "after") in fake_gui.calls
    after = [c for c in adds if c[2]["kind"] == "label"][1]
    assert after[1] == win_sizer


def test_view_across_row_and_return_pops(fake_gui):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "R"
    across
    button "A"
    button "B"
    return
    text "under"
]
""")
    win_sizer = {"kind": "vbox", "parent": fake_gui.widgets[0]}
    row = [c for c in _adds(fake_gui) if c[2]["kind"] == "hbox"][0]
    assert row[1] == win_sizer
    btn_adds = [c for c in _adds(fake_gui) if c[2]["kind"] == "button"]
    assert len(btn_adds) == 2 and all(c[1] is row[2] for c in btn_adds)
    under = [c for c in _adds(fake_gui) if c[2]["kind"] == "label"][0]
    assert under[1] == win_sizer


def test_view_window_size_two_ints(fake_gui):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "S" 500 400
    text "hi"
]
""")
    win = fake_gui.widgets[0]
    assert win["args"] == ("S", 500, 400)


def test_view_entry_does_not_stretch_vertically(fake_gui):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "E"
    name: field "x"
]
""")
    win_sizer = {"kind": "vbox", "parent": fake_gui.widgets[0]}
    add = [c for c in _adds(fake_gui) if c[2]["kind"] == "entry"][0]
    assert add[1] == win_sizer and add[3:] == (5, True, 0)


def test_view_size_two_ints(fake_gui):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "Z"
    entry "" size 200 40
]
""")
    ent = next(w for w in fake_gui.widgets if w["kind"] == "entry")
    assert ("entry_size", ent, 200, 40) in fake_gui.calls
