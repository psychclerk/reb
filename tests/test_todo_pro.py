"""End-to-end test of examples/todo-pro.reb: menus, child windows, lifecycle."""
import os

import pytest

from reb import lex, make_global_context
from reb.natives import run_values


@pytest.fixture()
def pro_ctx(tmp_path, monkeypatch, fake_gui):
    monkeypatch.chdir(tmp_path)
    ctx = make_global_context()
    with open(os.path.join(os.path.dirname(__file__), "..", "examples", "todo-pro.reb"),
              encoding="utf-8") as f:
        source = f.read()
    run_values(lex(source), ctx=ctx)
    return ctx


def windows(fake_gui):
    return [w for w in fake_gui.widgets if w["kind"] == "window"]


def last_rows(fake_gui):
    return [list(r) for r in
            [c for c in fake_gui.calls if c[0] == "table_rows"][-1][2]]


def test_boot_creates_db_menus_statusbar(pro_ctx, fake_gui, tmp_path):
    assert (tmp_path / "todo-pro.db").exists()
    names = [c[0] for c in fake_gui.calls]
    assert names.count("menubar_add") == 3
    assert names.count("menu_add") == 12
    assert "statusbar" in names and "mainloop" in names
    assert any(t.startswith("open: 0") for t in fake_gui.status_texts)


def test_add_complete_progress_status(pro_ctx, fake_gui):
    fake_gui.entry_set(pro_ctx.get("new-task"), "buy milk")
    pro_ctx.get("add-task")()
    fake_gui.entry_set(pro_ctx.get("new-task"), "walk dog")
    pro_ctx.get("add-task")()
    assert last_rows(fake_gui) == [
        [1, "buy milk", "[ ]"],
        [2, "walk dog", "[ ]"],
    ]
    assert "open: 2    done: 0" in fake_gui.status_texts

    fake_gui.selected_row = 0
    pro_ctx.get("complete-task")()
    assert "open: 1    done: 1" in fake_gui.status_texts
    progress = [c for c in fake_gui.calls if c[0] == "progress_set"][-1]
    assert progress[2] == 50


def test_details_child_window_lifecycle(pro_ctx, fake_gui):
    pro_ctx.get("open-details")()
    assert any("Select a task first." in t[1] for t in fake_gui.messages)

    fake_gui.entry_set(pro_ctx.get("new-task"), "detail me")
    pro_ctx.get("add-task")()
    fake_gui.selected_row = 0
    pro_ctx.get("open-details")()
    assert len(windows(fake_gui)) == 2
    assert windows(fake_gui)[-1]["args"][1] == 360
    text = [c for c in fake_gui.calls if c[0] == "textarea_set"][-1][2]
    assert "detail me" in text

    # close via the child window's Close button, then reopen
    buttons = [w for w in fake_gui.widgets if w["kind"] == "button"]
    fake_gui.callbacks[id(buttons[-1])]()
    assert not fake_gui.window_is_open(pro_ctx.get("details-win"))
    pro_ctx.get("open-details")()
    assert len(windows(fake_gui)) == 3

    # closing through the frame's X handler runs the on-close body,
    # which rebinds details-win to none
    from reb import NONE
    fake_gui.close_callbacks[id(windows(fake_gui)[-1])]()
    assert pro_ctx.get("details-win") is NONE


def test_delete_with_confirm_dialog(pro_ctx, fake_gui):
    fake_gui.entry_set(pro_ctx.get("new-task"), "temp")
    pro_ctx.get("add-task")()
    fake_gui.selected_row = 0

    fake_gui.confirmed = False
    pro_ctx.get("delete-task")()
    assert "delete cancelled" in fake_gui.status_texts
    assert last_rows(fake_gui) == [[1, "temp", "[ ]"]]

    fake_gui.confirmed = True
    pro_ctx.get("delete-task")()
    assert last_rows(fake_gui) == []
    assert any(t[0] == "Delete" and "task #1" in t[1] for t in fake_gui.messages)


def test_menu_actions_drive_app(pro_ctx, fake_gui):
    menus = [w for w in fake_gui.widgets if w["kind"] == "menubar_add"]
    fake_gui.entry_set(pro_ctx.get("new-task"), "from menu")
    add_cb = None
    tasks_menu = menus[1]
    add_cb = fake_gui.menu_callbacks[(id(tasks_menu), "Add")]
    add_cb()
    assert last_rows(fake_gui) == [[1, "from menu", "[ ]"]]

    fake_gui.menu_callbacks[(id(menus[2]), "About")]()
    assert fake_gui.messages[-1][0] == "About Todo Pro"

    fake_gui.menu_callbacks[(id(menus[0]), "Exit")]()
    assert ("quit",) in fake_gui.calls
