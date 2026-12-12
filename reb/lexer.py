"""Lexer for the reb dialect: turns source text into Rebol values.

Newlines are not significant (Rebol is whitespace-oriented). Comments run
from `;` to end of line. Strings use `"..."` with `^` escapes, or `{...}`
for multiline strings.
"""
import re

from .values import (
    Block, GetWord, LitWord, Pair, Paren, Path, RebolError, SetPath, SetWord,
    Word,
)

_STOP_CHARS = set(" \t\r\n[](){};\"")
_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")
_PAIR_RE = re.compile(r"^([+-]?\d+)x([+-]?\d+)$")


def lex(source):
    """Lex source text into a top-level Block of values."""
    values, _pos, _line = _lex_values(source, 0, 1, top_level=True)
    return values


def _lex_values(src, i, line, top_level=False):
    out = Block(line=line)
    n = len(src)
    while i < n:
        c = src[i]
        if c in " \t\r":
            i += 1
        elif c == "\n":
            line += 1
            i += 1
        elif c == ";":
            while i < n and src[i] != "\n":
                i += 1
        elif c == "[":
            block, i, line = _lex_block(src, i, line)
            out.append(block)
        elif c == "]":
            if top_level:
                raise RebolError("unexpected ']' with no matching '['", line)
            return out, i, line
        elif c == "(":
            paren, i, line = _lex_paren(src, i, line)
            out.append(paren)
        elif c == ")":
            if top_level:
                raise RebolError("unexpected ')' with no matching '('", line)
            return out, i, line
        elif c == '"':
            string, i, line = _lex_string(src, i, line)
            out.append(string)
        elif c == "{":
            string, i, line = _lex_brace_string(src, i, line)
            out.append(string)
        else:
            token, i = _collect_token(src, i)
            if token is not None:
                out.append(_classify(token, line))
    return out, i, line


def _lex_block(src, i, line):
    values, i, line = _lex_values(src, i + 1, line)
    return values, i + 1, line


def _lex_paren(src, i, line):
    values, i, line = _lex_values(src, i + 1, line)
    paren = Paren(values, line=line)
    return paren, i + 1, line


_ESCAPES = {"^/": "\n", "^-": "\t", "^t": "\t", "^^": "^", '^"': '"', "^(tab)": "\t"}


def _lex_string(src, i, line):
    out = []
    i += 1
    n = len(src)
    while i < n:
        c = src[i]
        if c == '"':
            return "".join(out), i + 1, line
        if c == "^":
            two = src[i:i + 2]
            if two in _ESCAPES:
                out.append(_ESCAPES[two])
                i += 2
                continue
        if c == "\n":
            line += 1
        out.append(c)
        i += 1
    raise RebolError("unterminated string literal", line)


def _lex_brace_string(src, i, line):
    out = []
    i += 1
    n = len(src)
    depth = 1
    while i < n:
        c = src[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return "".join(out), i + 1, line
        if c == "\n":
            line += 1
        out.append(c)
        i += 1
    raise RebolError("unterminated multiline string", line)


def _collect_token(src, i):
    n = len(src)
    start = i
    while i < n and src[i] not in _STOP_CHARS:
        i += 1
    token = src[start:i]
    return (token if token else None), i


def _classify(token, line):
    if token.startswith("'"):
        return LitWord(token[1:], line)
    if token.startswith(":"):
        return GetWord(token[1:], line)
    if len(token) > 1 and token.endswith(":"):
        rest = token[:-1]
        if "/" in rest and not rest.startswith("/") and not rest.endswith("/"):
            parts = rest.split("/")
            if all(parts):
                segments = [int(p) if _INT_RE.match(p) else Word(p, line) for p in parts]
                return SetPath(segments, line)
        return SetWord(rest, line)
    if token == "/":
        return Word("/", line)
    if _INT_RE.match(token):
        return int(token)
    if _FLOAT_RE.match(token) and any(ch in token for ch in ".eE"):
        return float(token)
    m = _PAIR_RE.match(token)
    if m:
        return Pair(int(m.group(1)), int(m.group(2)), line)
    if "/" in token and not token.startswith("/") and not token.endswith("/"):
        parts = token.split("/")
        if all(parts):
            segments = [int(p) if _INT_RE.match(p) else Word(p, line) for p in parts]
            return Path(segments, line)
    return Word(token, line)
