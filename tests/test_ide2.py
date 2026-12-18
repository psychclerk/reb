"""Smoke tests for examples/ide2.reb (VID-declared UI) against the fake gui."""
import os

import pytest

from reb.natives import run_file


@pytest.fixture()
def ide2_ctx(fake_gui, monkeypatch):
    monkeypatch.chdir(os.path.join(os.path.dirname(__file__), "..", "examples"))
    return run_file("ide2.reb")


def test_ide2_runs_headless(ide2_ctx, fake_gui):
    kinds = [c[0] for c in fake_gui.calls]
    assert kinds[0] == "window"
    assert kinds[-1] == "mainloop"
    assert "menubar" in kinds and "menu_add_submenu" in kinds
    assert "splitter" in kinds and "splitter_split_vertical" in kinds
    assert "tabs" in kinds and kinds.count("tabs_add") >= 1
    assert "editor" in kinds
    assert "table" in kinds and "table_rows" in kinds
    assert "statusbar" in kinds
    assert any(c[0] == "bind" and c[3] == "Ctrl+S" for c in fake_gui.calls)
    assert "window_min_size" in kinds and "window_center" in kinds
    # starter tab got the demo text
    ed = next(w for w in fake_gui.widgets if w["kind"] == "editor")
    assert "demo" in fake_gui.editor_values[id(ed)]
    # explorer shows only file names now; navigator keeps 3 columns
    tables = [w for w in fake_gui.widgets if w["kind"] == "table"]
    file_tbl, nav_tbl = tables[0], tables[1]
    frows = [c[2] for c in fake_gui.calls
             if c[0] == "table_rows" and c[1] is file_tbl]
    assert frows and all(len(r) == 1 for r in frows[-1])
    nrows = [c[2] for c in fake_gui.calls
             if c[0] == "table_rows" and c[1] is nav_tbl]
    assert nrows and all(len(r) == 3 for r in nrows[-1])


def test_ide2_uses_vid_faces_not_imperative_layout(ide2_ctx, fake_gui):
    # the main window is declared in view []: VID creates the splitters
    # and tabs directly with the window as ancestor
    wins = [w for w in fake_gui.widgets if w["kind"] == "window"]
    assert len(wins) == 1
    sps = [w for w in fake_gui.widgets if w["kind"] == "splitter"]
    assert len(sps) == 2
    nbs = [w for w in fake_gui.widgets if w["kind"] == "tabs"]
    assert len(nbs) == 1


def test_ide2_navigator_detects_funcs(ide2_ctx, fake_gui):
    visible = ide2_ctx.get("nav-visible")
    entries = {e["name"]: e["kind"] for e in visible}
    assert entries.get("demo") == "func"


def test_ide2_tab_change_updates_status(ide2_ctx, fake_gui):
    nb = next(w for w in fake_gui.widgets if w["kind"] == "tabs")
    cb = fake_gui.callbacks.get(("tabs", id(nb)))
    assert cb is not None
    cb(nb, 0)
    assert any("untitled1" in t for t in fake_gui.status_texts)


def test_ide2_explorer_double_click_opens_file(ide2_ctx, fake_gui, tmp_path):
    target = tmp_path / "probe.reb"
    target.write_text("probe-fn: func [] [1]\n")
    ide2_ctx.set("explorer-paths", [])
    ide2_ctx.get("explorer-paths").append(str(target))
    fake_gui.selected_row = 0
    tbl = next(w for w in fake_gui.widgets if w["kind"] == "table")
    cb = fake_gui.callbacks.get(("table_dclick", id(tbl)))
    assert cb is not None
    cb(tbl, 0)
    titles = [c[2] for c in fake_gui.calls if c[0] == "tabs_add"]
    assert "probe.reb" in titles


