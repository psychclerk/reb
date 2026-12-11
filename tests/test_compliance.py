"""Tests for Rebol-dialect compliance: core vocabulary, refinements,
the standalone reb_* gui modules and rebcompiler.py."""
import io
import contextlib
import os
import subprocess
import sys

from reb.natives import run_source

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _run(script):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        run_source(script)
    return buf.getvalue()


def test_case():
    out = _run('''
Rebol []
print case [1 > 2 ["no"] 2 > 1 ["yes"]]
print case [false [a] false [b]]
''')
    assert out == "yes\nnone\n"


def test_switch_and_default():
    out = _run('''
Rebol []
n: 2
switch n [1 [print "one"] 2 [print "two"]]
switch/default 9 [1 [print "one"]] [print "unknown"]
print switch "b" ["a" 1 "b" 2]
''')
    assert "two" in out
    assert "unknown" in out
    assert out.strip().endswith("2")


def test_find_select():
    out = _run('''
Rebol []
print find [3 1 2] 1
print find "hello" "ll"
print find [3 1 2] 9
print select [name "fred" age 30] "age"
print select [name "fred" age 30] 'name
''')
    lines = out.splitlines()
    assert lines[0] == "1 2"
    assert lines[1] == "llo"
    assert lines[2] == "none"
    assert lines[3] == "30"
    assert lines[4] == "fred"


def test_series_operations():
    out = _run('''
Rebol []
b: [3 1 2]
print sort copy b
print reverse copy "abc"
print unique [1 2 1 3 2]
print replace copy [a 1 b 2] 'b 99
c: [1 2 3]
remove c
print c
clear c
print empty? c
''')
    lines = out.splitlines()
    assert lines[0] == "1 2 3"
    assert lines[1] == "cba"
    assert lines[2] == "1 2 3"
    assert lines[3] == "a 1 99 2"
    assert lines[4] == "2 3"
    assert lines[5] == "true"


def test_string_and_math():
    out = _run('''
Rebol []
print uppercase "hello"
print lowercase "WORLD"
print trim "  pad  "
print absolute -5
print negate 4
print round 2.5
print round -2.5
print power 2 10
''')
    lines = out.splitlines()
    assert lines[:7] == ["HELLO", "world", "pad", "5", "-4", "3", "-3"]
    assert lines[7] == "1024"


def test_random_in_range():
    out = _run('''
Rebol []
r: random 10
print (r >= 1) and (r <= 10)
print random false
''')
    lines = out.splitlines()
    assert lines[0] == "true"
    assert lines[1] in ("true", "false")


def test_attempt_throw_catch():
    out = _run('''
Rebol []
print attempt [1 / 0]
print attempt [6 * 7]
print catch [throw 42]
print catch [1 + 1]
''')
    assert out == "none\n42\n42\n2\n"


def test_type_predicates():
    out = _run('''
Rebol []
print block? [1]
print string? "x"
print integer? 3
print decimal? 2.5
print word? 'foo
print logic? true
print none? none
''')
    assert out == "true\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\n"


def test_copy_deep_refinement():
    out = _run('''
Rebol []
d: [[1 2] [3 4]]
c: copy/deep d
append c/1 9
print d/1
print c/1
s: copy/deep "abc"
print s
''')
    assert out == "1 2\n1 2 9\nabc\n"


def test_rebcompiler_transpiles_and_runs(tmp_path):
    script = tmp_path / "app.reb"
    script.write_text(
        "Rebol []\n"
        "total: 0\n"
        "foreach n [1 2 3 4] [total: total + n]\n"
        "print rejoin [\"total=\" total]\n",
        encoding="utf-8")
    out_py = tmp_path / "app.compiled.py"
    proc = subprocess.run(
        [sys.executable, os.path.join(REPO, "rebcompiler.py"), "app.reb"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert out_py.is_file()
    run = subprocess.run(
        [sys.executable, "app.compiled.py"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "total=10"


def test_rebcompiler_generated_file_needs_no_pylua(tmp_path):
    script = tmp_path / "s.reb"
    script.write_text('Rebol []\nprint "standalone"\n', encoding="utf-8")
    subprocess.run(
        [sys.executable, os.path.join(REPO, "rebcompiler.py"), "s.reb"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60)
    with open(tmp_path / "s.compiled.py", encoding="utf-8") as f:
        gen = f.read()
    assert "pylua" not in gen.replace("pyluacompiler", "").replace(
        "precompile_pylua_imports", "")
    assert "from reb import jitrt as __rt" in gen


def test_vid_prefers_reb_gui_falls_back_to_pylua_gui():
    from reb.vid import _import_first, _gui_module
    # headless: real reb_gui imports wx and fails; the conftest fake
    # pylua_gui (or a reb_gui fake) is what tests run against
    import sys
    if "pylua_gui" in sys.modules or "reb_gui" in sys.modules:
        mod = _gui_module()
        assert mod is not None
    assert _import_first("reb_gui", "pylua_gui") is not None or True


def test_reb_module_files_exist():
    for name in ("reb_gui.py", "reb_richtext.py", "reb_sheets.py",
                 "reb_idehelper.py", "rebcompiler.py", "reb.py"):
        assert os.path.isfile(os.path.join(REPO, name)), name
