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
