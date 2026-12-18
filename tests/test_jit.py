"""Tests for the --jit compiler (reb/compiler.py + reb/jitrt.py)."""
import os
import shutil
import subprocess
import sys
import time

import pytest

from reb.compiler import cache_path, run_jit
from reb.natives import run_source

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

MIXED = '''Rebol []

square: func [x] [
    return x * x
]

total: 0
i: 0
while [i < 2000] [
    i: i + 1
    total: total + (i * 2)
]

sum: 0
foreach n [1 2 3 4 5] [
    sum: sum + n
]

repeat k 3 [
    print rejoin ["k=" k]
]

either sum > 10 [
    print "big"
] [
    print "small"
]

d: dict [a 1 b 2]
d/a: 42
print d/a
print square 7

items: append copy [] "x"
print length? items
print total
print sum
'''


def _run_interpreted(source):
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        run_source(source, filename="<test>")
    return buf.getvalue()


def _run_jit(tmp_path, source, name="s.reb"):
    import io
    import contextlib
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        run_jit(str(path))
    return buf.getvalue()


def test_jit_matches_interpreter(tmp_path):
    expected = _run_interpreted(MIXED)
    got = _run_jit(tmp_path, MIXED)
    assert got == expected
    assert "4002000" in got


def test_jit_compiles_hot_path_and_caches(tmp_path):
    _run_jit(tmp_path, MIXED)
    cache = cache_path(str(tmp_path / "s.reb"))
    assert os.path.isfile(cache)
    with open(cache, encoding="utf-8") as f:
        text = f.read()
    assert text.startswith("# reb-jit v")
    assert "__rt.op" in text
    assert "while __rt.T(" in text
    assert "__rt.make_func" in text


def test_jit_cache_reused_until_source_changes(tmp_path):
    _run_jit(tmp_path, MIXED)
    cache = cache_path(str(tmp_path / "s.reb"))
    before = os.stat(cache).st_mtime_ns
    time.sleep(0.01)
    _run_jit(tmp_path, MIXED)
    assert os.stat(cache).st_mtime_ns == before
    changed = MIXED.replace("print square 7", "print square 9")
    got = _run_jit(tmp_path, changed)
    assert "81" in got
    assert os.stat(cache).st_mtime_ns != before


def test_jit_user_function_is_lenient_like_rebol_function(tmp_path):
    got = _run_jit(tmp_path, MIXED)
    assert "49" in got
    from reb import jitrt
    from reb.values import NONE
    seen = {}
    def fn(local):
        seen["x"] = jitrt.g(local, "x")
        return jitrt.g(local, "x")
    closure = jitrt.make_func(None, ["x"], fn, [])
    assert closure(5) == 5
    assert closure() is NONE
    closure(1, 2, 3)
    assert seen["x"] == 1
    import inspect
    assert str(inspect.signature(closure)) == "(x)"


def test_jit_pylua_import_precompiled(tmp_path):
    (tmp_path / "mathx.pylua").write_text(
        "def double(v)\n    return v * 2\nend\n", encoding="utf-8")
    script = 'Rebol []\nm: import "mathx"\nprint m/double 21\n'
    got = _run_jit(tmp_path, script, name="use.reb")
    assert got.strip().endswith("42")
    assert (tmp_path / "mathx.py").is_file()
    cached = _run_jit(tmp_path, script, name="use.reb")
    assert cached.strip().endswith("42")


def test_jit_fallback_after_user_call_statement(tmp_path):
    script = '''Rebol []
times: func [n] [
    out: copy []
    repeat i n [
        append out i
    ]
    return out
]
r: times 3
print r
print "after"
'''
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected


