"""Runtime helpers for JIT-compiled reb scripts.

reb/compiler.py emits plain Python that drives the reb runtime through
this module. Word reads/writes keep Context semantics (chained lookup,
set-walks-to-owner), operators reuse the evaluator's operator table, and
anything the static compiler cannot express falls back to `dob`, which
runs the remaining raw items through the normal interpreter.
"""
import inspect
import keyword

from .evaluator import Context, GuiFamily, Native, _OPERATORS, make_function
from .values import (
    NONE, Block, BreakSignal, GetWord, LitWord, Pair, Paren, Path, RebolError,
    ReturnSignal, RebolFunction, SetPath, SetWord, Word, truthy,
)


def g(ctx, name, line=0):
    return ctx.get(name, line)


def s(ctx, name, value):
    return ctx.set(name, value)


def T(v):
    return truthy(v)


def op(name, a, b):
    return _OPERATORS[name](a, b)


def BL(items=()):
    return Block(list(items))


def PL(items=()):
    return Paren(list(items))


def W(name, line=0):
    return Word(name, line)


def SW(name, line=0):
    return SetWord(name, line)


def GW(name, line=0):
    return GetWord(name, line)


def LW(name, line=0):
    return LitWord(name, line)


def PA(segments, line=0):
    return Path(list(segments), line)


def SPA(segments, line=0):
    return SetPath(list(segments), line)


def PR(x, y, line=0):
    return Pair(x, y, line)


def dob(ctx, block):
    """Run raw reb items through the normal interpreter."""
    return ctx.eval_ref.do_block(block, ctx)


class _NeedsArgs:
    """Sentinel: the callable needs different arguments than compiled."""

    def __repr__(self):
        return "!NEEDS-ARGS"


NEEDS_ARGS = _NeedsArgs()


def pprobe(ctx, path, next_is_value):
    """Evaluate a path statement whose argument consumption is unknown.

    Mirrors eval_path + collect_py_args: callables with a zero-parameter
    signature consume nothing whatever follows; opaque callables consume
    only explicit-value tokens (next_is_value reports whether one
    follows); anything else needs arguments the compiled code did not
    supply. Returns the value, or NEEDS_ARGS when the caller must hand
    the remaining block to the interpreter."""
    ev = ctx.eval_ref
    obj = ev._resolve_segments(path.segments, ctx, path)
    if isinstance(obj, GuiFamily):
        base = getattr(obj.gui, obj.family, None)
        if callable(base):
            obj = base
    if isinstance(obj, Native):
        if obj.arity == 0:
            return obj.fn(ctx, [])
        return NEEDS_ARGS
    if isinstance(obj, RebolFunction):
        if not obj.params:
            return ev.call_value(obj, [], ctx)
        return NEEDS_ARGS
    if isinstance(obj, _RebClosure):
        if not obj._params:
            return obj()
        return NEEDS_ARGS
    if callable(obj):
        try:
            sig = inspect.signature(obj)
        except (TypeError, ValueError):
            sig = None
        if sig is None:
            # opaque: consumes only explicit values, never plain words
            if next_is_value:
                return NEEDS_ARGS
            return obj()
        if len(sig.parameters) == 0:
            return obj()
        return NEEDS_ARGS
    return obj


def arity_ok(ctx, name, k, line=0):
    """Would the interpreter make `name` consume exactly k operands?

    Pure check, no side effects. True only for callables whose
    signature forces exactly k positional arguments (no optionals, no
    *args, no literal slots) - everything else lets the caller fall
    back to the interpreter."""
    value = ctx.get(name, line)
    if isinstance(value, GuiFamily):
        base = getattr(value.gui, value.family, None)
        if callable(base):
            value = base
    if isinstance(value, Native):
        return value.arity == k and not value.literal
    if isinstance(value, RebolFunction):
        return len(value.params) == k
    if isinstance(value, _RebClosure):
        return len(value._params) == k
    if callable(value):
        try:
            sig = inspect.signature(value)
        except (TypeError, ValueError):
            return False
        params = list(sig.parameters.values())
        if len(params) != k:
            return False
        for p in params:
            if p.kind not in (inspect.Parameter.POSITIONAL_ONLY,
                              inspect.Parameter.POSITIONAL_OR_KEYWORD):
                return False
            if p.default is not inspect.Parameter.empty:
                return False
        return True
    return k == 0


def ev(ctx, v):
    """Evaluate one raw item the way eval_operand would at end of stream."""
    return ctx.eval_ref.do_block(Block([v]), ctx)


