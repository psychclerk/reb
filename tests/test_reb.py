import pytest

from reb import (
    NONE, Block, Paren, Pair, Path, RebolError, SetWord, Word, lex,
    make_global_context, run_source,
)


@pytest.fixture()
def ctx():
    return make_global_context()


def do(ctx, source):
    from reb.natives import run_values
    return run_values(lex(f"Rebol []\n{source}"), ctx=ctx)


def test_lex_basic_values():
    block = lex('a: 1 + 2 print "hi" [nested [block]] (1 + 2) 10x20 a/b')
    assert isinstance(block, Block)
    assert isinstance(block[0], SetWord) and block[0].name == "a"
    assert block[1] == 1
    assert isinstance(block[6], Block)
    assert isinstance(block[7], Paren)
    assert block[8] == Pair(10, 20)
    assert isinstance(block[9], Path)


def test_set_and_infix(ctx):
    do(ctx, "x: (2 + 3) * 4")
    assert ctx.get("x") == 20


def test_left_assoc_no_precedence(ctx):
    do(ctx, "y: 2 + 3 * 4")
    assert ctx.get("y") == 20


def test_func_and_return(ctx, capsys):
    do(ctx, """
greet: func [who] [
    return join "Hello, " who
]
print greet "reb"
""")
    assert "Hello, reb" in capsys.readouterr().out


def test_if_either(ctx, capsys):
    do(ctx, """
n: 5
if n > 3 [ print "big" ]
either n > 10 [ print "huge" ] [ print "small" ]
""")
    out = capsys.readouterr().out
    assert "big" in out and "small" in out


def test_foreach_while_repeat(ctx, capsys):
    do(ctx, """
total: 0
foreach v [1 2 3] [ total: total + v ]
print total
repeat i 3 [ prin i ]
count: 0
while [count < 2] [ count: count + 1 ]
print count
""")
    out = capsys.readouterr().out
    assert "6" in out and "123" in out and "2" in out


def test_blocks_are_data_until_do(ctx, capsys):
    do(ctx, """
code: [print "deferred"]
append code [print "!"]
do code
""")
    out = capsys.readouterr().out
    assert "deferred" in out and "!" in out


def test_reduce_and_compose(ctx):
    do(ctx, "a: 10 b: reduce [a 20]")
    reduced = ctx.get("b")
    assert list(reduced) == [10, 20]
    do(ctx, "c: compose [x (1 + 2) [y (4)]]")
    composed = ctx.get("c")
    assert composed[0].name == "x"
    assert composed[1] == 3
    assert isinstance(composed[2], Block)
    assert composed[2][0].name == "y"
    assert composed[2][1] == Paren([4])


def test_python_import_and_paths(ctx, capsys):
    do(ctx, """
math: import "math"
print math/sqrt 16
""")
    assert "4" in capsys.readouterr().out


def test_python_callable_args(ctx, capsys):
    do(ctx, "m: import 'math")
    do(ctx, "print m/pow 2 10")
    assert "1024" in capsys.readouterr().out


def test_python_object_attrs(ctx, capsys):
    do(ctx, """
os: import "os"
print os/getcwd = os/getcwd
""")
    assert "true" in capsys.readouterr().out


def test_string_ops_via_paths(ctx, capsys):
    do(ctx, 's: "reb dialect" print s/upper')
    assert "REB DIALECT" in capsys.readouterr().out


def test_series_functions(ctx):
    do(ctx, "b: copy [1 2 3] append b 4")
    assert list(ctx.get("b")) == [1, 2, 3, 4]
    do(ctx, "n: length? b p: pick b 2 f: first b l: last b")
    assert ctx.get("n") == 4
    assert ctx.get("p") == 2
    assert ctx.get("f") == 1
    assert ctx.get("l") == 4


def test_set_get_words(ctx):
    do(ctx, "x: 42 y: get 'x")
    assert ctx.get("y") == 42
    do(ctx, "set 'x 7")
    assert ctx.get("x") == 7


def test_header_required():
    with pytest.raises(RebolError):
        run_source("print 'no header'")


def test_unknown_word(ctx):
    with pytest.raises(RebolError):
        do(ctx, "no-such-word")


def test_none_and_truthiness(ctx, capsys):
    do(ctx, "x: none print none? x either x [print 'yes] [print 'no]")
    out = capsys.readouterr().out
    assert "true" in out and "no" in out


def test_all_any(ctx):
    do(ctx, "r1: all [1 2 3] r2: all [1 none 3] r3: any [none 5]")
    assert ctx.get("r1") == 3
    assert ctx.get("r2") is NONE
    assert ctx.get("r3") == 5


def test_mold_form(ctx):
    do(ctx, 's: mold [a "b" (1 + 2)]')
    assert ctx.get("s") == '[a "b" (1 + 2)]'


def test_do_string(ctx, capsys):
    do(ctx, 'do "print 5 + 5"')
    assert "10" in capsys.readouterr().out


def test_view_requires_wx(ctx):
    try:
        import wx  # noqa: F401
        has_wx = True
    except ImportError:
        has_wx = False
    if not has_wx:
        with pytest.raises(RebolError):
            do(ctx, "view [button \"x\"]")


def test_lex_set_path():
    from reb import SetPath
    block = lex("a/b: 1")
    assert isinstance(block[0], SetPath)
    assert block[0].segments[0].name == "a" and block[0].segments[1].name == "b"
    assert isinstance(lex("a/b")[0], Path)


def eval_last(ctx, source):
    from reb import Block
    return ctx.eval_ref.do_block(Block(lex(source)), ctx)


def test_set_path_assigns_and_reads(ctx):
    do(ctx, "d: dict [x 1]\nd/x: 5\n")
    assert eval_last(ctx, "d/x") == 5
    do(ctx, "lst: copy [10 20 30]\nlst/2: 99\n")
    assert eval_last(ctx, "lst/2") == 99


def test_set_path_plain_object(ctx):
    class Box:
        pass
    ctx.set("box", Box())
    do(ctx, "box/size: 42\n")
    assert ctx.get("box").size == 42


def test_set_path_index_tail(ctx):
    do(ctx, "b: [1 2 3]\nb/1: 5\n")
    assert eval_last(ctx, "b/1") == 5


def test_set_path_rejected_as_value(ctx):
    with pytest.raises(RebolError):
        do(ctx, "x: 1\ny: x/1:\n")


def test_caret_tab_escape():
    from reb.lexer import lex
    toks = lex('"a^tb"')
    assert any(v == "a\tb" for v in toks)
