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


def _runs(styles):
    """Collapse a style-byte array into (style, text) spans."""
    out = []
    cur, start = styles[0], 0
    for i in range(1, len(styles)):
        if styles[i] != cur:
            out.append((cur, i - start))
            cur, start = styles[i], i
    out.append((cur, len(styles) - start))
    return out


def _styled_spans(src, style):
    """Yield the styled substrings of src for one style value."""
    st = h.tokenize_reb(src)
    i = 0
    while i < len(st):
        if st[i] == style:
            j = i
            while j < len(st) and st[j] == style:
                j += 1
            yield src[i:j]
            i = j
        else:
            i += 1


def test_tokenize_reb_comments_strings_numbers():
    st = h.tokenize_reb("x: 1 ; trailing note\n; full line\n")
    # ';' comments win both whole-line and trailing
    assert list(_styled_spans("a ; note", h.REB_ST_COMMENT)) == ["; note"]
    assert list(_styled_spans("; top\nb", h.REB_ST_COMMENT)) == ["; top"]
    assert list(_styled_spans('s: "a^"quoted^" b"', h.REB_ST_STRING)) \
        == ['"a^"quoted^" b"']
    # brace strings nest and span lines
    assert list(_styled_spans("t: {a {b} c}", h.REB_ST_STRING)) == ["{a {b} c}"]
    assert list(_styled_spans("t: {x\ny}", h.REB_ST_STRING)) == ["{x\ny}"]
    # escaped ^{ does not open a nested brace string
    assert list(_styled_spans('t: {a ^{ b}', h.REB_ST_STRING)) == ["{a ^{ b}"]
    # numbers: ints, decimals, VID pairs, color tuples
    nums = " ".join(_styled_spans("1 3.14 1280x820 215.130.40",
                                  h.REB_ST_NUMBER))
    assert nums == "1 3.14 1280x820 215.130.40"


def test_tokenize_reb_words_case_insensitive_paths():
    # keywords and builtins match case-insensitively
    assert list(_styled_spans("FUNC", h.REB_ST_KEYWORD)) == ["FUNC"]
    assert list(_styled_spans("Rejoin", h.REB_ST_BUILTIN)) == ["Rejoin"]
    # set-words, get-words and paths classify by their word part;
    # gui family paths head with a VID face word, so they style keyword
    assert list(_styled_spans("demo: func", h.REB_ST_KEYWORD)) == ["func"]
    assert list(_styled_spans("editor/set-text", h.REB_ST_KEYWORD)) \
        == ["editor/set-text"]
    assert list(_styled_spans("statusbar/set-text sbar", h.REB_ST_KEYWORD)) \
        == ["statusbar/set-text"]
    # 'Rebol' header word is a keyword
    assert list(_styled_spans("Rebol []", h.REB_ST_KEYWORD)) == ["Rebol"]


def test_tokenize_reb_operators_and_style_indices():
    assert list(_styled_spans("if idx >= 0", h.REB_ST_OPERATOR)) == [">="]
    assert list(_styled_spans("x * y", h.REB_ST_OPERATOR)) == ["*"]
    # style bytes reuse the themed Scintilla STC_P_* indices reb_gui uses
    assert h.REB_ST_DEFAULT == 0
    assert h.REB_ST_COMMENT == 1
    assert h.REB_ST_NUMBER == 2
    assert h.REB_ST_STRING == 3
    assert h.REB_ST_KEYWORD == 5
    assert h.REB_ST_OPERATOR == 10
    assert h.REB_ST_BUILTIN == 14


def test_tokenize_reb_covers_every_char():
    # ide2.reb: full coverage, sensible mix, no crash
    src = open("ide2.reb", encoding="utf-8").read() \
        if __import__("os").path.exists("ide2.reb") else None
    if src is None:
        src = open(__import__("os").path.join(
            __import__("os").path.dirname(__file__), "..", "examples",
            "ide2.reb"), encoding="utf-8").read()
    st = h.tokenize_reb(src)
    assert len(st) == len(src)
    assert set(st) <= {0, 1, 2, 3, 5, 10, 14}
    assert h.REB_ST_COMMENT in set(st)
    assert h.REB_ST_STRING in set(st)
    # unclosed string/brace must not loop forever
    assert len(h.tokenize_reb('a "unclosed')) == len('a "unclosed')
    assert len(h.tokenize_reb("{never closed'))")) == len("{never closed'))")
