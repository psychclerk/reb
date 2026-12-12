"""Tests that reb_idehelper's highlighting vocabulary matches reb."""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reb_idehelper as h
from reb.natives import make_global_context
from reb.vid import _VID_KEYWORDS


def test_rebol_builtins_are_real_natives():
    from reb.evaluator import _OPERATORS
    ctx = make_global_context()
    globals_ = set(ctx.vars.keys()) | set(_OPERATORS.keys())
    for w in h.REBOL_BUILTINS:
        assert w in globals_, f"{w} is not a reb native"


def test_rebol_keywords_are_known_words():
    from reb.evaluator import _OPERATORS
    known = set(make_global_context().vars.keys())
    known |= set(_OPERATORS.keys())
    known |= set(_VID_KEYWORDS)
    known |= set(h.REBOL_CONSTANTS)
    # `title` is a VID handler word but kept out of _VID_KEYWORDS so that
    # `window title some-var` still resolves variables
    known.add("title")
    for w in h.REBOL_KEYWORDS:
        if w == "Rebol":
            continue
        assert w in known, f"{w} is neither a native nor a VID word"


def test_color_words_match_vid():
    from reb.vid import REBOL_COLORS
    assert set(h.REBOL_COLORS) == set(REBOL_COLORS.keys())


def test_runtime_words_include_natives():
    words = h.runtime_words()
    assert "foreach" in words
    assert "length?" in words


def test_getter_strings_nonempty_and_disjoint():
    kw = h.get_rebol_keywords().split()
    bi = h.get_rebol_builtins().split()
    assert kw and bi
    assert not (set(kw) & set(bi)), "a word highlighted as keyword and builtin"
    assert "view" in kw
    assert "rejoin" in bi


def test_completion_words_include_gui_and_colors():
    src = "my-func: func [] []\n"
    words = h.reb_completion_words(src)
    assert "my-func" in words
    assert "rejoin" in words
    assert "red" in words
