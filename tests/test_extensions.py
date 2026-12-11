"""Tests for the pylua extension modules: richtext, sheets, idehelper, compiler."""
import os
import pytest
import subprocess
import sys

from reb import lex, make_global_context
from reb.natives import run_values


REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def run_ctx(ctx, source):
    run_values(lex(f"Rebol []\n{source}"), ctx=ctx)


def test_vid_richtext_word_and_face_paths(side_modules):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "RT"
    doc: richtext "hello doc"
    do [
        doc/text: rejoin [(doc/text) "!"]
    ]
]
""")
    calls = [c[0] for c in side_modules.calls]
    assert "richtext" in calls and "richtext_set_text" in calls
    sets = [c for c in side_modules.calls if c[0] == "richtext_set_text"]
    assert sets[-1][2] == "hello doc!"


def test_vid_richtext_on_change(side_modules):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "RT2"
    doc: richtext "" on-change [ print "changed" ]
]
""")
    names = [c[0] for c in side_modules.calls]
    assert "richtext_on_change" in names
    cbs = side_modules.richtext.change_callbacks
    assert len(cbs) == 1
    list(cbs.values())[0]()  # runs without error


def test_vid_sheet_word_data_and_face_paths(side_modules):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "Sheet"
    g: sheet 4x3
    do [
        g/data: [["a" "b"] ["c"]]
        g/rows: 8
        g/labels: ["Name" "Qty"]
        n: g/rows
    ]
]
""")
    calls = [c[0] for c in side_modules.calls]
    assert ("datagrid", 4, 3) in side_modules.calls
    assert "set_row_count" in calls and "set_col_labels" in calls
    cells = {(r, c): v for (_, r, c, v) in
             [x for x in side_modules.calls if x[0] == "set_cell"]}
    assert cells[(0, 0)] == "a" and cells[(0, 1)] == "b" and cells[(1, 0)] == "c"
    assert side_modules.sheets.counts[id(ctx.get("g"))][0] == 8


def test_vid_sheet_on_cell_events(side_modules):
    ctx = make_global_context()
    run_ctx(ctx, """
view [
    window "S2"
    g: sheet on-change [ print "cell" ] on-select [ print "sel" ]
]
""")
    names = [c[0] for c in side_modules.calls]
    assert "on_cell_change" in names and "on_cell_select" in names


def test_side_module_words_bound(side_modules):
    ctx = make_global_context()
    assert callable(ctx.get("richtext_bold"))
    assert callable(ctx.get("get_cell"))
    assert callable(ctx.get("attach"))
    assert callable(ctx.get("compile_pylua_to_py"))
    # builtin shims from pyluacompiler must NOT leak into the dialect
    assert not ctx.has("list")


def test_missing_side_module_raises(monkeypatch):
    import sys
    from reb import RebolError
    from reb import vid
    monkeypatch.setitem(sys.modules, "pylua_sheets", None)
    vid._SIDE_MODULES.clear()
    ctx = make_global_context()
    with pytest.raises(RebolError):
        run_ctx(ctx, 'view [ window "S" g: sheet ]')
    vid._SIDE_MODULES.clear()


def test_compiler_transpiles_and_output_runs(tmp_path):
    import pyluacompiler
    src = tmp_path / "app.lua"
    src.write_text(
        'x = 2\n'
        'def double(n)\n'
        '    return n * 2\n'
        'end\n'
        'print(double(x))\n'
        'for i in [1, 2, 3] do\n'
        '    print(i)\n'
        'end\n', encoding="utf-8")
    out = tmp_path / "app.py"
    pyluacompiler.compile_pylua_to_py(str(src), str(out))
    assert out.exists()
    proc = subprocess.run([sys.executable, str(out)], capture_output=True,
                          text=True, timeout=60, cwd=str(tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert "4" in proc.stdout and "1" in proc.stdout and "3" in proc.stdout
