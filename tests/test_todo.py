"""End-to-end test of examples/todo.reb: sqlite3 + VID, headless."""
import os

import pytest

from reb import RebolError, lex, make_global_context
from reb.natives import run_values


@pytest.fixture()
def todo_ctx(tmp_path, monkeypatch, fake_gui):
    monkeypatch.chdir(tmp_path)
    ctx = make_global_context()
    with open(os.path.join(os.path.dirname(__file__), "..", "examples", "todo.reb"),
              encoding="utf-8") as f:
        source = f.read()
    run_values(lex(source), ctx=ctx)
    return ctx


def test_app_bootstraps_database_and_table(todo_ctx, fake_gui, tmp_path):
    assert (tmp_path / "todo.db").exists()
    kinds = [c[0] for c in fake_gui.calls]
    assert "table" in kinds
    assert "table_columns" in kinds
    assert "table_rows" in kinds
    assert "mainloop" in kinds


def test_add_and_complete_and_delete(todo_ctx, fake_gui):
    fake_gui.entry_set(todo_ctx.get("new-task"), "buy milk")
    todo_ctx.get("add-task")()
    fake_gui.entry_set(todo_ctx.get("new-task"), "walk dog")
    todo_ctx.get("add-task")()

    rows_calls = [c for c in fake_gui.calls if c[0] == "table_rows"]
    last_rows = [list(r) for r in rows_calls[-1][2]]
    assert last_rows == [
        [1, "buy milk", "[ ]"],
        [2, "walk dog", "[ ]"],
    ]

    fake_gui.selected_row = 0
    todo_ctx.get("complete-task")()
    rows_calls = [c for c in fake_gui.calls if c[0] == "table_rows"]
    last_rows = [list(r) for r in rows_calls[-1][2]]
    assert last_rows[0] == [1, "buy milk", "[x]"]

    conn = todo_ctx.get("conn")
    cur = conn.execute("SELECT COUNT(*) FROM todos WHERE done = 1")
    assert cur.fetchone()[0] == 1

    fake_gui.selected_row = 1
    todo_ctx.get("delete-task")()
    cur = conn.execute("SELECT COUNT(*) FROM todos")
    assert cur.fetchone()[0] == 1

    cur = conn.execute("SELECT task FROM todos WHERE id = 1")
    assert cur.fetchone()[0] == "buy milk"


def test_add_empty_task_shows_hint(todo_ctx, fake_gui):
    todo_ctx.get("add-task")()
    hint_calls = [c for c in fake_gui.calls if c[0] == "label_text"]
    assert any("type a task first" in str(c) for c in hint_calls)


def test_complete_without_selection_shows_hint(todo_ctx, fake_gui):
    todo_ctx.get("complete-task")()
    hint_calls = [c for c in fake_gui.calls if c[0] == "label_text"]
    assert any("select a task first" in str(c) for c in hint_calls)