def test_ide2_tab_title_survives_sync_page_change(ide2_ctx, fake_gui, monkeypatch):
    # wx fires the notebook page-changed callback synchronously inside
    # SetSelection; refresh-navigator must not leak a symbol name into
    # the tab title that new-tab sets right after tabs_select.
    orig_select = type(fake_gui).tabs_select

    def selecting(nb, idx):
        orig_select(fake_gui, nb, idx)
        cb = fake_gui.callbacks.get(("tabs", id(nb)))
        if cb is not None:
            cb(nb, idx)

    monkeypatch.setattr(fake_gui, "tabs_select", selecting)
    gui_calls = fake_gui.calls
    gui_calls.clear()
    from reb.natives import run_source
    run_source('Rebol []\nopen-path "ide2.reb"\n', ctx=ide2_ctx)
    titles = [c[3] for c in gui_calls if c[0] == "tabs_set_title"]
    assert titles and titles[-1] == "ide2.reb"


def test_ide2_open_statusbar_names_the_opened_file(ide2_ctx, fake_gui):
    # open-path's set-word and the recent-files loop words used to share
    # the global 'p'; save-recent/rebuild-recent-menu clobbered it before
    # the "Opened <name>" message read it, so the statusbar named a
    # previously-opened (or oldest-recent) file instead of the new one.
    from reb.natives import run_source
    fake_gui.calls.clear()
    run_source('Rebol []\nopen-path "todo.reb"\n', ctx=ide2_ctx)
    run_source('Rebol []\nopen-path "hello.reb"\n', ctx=ide2_ctx)
    opened = [c[2] for c in fake_gui.calls
              if c[0] == "statusbar_set_text" and c[2].startswith("Opened ")]
    assert opened[-2:] == ["Opened todo.reb", "Opened hello.reb"]


def test_ide2_explorer_select_leaves_statusbar_file_alone(ide2_ctx, fake_gui):
    # single-clicking an explorer row must not overwrite statusbar
    # field 0 (the active tab's file name)
    from reb.natives import run_source
    fake_gui.calls.clear()
    run_source('Rebol []\non-file-select file-table 0\n', ctx=ide2_ctx)
    assert not any(c[0] == "statusbar_set_text" for c in fake_gui.calls)


def test_ide2_editors_light_theme_courier(ide2_ctx, fake_gui):
    # default code-editor look: light theme, Courier New 12pt
    from reb.natives import run_source
    run_source('Rebol []\nopen-path "hello.reb"\n', ctx=ide2_ctx)
    eds = [w for w in fake_gui.widgets if w["kind"] == "editor"]
    assert eds
    # widget args: (text, theme, language, face, size)
    for w in eds:
        assert w["args"][1] == "light", w["args"]
        assert w["args"][3] == "Courier New", w["args"]
        assert w["args"][4] == 12, w["args"]


def test_rebgui_start_styling_is_version_adaptive():
    # wxPython >= 4.2 removed the style-mask parameter from
    # StartStyling(); a direct two-arg call raised
    # TypeError on every SCN_STYLENEEDED event in the field.
    # Styling must go through _editor_start_styling.
    import ast
    import pathlib
    path = pathlib.Path(__file__).resolve().parents[1] / "reb_gui.py"
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    segs = {fn.name: ast.get_source_segment(src, fn)
            for fn in tree.body
            if isinstance(fn, ast.FunctionDef)
            and fn.name in ("_editor_reb_style", "_editor_start_styling")}
    assert set(segs) == {"_editor_reb_style", "_editor_start_styling"}
    # the style handler itself must not call StartStyling directly
    assert "StartStyling" not in segs["_editor_reb_style"]
    # the helper tries the legacy two-arg form, then the modern one
    assert "StartStyling(start, 0xFF)" in segs["_editor_start_styling"]
    assert "e.StartStyling(start)" in segs["_editor_start_styling"]


def test_rebgui_binds_stc_events_via_event_binders():
    # Bind() needs the EVT_STC_* PyEventBinder; the wxEVT_STC_* name is
    # a raw event-type int on some wx builds and its Bind raised
    # AssertionError, crashing every editor creation in reb mode
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "reb_gui.py") \
        .read_text(encoding="utf-8")
    assert ".Bind(stc.wxEVT_STC_" not in src


