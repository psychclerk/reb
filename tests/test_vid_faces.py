"""Tests for the extended VID faces: tabs, splitter, editor, window modifiers."""
import pytest

from reb.natives import run_source


VIEW_SRC = """
Rebol []
view [
    win: window "faces" 500x400
    min-size 300x200
    center
    menu "&File" [
        recent-menu: submenu "Recent" [
            item "(none)" []
        ]
    ]
    toolbar: panel [
        across
        button "A" [] size 60x26
    ]
    main-split: splitter "vertical" 240 [
        panel [
            across
            button "Back" []
            below
            lbl: text "hello"
            ft: table ["Name" "Type"] on-select [] on-double-click []
        ]
        panel [
            inner-split: splitter "horizontal" 300 [
                panel [
                    nb: tabs on-change []
                ]
                panel [
                    nf: field "" on-change []
                    ed: editor "" "reb"
                ]
            ]
        ]
    ]
    sbar: statusbar 3
]
"""


@pytest.fixture()
def built(fake_gui):
    ctx = run_source(VIEW_SRC)
    return ctx


def _widgets(fake_gui, kind):
    return [w for w in fake_gui.widgets if w["kind"] == kind]


def test_window_modifiers_applied(fake_gui, built):
    kinds = [c[0] for c in fake_gui.calls]
    assert "window_min_size" in kinds
    assert "window_center" in kinds


def test_splitter_takes_exactly_two_panels_with_sash(fake_gui, built):
    splits = [c for c in fake_gui.calls if c[0] == "splitter_split_vertical"]
    assert len(splits) == 1
    _, sp, left, right, sash = splits[0]
    panels = _widgets(fake_gui, "panel")
    assert left in panels and right in panels
    assert sash == 240
    hsplits = [c for c in fake_gui.calls if c[0] == "splitter_split_horizontal"]
    assert len(hsplits) == 1 and hsplits[0][4] == 300


def test_tabs_and_editor_created(fake_gui, built):
    assert len(_widgets(fake_gui, "tabs")) == 1
    eds = _widgets(fake_gui, "editor")
    assert len(eds) == 1
    # FakeGui records editor args as (text, theme, language, face, size)
    assert eds[0]["args"][2] == "reb"
    kinds = [c[0] for c in fake_gui.calls]
    assert "tabs_on_change" in kinds


def test_menu_setword_binds_submenu(fake_gui, built):
    assert built.has("recent-menu")
    assert built.get("recent-menu") is not None


def test_event_callbacks_survive_extra_args(fake_gui, built):
    nb = _widgets(fake_gui, "tabs")[0]
    cb = fake_gui.callbacks.get(("tabs", id(nb)))
    assert cb is not None
    cb(nb, 2)
    tbl = _widgets(fake_gui, "table")[0]
    scb = fake_gui.callbacks.get(("table_select", id(tbl)))
    assert scb is not None
    scb(tbl, 1)


def test_break_inside_foreach_stops_loop():
    ctx = run_source("""
Rebol []
out: copy []
foreach x [1 2 3 4 5] [
    append out x
    if x = 3 [ break ]
]
""")
    assert list(ctx.get("out")) == [1, 2, 3]


def test_vid_inline_sizes_and_aliases(fake_gui):
    run_source("""
Rebol []
view [
    win: window 400x300
    text "Hi" bold
    across
    b: btn "Go" [] 100x30
    f: fld data "x" 200
    below 2
    lst: text-list data ["a" "b"] 120x80
    d: drop-list data ["p" "q"] 100
    base 40x20 gold
    img: image 80x60
]
""")
    calls = fake_gui.calls
    kinds = [c[0] for c in calls]
    assert "label_bold" in kinds
    assert any(c[0] == "button_size" and c[2] == 100 and c[3] == 30
               for c in calls)
    assert any(c[0] == "entry_size" and c[2] == 200 for c in calls)
    rows = [c for c in calls if c[0] == "table_rows"]
    assert rows and rows[0][2] == [["a"], ["b"]]
    assert any(c[0] == "table_size" and c[2] == 120 for c in calls)
    assert any(c[0] == "dropdown_items" for c in calls)
    assert any(c[0] == "dropdown_size" and c[2] == 100 for c in calls)
    assert any(c[0] == "panel_bgcolor" and c[2] == "#ffd700" for c in calls)
    assert any(c[0] == "image_size" and c[2] == 80 for c in calls)
    ent = next(w for w in fake_gui.widgets if w["kind"] == "entry")
    assert fake_gui.entry_values[id(ent)] == "x"


def test_vid_title_word(fake_gui):
    run_source("""
Rebol []
view [
    title "My App"
    win: window 300x200
    title "Renamed"
]
""")
    win_calls = [c for c in fake_gui.calls if c[0] == "window"]
    assert win_calls[0][2] == "My App"
    assert any(c[0] == "window_title" and c[2] == "Renamed"
               for c in fake_gui.calls)


def test_vid_color_word_after_face(fake_gui):
    run_source("""
Rebol []
view [
    win: window 300x200
    t: text "Hi" red
    p: panel [] 50x50
]
""")
    assert any(c[0] == "label_fgcolor" and c[2] == "#ff0000"
               for c in fake_gui.calls)
    assert any(c[0] == "panel_size" and (c[2], c[3]) == (50, 50)
               for c in fake_gui.calls)


def test_vid_spacing_words(fake_gui):
    run_source("""
Rebol []
view [
    win: window 300x200
    space 0
    a: field 100
    across 4
    b: field 100
]
""")
    adds = [c for c in fake_gui.calls if c[0] == "layout_add"]
    # first field added with padding 0 (space 0), second with 4 (across 4)
    pads = [c[3] for c in adds if isinstance(c[2], dict)
            and c[2].get("kind") == "entry"]
    assert pads[:2] == [0, 4]


def test_vid_data_sets_face_values(fake_gui):
    run_source("""
Rebol []
view [
    win: window 300x200
    c: check "opt" data true
    s: slider 0 100 data 42
    e: field data "hello"
]
""")
    assert any(c[0] == "checkbox_set" and c[2] is True
               for c in fake_gui.calls)
    assert any(c[0] == "slider_set" and c[2] == 42 for c in fake_gui.calls)
    ent = next(w for w in fake_gui.widgets if w["kind"] == "entry")
    assert fake_gui.entry_values[id(ent)] == "hello"


def test_vid_at_and_origin_rejected(fake_gui):
    from reb.values import RebolError
    with pytest.raises(RebolError):
        run_source('view [ window "x" at 10x10 button "b" [] ]')
    with pytest.raises(RebolError):
        run_source('view [ window "x" origin 0x0 button "b" [] ]')


def test_vid_panel_expand_follows_content(fake_gui):
    run_source("""
Rebol []
view [
    win: window 400x300
    bar: panel [
        across
        button "ok" []
    ]
    body: panel [
        t: table ["A"] on-select []
    ]
]
""")
    adds = [c for c in fake_gui.calls if c[0] == "layout_add"]
    panel_adds = [c for c in adds if isinstance(c[2], dict)
                  and c[2].get("kind") == "panel"]
    assert [ (c[4], c[5]) for c in panel_adds ] == [ (False, 0), (True, 1) ]
