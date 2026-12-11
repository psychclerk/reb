"""Tests for the reb.py command-line runner."""
import os
import shutil
import subprocess
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def test_script_runs_in_its_own_directory(tmp_path):
    # todo.reb creates todo.db relative to its own folder, even when
    # launched from elsewhere (wx is missing here, so the run stops at
    # `view` with an error -- after the db was already created)
    script_dir = tmp_path / "sub"
    script_dir.mkdir()
    shutil.copy(os.path.join(REPO, "examples", "todo.reb"),
                script_dir / "todo.reb")
    proc = subprocess.run(
        [sys.executable, os.path.join(REPO, "reb.py"), "sub/todo.reb"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert (script_dir / "todo.db").exists()
    assert not (tmp_path / "todo.db").exists()


def test_script_dir_word(tmp_path):
    from reb import make_global_context
    from reb.natives import run_source
    ctx = run_source('Rebol []\n', filename=str(tmp_path / "x.reb"))
    assert ctx.get("script-dir") == str(tmp_path)
    assert ctx.get("__dir__") == str(tmp_path)