def call(ctx, name, args, line=0):
    """Call a word with pre-compiled argument values (static arity)."""
    value = ctx.get(name, line)
    if isinstance(value, Native):
        # fast path: skip call_value's re-dispatch on the hot loop route
        return value.fn(ctx, args)
    if isinstance(value, RebolFunction):
        return ctx.eval_ref.call_value(value, args, ctx)
    try:
        return value(*args)
    except RebolError:
        raise
    except Exception as e:
        raise RebolError(f"{name}: {e}", line)


def fcall(ctx, name, args, line=0):
    """Call a script-defined function (or whatever the word now holds)."""
    value = ctx.get(name, line)
    if isinstance(value, _RebClosure):
        return value(*args)
    return ctx.eval_ref.call_value(value, args, ctx)


def wexpr(ctx, name, line=0):
    """Evaluate a word as an expression with nothing consumable after it."""
    ev_ref = ctx.eval_ref
    value = ctx.get(name, line)
    if type(value) in (int, float, str):
        # fast path: plain values dominate reads inside hot loops
        return value
    if isinstance(value, _RebClosure):
        # zero-arg callable semantics: collect_py_args on an empty block
        # binds nothing, and _RebClosure.__call__ is lenient - so a bare
        # word read of a compiled function is just value()
        return value()
    if isinstance(value, Native):
        if value.arity > 0:
            raise RebolError(f"{name}: missing argument for {value}", line)
        return value.fn(ctx, [])
    if isinstance(value, RebolFunction):
        if value.params:
            raise RebolError(f"{name}: missing argument for {value}", line)
        return ev_ref.call_value(value, [], ctx)
    if callable(value):
        args, _i = ev_ref.collect_py_args(value, Block(), 0, ctx)
        try:
            return value(*args)
        except RebolError:
            raise
        except Exception as e:
            raise RebolError(f"{name}: {e}", line)
    return value


def pexpr(ctx, path, line=0):
    """Evaluate a path as an expression with nothing consumable after it."""
    ev_ref = ctx.eval_ref
    obj = ev_ref._resolve_segments(path.segments, ctx, path)
    if isinstance(obj, _RebClosure):
        return obj()
    if isinstance(obj, Native):
        if obj.arity > 0:
            raise RebolError(f"{path}: missing argument for {obj}", path.line)
        return obj.fn(ctx, [])
    if isinstance(obj, RebolFunction):
        if obj.params:
            raise RebolError(f"{path}: missing argument for {path}", path.line)
        return ev_ref.call_value(obj, [], ctx)
    if callable(obj):
        args, _i = ev_ref.collect_py_args(obj, Block(), 0, ctx)
        try:
            return obj(*args)
        except RebolError:
            raise
        except Exception as e:
            raise RebolError(f"{path}: {e}", path.line)
    return obj


def setpath(ctx, path, value):
    ctx.eval_ref.assign_path(path, value, ctx)
    return value


def items(v):
    """Iterate a foreach/repeat series the way the foreach native does."""
    if isinstance(v, (Block, list, tuple)):
        return list(v)
    if isinstance(v, str):
        return list(v)
    return [v]


class _RebClosure:
    """A compiled reb function.

    Call semantics mirror RebolFunction: consuming call sites see an exact
    positional signature (via __signature__), while direct calls (gui
    callbacks) are lenient - missing args bind none, extras are dropped.
    """

    __slots__ = ("_ctx", "_params", "_locals", "_fn", "__signature__")

    def __init__(self, ctx, params, locals_, fn):
        self._ctx = ctx
        self._params = tuple(params)
        self._locals = tuple(locals_)
        self._fn = fn
        self.__signature__ = inspect.Signature(
            parameters=[inspect.Parameter(p, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                        for p in params])

    def __call__(self, *args):
        local = Context(parent=self._ctx)
        v = local.vars
        nargs = len(args)
        for idx, name in enumerate(self._params):
            v[name] = args[idx] if idx < nargs else NONE
        for name in self._locals:
            v[name] = NONE
        try:
            return self._fn(local)
        except ReturnSignal as r:
            return r.value


def _valid_params(params):
    return all(p.isidentifier() and not keyword.iskeyword(p) for p in params)


def make_func(ctx, params, fn, locals_=()):
    """Wrap a compiled Python body into a reb-callable function."""
    if not _valid_params(params):
        def f(*args):
            local = Context(parent=ctx)
            for idx, name in enumerate(params):
                local.define(name, args[idx] if idx < len(args) else NONE)
            for name in locals_:
                local.define(name, NONE)
            try:
                return fn(local)
            except ReturnSignal as r:
                return r.value
        return f
    return _RebClosure(ctx, params, locals_, fn)


def func_rt(ctx, spec, body):
    return make_function("", spec, body, ctx)