def test_rebgui_window_event_handlers_call_skip():
    # a bound EVT_SIZE handler that never calls evt.Skip() swallows the
    # default handler, and the default handler is what re-layouts the
    # sizers/splitters: binding window/on-resize froze the whole IDE
    # layout on resize. window_on_key and bind_event already Skip();
    # these three must too.
    import ast
    import pathlib
    path = pathlib.Path(__file__).resolve().parents[1] / "reb_gui.py"
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    checked = 0
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef) and fn.name in (
                "window_on_activate", "window_on_resize", "window_on_move"):
            seg = ast.get_source_segment(src, fn)
            assert "evt.Skip()" in seg, f"{fn.name} no longer calls evt.Skip()"
            checked += 1
    assert checked == 3


def test_ide2_function_nav_pane_is_quarter_width(ide2_ctx, fake_gui):
    # window is 1280 wide, the file nav takes 240, so the function
    # nav sash must sit at 1280 - 240 - 1280/4 = 720
    inner = [w for w in fake_gui.widgets if w["kind"] == "splitter"][1]
    pos = [c for c in fake_gui.calls
           if c[0] == "splitter_position" and c[1] is inner]
    assert pos and pos[-1][2] == 720, pos
    # the pane tracks resizes: at 1600 wide the sash is
    # 1600 - 240 - 1600/4 = 960
    win = next(w for w in fake_gui.widgets if w["kind"] == "window")
    cb = fake_gui.callbacks.get(("window_resize", id(win)))
    assert cb is not None
    cb(win, 1600, 900)
    pos = [c for c in fake_gui.calls
           if c[0] == "splitter_position" and c[1] is inner]
    assert pos[-1][2] == 960, pos


def test_ide2_find_dialog_autofits(ide2_ctx, fake_gui):
    # the fixed-size find/replace dialog clipped its last button; the
    # dialog must fit its content before being shown
    from reb.natives import run_source
    fake_gui.calls.clear()
    run_source('Rebol []\nensure-find-dialog\n', ctx=ide2_ctx)
    assert any(c[0] == "window_fit" for c in fake_gui.calls)
    # fit must come before the show call
    kinds = [c[0] for c in fake_gui.calls]
    assert kinds.index("window_fit") < kinds.index("window_show")


def test_ide2_menu_labels_carets_parsed(fake_gui, ide2_ctx):
    tabs = [c[2] for c in fake_gui.calls if c[0] == "menu_add"]
    assert any("\t" in t for t in tabs)
    assert not any("^t" in t for t in tabs)


def test_gui_family_path_verbs(fake_gui, monkeypatch):
    # reb exposes gui families as path objects:
    # statusbar/set-text sb "x" 0  instead of  statusbar_set_text sb "x" 0
    from reb.natives import run_source
    ctx = run_source("""
Rebol []
win: window "t" 300x200
sb: statusbar win 2
statusbar/settext sb "run-together" 0
statusbar/set-text sb "hyphen" 1
ed: editor win "abc" "qbasic" "reb" "Consolas" 12
editor/settheme ed "dark"
nb: tabs win
tabs/select nb 0
tabs/set-title nb 0 "tab1"
""")
    calls = fake_gui.calls
    sts = [c for c in calls if c[0] == "statusbar_set_text"]
    assert [c[2] for c in sts] == ["run-together", "hyphen"]
    assert any(c[0] == "editor_set_theme" and c[2] == "dark" for c in calls)
    assert any(c[0] == "tabs_select" and c[2] == 0 for c in calls)
    assert any(c[0] == "tabs_set_title" and c[3] == "tab1" for c in calls)
    # the family word itself still calls the base function
    run_source('Rebol []\neditor win "" "qbasic" "reb" "Consolas" 12\n', ctx=ctx)
    assert sum(1 for c in calls if c[0] == "editor") == 2