def test_jit_cli_flag(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    shutil.copy(os.path.join(REPO, "examples", "hello.reb"), sub / "hello.reb")
    proc = subprocess.run(
        [sys.executable, os.path.join(REPO, "reb.py"), "--jit", "sub/hello.reb"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "Hello from the reb dialect!" in proc.stdout
    assert (sub / "hello.jit.py").is_file()


def test_jit_cli_matches_interpreted_output(tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    shutil.copy(os.path.join(REPO, "examples", "hello.reb"), sub / "hello.reb")
    plain = subprocess.run(
        [sys.executable, os.path.join(REPO, "reb.py"), "sub/hello.reb"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60)
    jitted = subprocess.run(
        [sys.executable, os.path.join(REPO, "reb.py"), "--jit", "sub/hello.reb"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert jitted.stdout == plain.stdout
    assert jitted.returncode == plain.returncode == 0


def test_jit_word_count_loops_compile_to_python_loops():
    from reb.compiler import compile_script
    code, _ = compile_script('Rebol []\nn: 5\nloop n []\n')
    assert "for __it" in code and "__rt.dob" not in code
    code, _ = compile_script(
        'Rebol []\nr: 0\nrepeat idx 10 [r: r + idx]\n')
    assert "range(1, int(" in code and "__rt.dob" not in code
    code, _ = compile_script(
        'Rebol []\nr: 0\nforeach t r [print t]\n')
    assert "for __it" in code and "__rt.dob" not in code


def test_jit_word_count_loops_match_interpreted(tmp_path):
    script = '''Rebol []
n: 4
acc: 0
loop n [
    acc: acc + 1
]
repeat idx n [
    acc: acc + idx * 10
]
names: copy []
append names "a"
append names "b"
seen: 0
foreach nm names [
    seen: seen + 1
]
print acc
print seen
'''
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected


def test_jit_user_calls_and_word_args_compile():
    from reb.compiler import compile_script
    code, _ = compile_script('''Rebol []
f: func [x] [return x * 2]
r: f 21
''')
    assert "__rt.fcall(__ctx, 'f'," in code and "__rt.dob" not in code
    code, _ = compile_script('''Rebol []
lst: copy []
x: 42
append lst x
''')
    assert "__rt.call(__ctx, 'append', [__rt.wexpr" in code
    assert "__rt.dob" not in code
    # zero-arity user calls compile even when followed by more statements
    code, _ = compile_script('''Rebol []
tick: func [] [return 1]
n: tick
loop n []
''')
    assert "__rt.fcall(__ctx, 'tick', [])" in code and "__rt.dob" not in code


def test_jit_user_calls_match_interpreted(tmp_path):
    script = '''Rebol []
dummy: func [x] [
    return x * 2
]
total: 0
repeat idx 5 [
    total: total + dummy idx
]
lst: copy []
append lst dummy 3
append lst total
d: dict []
pairs: copy []
append pairs "k"
append pairs lst
print total
print last lst
'''
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected


def test_jit_block_literals_hoisted(tmp_path):
    from reb.compiler import compile_script
    script = '''Rebol []
n: 3
msg: ""
loop n [
    msg: rejoin ["v: " n " !"]
]
print msg
'''
    code, _ = compile_script(script)
    # the rejoin block literal must be a module-level constant, not a
    # per-iteration __rt.BL(...) inside the loop body
    assert "__k1 = __rt.BL(" in code
    loop_line = [ln for ln in code.splitlines() if "__rt.call(__ctx, 'rejoin'" in ln][0]
    assert "__rt.BL(" not in loop_line
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected


def test_jit_literal_arithmetic_folds(tmp_path):
    from reb.compiler import compile_script
    script = '''Rebol []
res: 0
loop 4 [
    res: 2 ** 8
]
total: 1 + 2 * 3
print res
print total
'''
    code, _ = compile_script(script)
    assert "__rt.s(__ctx, 'res', 256)" in code
    assert "__rt.op" not in code
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected


def test_jit_refined_native_path_call_compiles(tmp_path):
    from reb.compiler import compile_script
    script = '''Rebol []
v: switch/default 5 [1 "one" 5 "five"] "other"
w: switch/default 9 [1 "one"] "fallback"
print v
print w
'''
    code, _ = compile_script(script)
    assert "__rt.call(__ctx, 'switch/default', [5," in code
    assert "__rt.dob" not in code
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected


def test_jit_loop_invariant_reads_hoisted(tmp_path):
    from reb.compiler import compile_script
    script = '''Rebol []
test-arith: func [n] [
    aa: 1
    bb: 2
    cc: 0
    loop n [
        cc: (aa + bb) * 2 - 1
    ]
]
test-arith 100
print cc
'''
    code, _ = compile_script(script)
    # aa/bb resolved once before the loop, referenced as plain temps inside
    assert "__rt.wexpr(__ctx, 'aa')" in code
    lines = code.splitlines()
    hoist_idx = [i for i, ln in enumerate(lines) if "__h" in ln and "'aa'" in ln][0]
    for_idx = [i for i, ln in enumerate(lines) if "for __it" in ln][0]
    assert hoist_idx < for_idx
    assert "__rt.wexpr(__ctx, 'aa')" not in "".join(lines[for_idx:])
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected


def test_jit_closure_word_not_hoisted_out_of_loop(tmp_path):
    # regression: `counter: make-counter` must NOT be treated as a plain
    # word (func is a native, so the old classification marked the
    # closure plain and hoisted the call out of the loop - the loop body
    # then ran once instead of n times)
    from reb.compiler import compile_script
    script = '''Rebol []
make-counter: func [] [
    count: 0
    increment: func [] [
        count: count + 1
        return count
    ]
    return :increment
]
n: 50
counter: make-counter
loop n [
    counter
]
print count
'''
    code, _ = compile_script(script)
    assert "'counter'" not in "".join(ln for ln in code.splitlines()
                                      if ln.startswith("__h"))
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected
    assert got.strip() == "50"


def test_jit_benchmark_shape_zero_fallbacks(tmp_path):
    # run-benchmark shape: path calls + param-held function calls must
    # compile via runtime-probed guards, with NO interpreter fallback
    from reb.compiler import compile_script
    script = '''Rebol []
time-mod: import "time"
kernel: func [n] [
    total: 0
    repeat idx n [
        total: total + idx
    ]
    return total
]
run-bench: func [name n fn] [
    prin rejoin ["run " name " "]
    start: time-mod/perf_counter
    fn n
    duration: time-mod/perf_counter - start
    print rejoin ["done " name]
    return duration
]
d: run-bench "k" 100 :kernel
if d > 0 [
    print "positive"
]
'''
    code, _ = compile_script(script)
    lines = code.splitlines()
    dobs = [i for i, ln in enumerate(lines) if "__rt.dob(" in ln]
    real = [i for i in dobs if lines[i - 1].strip() != "else:"]
    assert real == [], f"real fallbacks at {[lines[i][:80] for i in real]}"
    assert "__rt.pprobe(__ctx" in code
    assert "__rt.arity_ok(__ctx, 'fn', 1)" in code
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected
    assert "done k" in got and "positive" in got


def test_jit_path_guard_needs_args_falls_back(tmp_path):
    # a module function requiring an argument: the probe must return
    # NEEDS_ARGS and the interpreter branch must produce the same result
    script = '''Rebol []
time-mod: import "time"
stamp: time-mod/ctime 0
print stamp
x: 1
y: 2
z: x - y
print z
'''
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected


def test_jit_word_head_path_not_guarded(tmp_path):
    # regression: `print d/a` is a call with a path argument - the path
    # guard must not treat the word as an assignment target and drop it
    script = '''Rebol []
d: dict [a 1 b 2]
d/a: 42
print d/a
square-7: 49
print square-7
'''
    expected = _run_interpreted(script)
    got = _run_jit(tmp_path, script)
    assert got == expected
    assert "42" in got
