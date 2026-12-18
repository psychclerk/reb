"""Static compiler for the reb dialect (--jit).

Compiles a reb script into straight Python code that drives the reb
runtime through reb.jitrt:

- set-words / set-paths, literals, arithmetic and comparisons (reb's
  left-associative infix is preserved via ``__rt.op``),
- control flow (``if``, ``either``, ``foreach``, ``repeat``, ``loop``,
  ``while``) becomes real Python control flow,
- ``name: func [spec] [body]`` becomes a Python closure,
- natives with static arity (print, rejoin, append, import, view, ...)
  become ``__rt.call(ctx, name, [...])``,
- block literals and paths are hoisted to module-level constants
  (``__kN``) so loop bodies do not rebuild them per iteration - this
  also matches the interpreter, where a literal block evaluates to the
  same object every time,
- literal-operator-literal arithmetic is folded at compile time,
- refined-native paths whose full name is a known native (e.g.
  ``switch/default x cases default``) compile as static-arity calls.

Script-defined function calls whose definition was seen earlier
compile with their static arity (name: func [spec] [...] records the
params); call arguments resolve bare words at runtime with
zero-arity-callable semantics (__rt.wexpr). Known limits, documented
in favour of compiling hot loops: a word reassigned to a callable of
a different arity after a call site, or a multi-argument callable
stored in a word used as a call argument, does not reproduce the
interpreter's statement-splicing behaviour in compiled code.

Statements whose argument consumption is decided only at runtime
(``time-mod/perf_counter`` style module paths followed by arguments,
and callables held in words/params followed by arguments - ``fn n``)
compile as a runtime-probed guard instead of falling back: a probe
(``__rt.pprobe`` / ``__rt.arity_ok``) decides whether the callee
takes exactly the statically consumed arguments. If it does, the
rest of the block stays compiled; if it reports NEEDS_ARGS, the
remaining raw items are executed by the interpreter (``__rt.dob``)
for that one statement. The probe costs nothing per loop iteration:
guards wrap whole statements, so each runs once per statement
execution, and the probed object (Native, RebolFunction, py
callable) never changes between runs of the same site in practice. `run_jit` caches the generated source as ``<script>.jit.py`` next
to the script and pre-compiles imported ``.pylua`` modules to native
Python with pyluacompiler.
"""
import builtins
import hashlib
import importlib.util
import os
import re
import sys

from . import jitrt as _rt
from . import natives as _natives
from .evaluator import Native, _OPERATORS
from .lexer import lex
from .values import (
    Block, GetWord, LitWord, NONE, Pair, Paren, Path, RebolError, SetPath,
    SetWord, Word,
)

JIT_VERSION = 6  # v6: runtime-probed guards for paths and param calls

_NUM_RE = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
_INF = float("inf")


class _Unsupported(Exception):
    """Raised when a construct has no static compilation."""


def _native_table():
    table = {}
    for obj in vars(_natives).values():
        if isinstance(obj, Native):
            table[obj.name] = obj
    return table


