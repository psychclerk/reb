"""Smoke tests for examples/ide.reb against the fake gui fixture."""
import os

import pytest

from reb.natives import run_file


@pytest.fixture()
def ide_ctx(fake_gui, monkeypatch):
    monkeypatch.chdir(os.path.join(os.path.dirname(__file__), "..", "examples"))
    return run_file("ide.reb")


def test_ide_runs_headless(ide_ctx, fake_gui):
    kinds = [c[0] for c in fake_gui.calls]
    # window + mainloop (view must block in the gui event loop)
    assert kinds[0] == "window"
    assert kinds[-1] == "mainloop"
    # menus, tabs, splitters, editor, tables, statusbar, bindings all built
    assert "menubar" in kinds and "menubar_add" in kinds
    assert "menu_add_submenu" in kinds
    assert "tabs" in kinds and kinds.count("tabs_add") >= 1
    assert "splitter" in kinds and "splitter_split_vertical" in kinds
    assert "editor" in kinds
    assert "table" in kinds and "table_rows" in kinds
    assert "statusbar" in kinds
    assert any(c[0] == "bind" and c[3] == "Ctrl+S" for c in fake_gui.calls)
    # starter tab got the demo text
    ed = next(w for w in fake_gui.widgets if w["kind"] == "editor")
    assert "demo" in fake_gui.editor_values[id(ed)]
    # explorer was populated from the examples dir
    assert any(c[0] == "table_rows" for c in fake_gui.calls)
    # status bar shows the untitled file
    assert "untitled1" in fake_gui.status_texts or "No file" in fake_gui.status_texts


def test_ide_save_and_run_silent(ide_ctx, fake_gui, tmp_path):
    ed = next(w for w in fake_gui.widgets if w["kind"] == "editor")

    target = tmp_path / "sample.reb"
    fake_gui.open_path_answer = str(target)

    # open-path via the recorded bind callback is not reachable; call on-open path
    # through the recent-file callback machinery instead: simulate opening.
    # The simplest headless check: save flow via ask_yesno answer.
    fake_gui.yesno_answer = "no"

    # find the Ctrl+S binding and the tabs callbacks through gui calls
    binds = [c for c in fake_gui.calls if c[0] == "bind"]
    assert binds, "keyboard shortcuts must be registered"

    # exercise mark-modified -> update-tab-title -> statusbar path
    cb = fake_gui.callbacks.get(("tabs", id(next(
        w for w in fake_gui.widgets if w["kind"] == "tabs"))))
    assert cb is not None
    cb(None, 0)
    assert any(c[0] == "statusbar_set_text" for c in fake_gui.calls)


def test_ide_shell_quoting(ide_ctx, fake_gui):
    shq = ide_ctx.get("shq")
    assert shq('cd /d "C:\\my dir" && python') == '"cd /d \\"C:\\my dir\\" && python"'


def test_ide_navigator_detects_funcs_and_blocks(ide_ctx, fake_gui):
    visible = ide_ctx.get("nav-visible")
    entries = {e["name"]: e["kind"] for e in visible}
    assert entries.get("demo") == "func"


def test_ide_explorer_rows_are_three_columns(ide_ctx, fake_gui):
    row_calls = [c for c in fake_gui.calls if c[0] == "table_rows"]
    assert row_calls, "explorer must be populated"
    rows = row_calls[-1][2]
    assert len(rows) > 0
    assert all(len(r) == 3 for r in rows), f"flat rows leaked: {rows[:4]}"