class Compiler:
    def __init__(self):
        self.natives = _native_table()
        self.operators = set(_OPERATORS)
        self.tmp = 0
        # script-defined function arities seen so far (name -> params);
        # lets `f x y` compile as a real call instead of bailing to the
        # interpreter. A word reassigned to a different arity after the
        # call site is compiled is not supported (documented limit).
        self.func_defs = {}
        # hoisted literal constants (block literals, paths), emitted at
        # module level so loops do not rebuild them per iteration
        self.consts = []
        # words every assignment has proven to hold a plain (non-callable)
        # reb value, and words known to hold callables - feeds loop read
        # hoisting
        self.plain_words = set()
        self.callable_words = set()
        # active loop-invariant read hoists (word -> python temp), used
        # while compiling a loop body
        self.hoisted = {}

    # ---------- program ----------

    def compile_program(self, body):
        lines = []
        self.compile_block_into(lines, list(body), "    ", in_func=False,
                                in_loop=False, track_last=False)
        src = self.consts + ["def __jit(__ctx):"]
        src.extend(lines if lines else ["    pass"])
        return "\n".join(src) + "\n"

    def _const(self, expr):
        name = f"__k{len(self.consts) + 1}"
        self.consts.append(f"{name} = {expr}")
        return name

    # ---------- loop-invariant read hoisting ----------

    # natives that can rebind arbitrary words or evaluate code built at
    # runtime; a loop body containing them is not hoistable
    _HOIST_ABORT = frozenset(("do", "set"))

    def _note_setword(self, name, nxt):
        """Track what a set-word was last assigned, so loop read hoisting
        only fires for words proven to hold plain (non-callable) values."""
        t = type(nxt)
        if t is Word:
            wn = nxt.name
            plain = (wn not in self.operators and wn != "import"
                     # func/does/function are natives, but a set-word whose
                     # RHS is one of them defines a callable
                     and wn not in ("func", "function", "has", "does")
                     and (wn in self.plain_words or wn in self.natives))
        elif t is GetWord:
            plain = nxt.name in self.plain_words or nxt.name in self.natives
        elif t is LitWord:
            plain = True
        else:
            plain = (isinstance(nxt, (int, float, str, bool, Pair))
                     or t is Block or nxt is NONE)
        if plain:
            self.plain_words.add(name)
            self.callable_words.discard(name)
        else:
            self.plain_words.discard(name)
            self.callable_words.add(name)

    def _scan_hoist_body(self, items, bound, reads):
        """Collect names bound during a loop body (set-words, nested loop
        vars) and every word read, recursively."""
        i = 0
        n = len(items)
        while i < n:
            v = items[i]
            t = type(v)
            if t is SetWord:
                bound.add(v.name)
            elif t is SetPath:
                if v.segments and type(v.segments[0]) is Word:
                    bound.add(v.segments[0].name)
            elif t is Word:
                name = v.name
                if name not in self.operators:
                    reads.append(name)
                    if name in ("repeat", "foreach") and i + 1 < n \
                            and type(items[i + 1]) is Word:
                        bound.add(items[i + 1].name)
                        i += 2
                        continue
            elif t is Block or t is Paren:
                self._scan_hoist_body(list(v), bound, reads)
            i += 1

    def _loop_hoists(self, body, loop_var):
        """Words whose reads can be hoisted out of a loop over `body`.

        Conservative: the body must not call script functions (they can
        rebind globals), must not use do/set, must not assign the word,
        and the word must only ever have been assigned plain values."""
        bound, reads = set(), []
        self._scan_hoist_body(list(body), bound, reads)
        if loop_var:
            bound.add(loop_var)
        for r in reads:
            if r in self.func_defs or r in self._HOIST_ABORT:
                return {}
        out = {}
        for name in dict.fromkeys(reads):
            if name in self.plain_words and name not in bound:
                self.tmp += 1
                out[name] = f"__h{self.tmp}"
        return out

    # ---------- statements ----------

    def compile_block_into(self, lines, items, pad, in_func, in_loop,
                           track_last):
        i = 0
        n = len(items)
        while i < n:
            start = i
            try:
                i = self.compile_stmt(lines, items, i, pad, in_func, in_loop,
                                      track_last)
            except _Unsupported:
                if self._try_path_guard(lines, items, start, pad, in_func,
                                        in_loop, track_last):
                    return
                if self._try_call_guard(lines, items, start, pad, in_func,
                                        in_loop, track_last):
                    return
                rest = self.lit_block(items[start:])
                self._emit(lines, pad, track_last,
                           f"__rt.dob(__ctx, {rest})")
                return
        return

    # ---------- runtime-probed statement guards ----------

    def _next_is_value(self, items, i):
        """Would the token at i be greedily consumed by an opaque
        callable? Mirrors Evaluator._GREEDY_ARG_TYPES."""
        if i >= len(items):
            return False
        v = items[i]
        if isinstance(v, bool):
            return False
        return isinstance(v, (str, int, float, Pair, Paren, GetWord,
                              LitWord))

    def _guard_else(self, lines, items, start, pad, track_last):
        lines.append(f"{pad}else:")
        tail = f"__rt.dob(__ctx, {self.lit_block(items[start:])})"
        lines.append(f"{pad}    " + (f"__last = {tail}" if track_last
                                      else tail))

    def _try_path_guard(self, lines, items, start, pad, in_func, in_loop,
                        track_last):
        """`set-word path ...` / `path ...` where the path's argument
        consumption is decided at runtime (module attributes, gui
        families). The probe value may also head an infix chain
        (`duration: time-mod/perf_counter - start`). If the callable
        wants no arguments everything stays compiled; otherwise the
        whole remainder of the block runs interpreted. Builds the guard
        body before emitting anything so a failure inside falls back to
        the plain dob path cleanly."""
        n = len(items)
        if start + 1 >= n:
            return False
        head, path = items[start], items[start + 1]
        # SetWord only: for `x: path ...` the path is unambiguously the
        # RHS start. A plain word followed by a path (print d/a) is a
        # call whose argument consumption differs - not this guard.
        if type(head) is not SetWord or type(path) is not Path:
            return False
        self.tmp += 1
        tv = f"__v{self.tmp}"
        niv = "True" if self._next_is_value(items, start + 2) else "False"
        inner_pad = pad + "    "
        inner = []
        if type(head) is SetWord:
            # a probe result is never callable (zero-arg callables are
            # invoked by the probe), so the assigned word is plain and
            # later reads - including ones inside this very guard body -
            # skip the consumable-after bail
            self.plain_words.add(head.name)
            self.callable_words.discard(head.name)
        try:
            code, j = self._expr_from(tv, items, start + 2, in_func, in_loop)
            if type(head) is SetWord:
                stmt = f"__rt.s(__ctx, {head.name!r}, {code})"
            else:
                stmt = code
            inner.append(inner_pad + (f"__last = {stmt}" if track_last
                                      else stmt))
            self.compile_block_into(inner, items[j:], inner_pad,
                                    in_func, in_loop, track_last)
        except _Unsupported:
            if type(head) is SetWord:
                self.plain_words.discard(head.name)
            return False
        lines.append(f"{pad}{tv} = __rt.pprobe(__ctx, "
                     f"{self.lit(path)}, {niv})")
        lines.append(f"{pad}if {tv} is not __rt.NEEDS_ARGS:")
        lines.extend(inner)
        self._guard_else(lines, items, start, pad, track_last)
        return True

    def _try_call_guard(self, lines, items, start, pad, in_func, in_loop,
                        track_last):
        """`fn arg` / `set-word fn arg` where fn's arity is unknown at
        compile time (parameter-held functions). arity_ok checks at
        runtime that the interpreter would consume exactly one operand;
        if not, the remainder runs interpreted."""
        n = len(items)
        head = items[start]
        if type(head) is SetWord:
            if start + 1 >= n:
                return False
            callee, arg_start = items[start + 1], start + 2
        elif type(head) is Word and head.name not in self.operators \
                and head.name not in self.natives \
                and head.name not in self.func_defs:
            callee, arg_start = head, start + 1
        else:
            return False
        if type(callee) is not Word or callee.name in self.operators \
                or callee.name in self.natives \
                or callee.name in self.func_defs:
            return False
        if arg_start > n:
            return False
        try:
            acode, j = self.compile_expr(items, arg_start, in_func, in_loop,
                                         in_arg=True)
        except _Unsupported:
            return False
        self.tmp += 1
        tv = f"__v{self.tmp}"
        lines.append(f"{pad}{tv} = __rt.arity_ok(__ctx, "
                     f"{callee.name!r}, 1)")
        lines.append(f"{pad}if {tv}:")
        call = f"__rt.fcall(__ctx, {callee.name!r}, [{acode}])"
        if type(head) is SetWord:
            call = f"__rt.s(__ctx, {head.name!r}, {call})"
        lines.append(f"{pad}    " + (f"__last = {call}" if track_last
                                      else call))
        inner = []
        self.compile_block_into(inner, items[j:], pad + "    ",
                                in_func, in_loop, track_last)
        lines.extend(inner)
        self._guard_else(lines, items, start, pad, track_last)
        return True

    def _emit(self, lines, pad, track_last, expr):
        lines.append(f"{pad}__last = {expr}" if track_last
                     else f"{pad}{expr}")

    def compile_stmt(self, lines, items, i, pad, in_func, in_loop,
                     track_last):
        v = items[i]
        t = type(v)
        if t is SetWord:
            return self.compile_setword(lines, items, i, pad, in_func,
                                        in_loop, track_last)
        if t is SetPath:
            if i + 1 >= len(items):
                raise _Unsupported()
            code, j = self.compile_expr(items, i + 1, in_func, in_loop)
            self._emit(lines, pad, track_last,
                       f"__rt.setpath(__ctx, {self.lit(v)}, {code})")
            return j
        if t is Word:
            name = v.name
            if name in self.operators:
                raise _Unsupported()
            if name == "if":
                return self.compile_if(lines, items, i, pad, in_func,
                                       in_loop, track_last)
            if name == "either":
                return self.compile_either(lines, items, i, pad, in_func,
                                           in_loop, track_last)
            if name == "foreach":
                return self.compile_foreach(lines, items, i, pad, in_func,
                                            in_loop, track_last)
            if name == "repeat":
                return self.compile_repeat(lines, items, i, pad, in_func,
                                           in_loop, track_last)
            if name == "loop":
                return self.compile_loop(lines, items, i, pad, in_func,
                                         in_loop, track_last)
            if name == "while":
                return self.compile_while(lines, items, i, pad, in_func,
                                          in_loop, track_last)
            if name == "break" and in_loop:
                lines.append(f"{pad}raise __rt.BreakSignal()")
                return i + 1
            if name == "return" and in_func:
                if i + 1 >= len(items):
                    raise _Unsupported()
                code, j = self.compile_expr(items, i + 1, in_func, in_loop)
                lines.append(f"{pad}return {code}")
                return j
            code, j = self.compile_expr(items, i, in_func, in_loop)
            self._emit(lines, pad, track_last, code)
            return j
        code, j = self.compile_expr(items, i, in_func, in_loop)
        self._emit(lines, pad, track_last, code)
        return j

    def compile_setword(self, lines, items, i, pad, in_func, in_loop,
                        track_last):
        name = items[i].name
        if i + 1 >= len(items):
            raise _Unsupported()
        nxt = items[i + 1]
        self._note_setword(name, nxt)
        if type(nxt) is Word and nxt.name in ("func", "function", "has") \
                and i + 3 < len(items) \
                and type(items[i + 2]) is Block and type(items[i + 3]) is Block:
            try:
                return self.compile_func_def(
                    lines, items[i + 2], items[i + 3], name, pad, track_last,
                    i + 4)
            except _Unsupported:
                pass
        elif type(nxt) is Word and nxt.name == "does" \
                and i + 2 < len(items) and type(items[i + 2]) is Block:
            try:
                return self.compile_func_def(
                    lines, Block(), items[i + 2], name, pad, track_last,
                    i + 3)
            except _Unsupported:
                pass
        code, j = self.compile_expr(items, i + 1, in_func, in_loop)
        self._emit(lines, pad, track_last,
                   f"__rt.s(__ctx, {name!r}, {code})")
        return j

    def compile_func_def(self, lines, spec, body, name, pad, track_last,
                         next_i):
        params, locals_ = self.func_spec(spec)
        # record before compiling the body so recursion compiles
        self.func_defs[name] = list(params)
        self.tmp += 1
        fname = f"__fn{self.tmp}"
        inner = [f"{pad}    __last = __rt.NONE"]
        self.compile_block_into(inner, list(body), pad + "    ",
                                in_func=True, in_loop=False, track_last=True)
        lines.append(f"{pad}def {fname}(__ctx):")
        lines.extend(inner)
        lines.append(f"{pad}    return __last")
        self._emit(lines, pad, track_last,
                   f"__rt.s(__ctx, {name!r}, "
                   f"__rt.make_func(__ctx, {params!r}, {fname}, {locals_!r}))")
        return next_i

    def func_spec(self, spec):
        params, locals_ = [], []
        in_locals = False
        for item in spec:
            if isinstance(item, str):
                continue
            if isinstance(item, Word):
                if item.name in ("/local", "local"):
                    in_locals = True
                    continue
                if item.name.startswith("/"):
                    continue
                (locals_ if in_locals else params).append(item.name)
            elif isinstance(item, LitWord):
                (locals_ if in_locals else params).append(item.name)
            elif isinstance(item, (Block, Paren)):
                continue
            else:
                raise _Unsupported()
        return params, locals_

    # ---------- control flow ----------

    def _word_before_body_block(self, items, i):
        """A bare word directly followed by the loop's body block.

        The generic expression compiler cannot know that the block is
        the loop body rather than a call argument, so `loop n [...]`
        raised _Unsupported and no loop with a word count ever compiled
        -- every such loop ran through the interpreter via __rt.dob.
        wexpr keeps eval_word's zero-arity-callable semantics for the
        count/series word."""
        if type(items[i]) is Word and items[i].name not in self.operators \
                and i + 1 < len(items) and type(items[i + 1]) is Block:
            return f"__rt.wexpr(__ctx, {items[i].name!r})", i + 1
        raise _Unsupported()

    def _emit_hoists(self, lines, body, loop_var, pad):
        """Emit loop-invariant read hoists; returns (hoist_dict, saved)."""
        hoists = self._loop_hoists(body, loop_var)
        saved = self.hoisted
        if hoists:
            merged = dict(saved)
            merged.update(hoists)
            self.hoisted = merged
            for name, tmp in hoists.items():
                lines.append(f"{pad}{tmp} = __rt.wexpr(__ctx, {name!r})")
        return hoists, saved

    def _body_lines(self, body, pad, in_func, in_loop, track_last):
        inner = []
        self.compile_block_into(inner, list(body), pad, in_func, in_loop,
                                track_last)
        return inner

    def compile_if(self, lines, items, i, pad, in_func, in_loop, track_last):
        if i + 2 >= len(items):
            raise _Unsupported()
        cond, j = self.compile_expr(items, i + 1, in_func, in_loop)
        if j >= len(items):
            raise _Unsupported()
        body = items[j]
        if type(body) is not Block:
            self._emit(lines, pad, track_last,
                       f"__rt.call(__ctx, 'if', [{cond}, "
                       f"__rt.ev(__ctx, {self.lit(body)})])")
            return j + 1
        if track_last:
            lines.append(f"{pad}__last = __rt.NONE")
        lines.append(f"{pad}if __rt.T({cond}):")
        inner = self._body_lines(body, pad + "    ", in_func, in_loop,
                                 track_last)
        lines.extend(inner if inner else [pad + "    pass"])
        return j + 1

    def compile_either(self, lines, items, i, pad, in_func, in_loop,
                       track_last):
        if i + 3 >= len(items):
            raise _Unsupported()
        cond, j = self.compile_expr(items, i + 1, in_func, in_loop)
        if j + 1 >= len(items):
            raise _Unsupported()
        b1, b2 = items[j], items[j + 1]
        if type(b1) is not Block or type(b2) is not Block:
            self._emit(lines, pad, track_last,
                       f"__rt.call(__ctx, 'either', [{cond}, "
                       f"__rt.ev(__ctx, {self.lit(b1)}), "
                       f"__rt.ev(__ctx, {self.lit(b2)})])")
            return j + 2
        if track_last:
            lines.append(f"{pad}__last = __rt.NONE")
        lines.append(f"{pad}if __rt.T({cond}):")
        inner = self._body_lines(b1, pad + "    ", in_func, in_loop,
                                 track_last)
        lines.extend(inner if inner else [pad + "    pass"])
        lines.append(f"{pad}else:")
        inner = self._body_lines(b2, pad + "    ", in_func, in_loop,
                                 track_last)
        lines.extend(inner if inner else [pad + "    pass"])
        return j + 2

    def compile_foreach(self, lines, items, i, pad, in_func, in_loop,
                        track_last):
        if i + 3 >= len(items):
            raise _Unsupported()
        w = items[i + 1]
        if type(w) is not Word or w.name in self.operators:
            raise _Unsupported()
        try:
            series, j = self.compile_expr(items, i + 2, in_func, in_loop)
        except _Unsupported:
            series, j = self._word_before_body_block(items, i + 2)
        if j >= len(items):
            raise _Unsupported()
        body = items[j]
        if type(body) is not Block:
            self._emit(lines, pad, track_last,
                       f"__rt.call(__ctx, 'foreach', [{self.lit(w)}, "
                       f"{series}, __rt.ev(__ctx, {self.lit(body)})])")
            return j + 1
        self.tmp += 1
        it = f"__it{self.tmp}"
        hoists = self._emit_hoists(lines, body, w.name, pad)
        lines.append(f"{pad}for {it} in __rt.items({series}):")
        lines.append(f"{pad}    __rt.s(__ctx, {w.name!r}, {it})")
        if track_last:
            lines.append(f"{pad}    __last = __rt.NONE")
        try:
            inner = self._body_lines(body, pad + "    ", in_func, True,
                                     track_last)
            lines.extend(inner if inner else [pad + "    pass"])
        finally:
            self.hoisted = hoists[1]
        return j + 1

    def compile_repeat(self, lines, items, i, pad, in_func, in_loop,
                       track_last):
        if i + 3 >= len(items):
            raise _Unsupported()
        w = items[i + 1]
        if type(w) is not Word or w.name in self.operators:
            raise _Unsupported()
        try:
            count, j = self.compile_expr(items, i + 2, in_func, in_loop)
        except _Unsupported:
            count, j = self._word_before_body_block(items, i + 2)
        if j >= len(items):
            raise _Unsupported()
        body = items[j]
        if type(body) is not Block:
            self._emit(lines, pad, track_last,
                       f"__rt.call(__ctx, 'repeat', [{self.lit(w)}, "
                       f"{count}, __rt.ev(__ctx, {self.lit(body)})])")
            return j + 1
        self.tmp += 1
        it = f"__it{self.tmp}"
        hoists = self._emit_hoists(lines, body, w.name, pad)
        lines.append(f"{pad}for {it} in range(1, int({count}) + 1):")
        lines.append(f"{pad}    __rt.s(__ctx, {w.name!r}, {it})")
        if track_last:
            lines.append(f"{pad}    __last = __rt.NONE")
        try:
            inner = self._body_lines(body, pad + "    ", in_func, True,
                                     track_last)
            lines.extend(inner if inner else [pad + "    pass"])
        finally:
            self.hoisted = hoists[1]
        return j + 1

    def compile_loop(self, lines, items, i, pad, in_func, in_loop,
                     track_last):
        if i + 2 >= len(items):
            raise _Unsupported()
        try:
            count, j = self.compile_expr(items, i + 1, in_func, in_loop)
        except _Unsupported:
            count, j = self._word_before_body_block(items, i + 1)
        if j >= len(items):
            raise _Unsupported()
        body = items[j]
        if type(body) is not Block:
            self._emit(lines, pad, track_last,
                       f"__rt.call(__ctx, 'loop', [{count}, "
                       f"__rt.ev(__ctx, {self.lit(body)})])")
            return j + 1
        self.tmp += 1
        it = f"__it{self.tmp}"
        hoists = self._emit_hoists(lines, body, None, pad)
        lines.append(f"{pad}for {it} in range(int({count})):")
        if track_last:
            lines.append(f"{pad}    __last = __rt.NONE")
        try:
            inner = self._body_lines(body, pad + "    ", in_func, True,
                                     track_last)
            lines.extend(inner if inner else [pad + "    pass"])
        finally:
            self.hoisted = hoists[1]
        return j + 1

    def compile_while(self, lines, items, i, pad, in_func, in_loop,
                      track_last):
        if i + 2 >= len(items):
            raise _Unsupported()
        cond_blk = items[i + 1]
        if type(cond_blk) is not Block:
            raise _Unsupported()
        try:
            cond, ci = self.compile_expr(list(cond_blk), 0, in_func, in_loop)
            if ci != len(cond_blk):
                raise _Unsupported()
        except _Unsupported:
            cond = f"__rt.dob(__ctx, {self.lit(cond_blk)})"
        body = items[i + 2]
        if type(body) is not Block:
            raise _Unsupported()
        if track_last:
            lines.append(f"{pad}__last = __rt.NONE")
        lines.append(f"{pad}while __rt.T({cond}):")
        inner = self._body_lines(body, pad + "    ", in_func, True,
                                 track_last)
        lines.extend(inner if inner else [pad + "    pass"])
        if track_last:
            lines.append(f"{pad}__last = __rt.NONE")
        return i + 3

    # ---------- expressions ----------

    def compile_expr(self, items, i, in_func, in_loop, in_arg=False):
        code, i = self.compile_operand(items, i, in_func, in_loop,
                                       in_arg=in_arg)
        return self._expr_from(code, items, i, in_func, in_loop)

    def _expr_from(self, code, items, i, in_func, in_loop):
        """Extend a pre-compiled left value with the infix operator chain
        starting at i (shared by compile_expr and the path guard)."""
        while i < len(items):
            v = items[i]
            if type(v) is Word and v.name in self.operators:
                opname = v.name
                rhs, i = self.compile_operand(items, i + 1, in_func, in_loop)
                folded = self._fold(opname, code, rhs)
                code = folded if folded is not None \
                    else f"__rt.op({opname!r}, {code}, {rhs})"
            else:
                break
        return code, i

    def _fold(self, opname, a, b):
        """Fold literal-operator-literal arithmetic at compile time.

        Only plain int/float literals fold (never bools/words/runtime
        values); operators that raise or produce non-numbers are left
        for the runtime."""
        ma = _NUM_RE.match(a)
        mb = _NUM_RE.match(b)
        if ma is None or mb is None:
            return None
        va = int(a) if re.fullmatch(r"[+-]?\d+", a) else float(a)
        vb = int(b) if re.fullmatch(r"[+-]?\d+", b) else float(b)
        try:
            r = _OPERATORS[opname](va, vb)
        except Exception:
            return None
        if isinstance(r, bool) or not isinstance(r, (int, float)):
            return None
        if isinstance(r, float) and (r != r or r in (_INF, -_INF)):
            return None
        return repr(r)

    def _consumable_after(self, items, i):
        """Could the item at i be consumed as a call argument? Conservative:
        anything except a statement boundary counts, which routes every
        user-callable-with-arguments to the interpreter."""
        if i >= len(items):
            return False
        v = items[i]
        t = type(v)
        if t in (SetWord, SetPath):
            return False
        if t is Word and v.name in self.operators:
            return False
        return True

    def compile_operand(self, items, i, in_func, in_loop, in_arg=False):
        if i >= len(items):
            raise _Unsupported()
        v = items[i]
        t = type(v)
        if t is Word:
            name = v.name
            if name in self.operators:
                raise _Unsupported()
            if name == "none":
                return "__rt.NONE", i + 1
            if name == "true":
                return "True", i + 1
            if name == "false":
                return "False", i + 1
            nat = self.natives.get(name)
            if nat is not None:
                args = []
                j = i + 1
                for idx in range(nat.arity):
                    if j >= len(items):
                        raise _Unsupported()
                    if idx in nat.literal:
                        args.append(self.lit(items[j]))
                        j += 1
                    else:
                        acode, j = self.compile_expr(items, j, in_func,
                                                     in_loop, in_arg=True)
                        args.append(acode)
                return f"__rt.call(__ctx, {name!r}, [{', '.join(args)}])", j
            if name in self.func_defs:
                params = self.func_defs[name]
                if not params:
                    # zero arity consumes nothing, whatever follows
                    return f"__rt.fcall(__ctx, {name!r}, [])", i + 1
                args = []
                j = i + 1
                for _ in params:
                    if j >= len(items):
                        raise _Unsupported()
                    acode, j = self.compile_expr(items, j, in_func, in_loop,
                                                 in_arg=True)
                    args.append(acode)
                return f"__rt.fcall(__ctx, {name!r}, [{', '.join(args)}])", j
            if name in self.hoisted:
                # loop-invariant read: resolved once before the loop
                return self.hoisted[name], i + 1
            if name in self.plain_words:
                # proven non-callable: the interpreter would consume
                # nothing after it, whatever follows
                return f"__rt.wexpr(__ctx, {name!r})", i + 1
            if self._consumable_after(items, i + 1) and not in_arg:
                raise _Unsupported()
            return f"__rt.wexpr(__ctx, {name!r})", i + 1
        if t is Path:
            segs = v.segments
            if len(segs) > 1 and all(type(s) is Word for s in segs):
                full = "/".join(s.name for s in segs)
                whole = self.natives.get(full)
                if whole is not None:
                    # refined native with a known static arity (e.g.
                    # switch/default) compiles like a plain native call
                    args = []
                    j = i + 1
                    for idx in range(whole.arity):
                        if j >= len(items):
                            raise _Unsupported()
                        if idx in whole.literal:
                            args.append(self.lit(items[j]))
                            j += 1
                        else:
                            acode, j = self.compile_expr(
                                items, j, in_func, in_loop, in_arg=True)
                            args.append(acode)
                    return (f"__rt.call(__ctx, {full!r}, "
                            f"[{', '.join(args)}])"), j
            if self._consumable_after(items, i + 1):
                raise _Unsupported()
            return f"__rt.pexpr(__ctx, {self._const(self.lit(v))})", i + 1
        if t is GetWord:
            return f"__rt.g(__ctx, {v.name!r})", i + 1
        if t is LitWord:
            return f"__rt.W({v.name!r})", i + 1
        if t is Paren:
            code, ci = self.compile_expr(list(v), 0, in_func, in_loop)
            if ci != len(v):
                raise _Unsupported()
            return f"({code})", i + 1
        if t is SetPath:
            raise _Unsupported()
        if t is Block:
            # hoist: the interpreter evaluates a literal block to the same
            # object every time, so a module constant matches semantics
            # while avoiding per-iteration Block/Word construction
            return self._const(self.lit(v)), i + 1
        if isinstance(v, bool):
            return repr(v), i + 1
        if isinstance(v, (int, float, str)):
            return repr(v), i + 1
        if v is NONE:
            return "__rt.NONE", i + 1
        raise _Unsupported()

    # ---------- raw value literals ----------

    def lit(self, v):
        t = type(v)
        if t is Block:
            return self.lit_block(v)
        if t is Paren:
            return "__rt.PL([" + ", ".join(self.lit(x) for x in v) + "])"
        if t is Word:
            return f"__rt.W({v.name!r})"
        if t is SetWord:
            return f"__rt.SW({v.name!r})"
        if t is GetWord:
            return f"__rt.GW({v.name!r})"
        if t is LitWord:
            return f"__rt.LW({v.name!r})"
        if t is Path:
            segs = ", ".join(self.lit(s) for s in v.segments)
            return f"__rt.PA([{segs}])"
        if t is SetPath:
            segs = ", ".join(self.lit(s) for s in v.segments)
            return f"__rt.SPA([{segs}])"
        if t is Pair:
            return f"__rt.PR({v.x}, {v.y})"
        if isinstance(v, bool):
            return repr(v)
        if isinstance(v, (int, float, str)):
            return repr(v)
        if v is NONE:
            return "__rt.NONE"
        raise _Unsupported()

    def lit_block(self, items):
        return "__rt.BL([" + ", ".join(self.lit(x) for x in items) + "])"


def compile_script(source):
    """Lex + compile reb source; returns (py_source, body_block)."""
    block = lex(source)
    _check_header(block)
    body = Block(list(block[2:]), line=block.line)
    return Compiler().compile_program(body), body


def _check_header(block):
    if len(block) < 2 or not (isinstance(block[0], Word)
                              and block[0].name.lower() == "rebol") \
            or not isinstance(block[1], Block):
        raise RebolError(
            "missing 'Rebol []' dialect header: a reb script must start with "
            "Rebol [...] on its first line")


def cache_path(script):
    return os.path.splitext(script)[0] + ".jit.py"


def _fingerprint(source):
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def load_or_compile(source, script):
    """Return (code_text, body_block, wrote_cache)."""
    fp = _fingerprint(source)
    cpath = cache_path(script)
    if os.path.isfile(cpath):
        try:
            with open(cpath, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = ""
        first = text.split("\n", 1)[0]
        if first == f"# reb-jit v{JIT_VERSION} {fp}":
            block = lex(source)
            return text, Block(list(block[2:]), line=block.line), False
    py_source, body = compile_script(source)
    header = (f"# reb-jit v{JIT_VERSION} {fp}\n"
              f"# generated by reb --jit from "
              f"{os.path.basename(script)} -- do not edit\n")
    out = header + py_source
    try:
        with open(cpath, "w", encoding="utf-8") as f:
            f.write(out)
    except OSError:
        pass
    return out, body, True


def _scan_imports(values, out):
    for idx, v in enumerate(values):
        if isinstance(v, Word) and v.name == "import" and idx + 1 < len(values):
            nxt = values[idx + 1]
            if isinstance(nxt, Word):
                out.add(nxt.name)
            elif isinstance(nxt, str):
                out.add(nxt)
        if isinstance(v, (Block, Paren)):
            _scan_imports(v, out)


def precompile_pylua_imports(body, script_dir):
    """Compile imported .pylua modules to native Python with pyluacompiler.

    reb's `import` loads Python modules; in jit mode a module that only
    exists as PyLua source next to the script is transpiled once via
    pyluacompiler so the import runs as native Python.
    """
    names = set()
    _scan_imports(list(body), names)
    names = sorted(names)
    if not names:
        return
    try:
        import pyluacompiler
    except ImportError:
        return
    for name in names:
        if not name or not name.isidentifier():
            continue
        try:
            if importlib.util.find_spec(name) is not None:
                continue
        except (ImportError, ValueError):
            continue
        src = os.path.join(script_dir, name + ".pylua")
        dst = os.path.join(script_dir, name + ".py")
        if not os.path.isfile(src):
            continue
        try:
            if os.path.isfile(dst) and os.path.getmtime(dst) >= os.path.getmtime(src):
                continue
            pyluacompiler.compile_pylua_to_py(src, dst)
            print(f"[jit] compiled {name}.pylua -> {name}.py")
        except Exception as e:
            print(f"[jit] pylua precompile failed for {name}: {e}",
                  file=sys.stderr)


def run_jit(path):
    """Compile (or load cached) and run a reb script with --jit."""
    from .natives import _bind_script_info, _try_bind_gui, make_global_context
    script = os.path.abspath(path)
    try:
        with open(script, "r", encoding="utf-8-sig") as f:
            source = f.read()
    except OSError as e:
        raise RebolError(f"cannot read script '{path}': {e}")
    try:
        code_text, body, _wrote = load_or_compile(source, script)
    except RebolError:
        raise
    except Exception as e:
        print(f"[jit] compilation failed ({e}); running interpreted",
              file=sys.stderr)
        from .natives import run_file
        return run_file(path)
    ctx = make_global_context()
    _bind_script_info(ctx, script)
    _try_bind_gui(ctx)
    script_dir = os.path.dirname(script)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    precompile_pylua_imports(body, script_dir)
    # one-line self-diagnostic: a script that still runs at interpreter
    # speed usually means the compiled kernels did not engage. dob lines
    # directly inside a guard's ``else:`` are the runtime-probed fallback
    # branches - they are never executed when the probe succeeds, so they
    # are reported separately from unconditional interpreter fallbacks.
    code_lines = code_text.splitlines()
    guarded = sum(1 for i, ln in enumerate(code_lines)
                  if "__rt.dob(" in ln
                  and i > 0 and code_lines[i - 1].strip() == "else:")
    real_dob = code_text.count("__rt.dob(") - guarded
    diag = (f"[jit] {os.path.basename(script)}: "
            f"{code_text.count('for __it')} native loop(s)")
    if guarded:
        diag += f", {real_dob} interpreter fallback(s), " \
                f"{guarded} guarded fallback branch(es)"
    else:
        diag += f", {real_dob} interpreter fallback(s)"
    print(diag, file=sys.stderr)
    code = compile(code_text, script + " (jit)", "exec")
    env = {"__builtins__": builtins, "__rt": _rt}
    exec(code, env)
    env["__jit"](ctx)
    return ctx
