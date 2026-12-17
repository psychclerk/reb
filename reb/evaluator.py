"""Evaluator for the reb dialect.

Implements Rebol-style `do` semantics: words resolve to values, callables
consume arguments from the stream, operators are infix with left
associativity and no precedence (use parens for grouping), blocks are
first-class unevaluated data, parens evaluate immediately.

Python interop: `import` returns real Python modules, paths reach into
Python objects (`math/sqrt 16`), and any Python callable can be applied
with Rebol call syntax.
"""
import importlib
import inspect
import re

from .values import (
    NONE, Block, BreakSignal, GetWord, LitWord, Pair, Paren, Path, RebolError,
    ReturnSignal, RebolFunction, SetPath, SetWord, Word, form_value, mold_value,
    truthy,
)


def _add(a, b):
    if isinstance(a, str) or isinstance(b, str):
        return form_value(a) + form_value(b)
    if isinstance(a, Block) and isinstance(b, Block):
        return Block(list(a) + list(b))
    return a + b


_OPERATORS = {
    "+": _add,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "/": lambda a, b: a / b,
    "//": lambda a, b: a // b,
    "%": lambda a, b: a % b,
    "mod": lambda a, b: a % b,
    "**": lambda a, b: a ** b,
    "=": lambda a, b: a == b,
    "<>": lambda a, b: a != b,
    "<": lambda a, b: a < b,
    ">": lambda a, b: a > b,
    "<=": lambda a, b: a <= b,
    ">=": lambda a, b: a >= b,
    "and": lambda a, b: a and b,
    "or": lambda a, b: a or b,
    "min": lambda a, b: min(a, b),
    "max": lambda a, b: max(a, b),
}


class GuiFamily:
    """Path-style access to gui helper functions: statusbar/set-text,
    editor/set-theme, table/rows, layout/vertical ... resolve to
    statusbar_set_text, editor_set_theme, ... Calling the family word
    itself invokes the base function when one exists (editor, table,
    window, ...). Verb segments may be written with hyphens, underscores
    or run together (set-text, set_text, settext)."""
    __slots__ = ("gui", "family")

    def __init__(self, gui, family):
        self.gui = gui
        self.family = family

    def __call__(self, *args, **kwargs):
        fn = getattr(self.gui, self.family, None)
        if not callable(fn):
            raise RebolError(
                f"'{self.family}' has no gui function to call; "
                f"use '{self.family}/<verb>' (e.g. {self.family}/set-text)")
        return fn(*args, **kwargs)

    def __getattr__(self, name):
        gui = object.__getattribute__(self, "gui")
        family = object.__getattribute__(self, "family")
        prefix = family + "_"
        want = re.sub(r"[-_]", "", name).lower()
        for attr in dir(gui):
            if attr.startswith(prefix):
                stem = attr[len(prefix):]
                if stem.replace("_", "").lower() == want \
                        and callable(getattr(gui, attr, None)):
                    return getattr(gui, attr)
        direct = getattr(gui, prefix + name, None)
        if callable(direct):
            return direct
        raise AttributeError(
            f"gui family '{family}' has no verb '{name}'")


class Context:
    __slots__ = ("vars", "parent", "_eval")

    def __init__(self, parent=None):
        self.vars = {}
        self.parent = parent
        self._eval = None

    @property
    def eval_ref(self):
        ctx = self
        while ctx is not None:
            if ctx._eval is not None:
                return ctx._eval
            ctx = ctx.parent
        return None

    @eval_ref.setter
    def eval_ref(self, value):
        self._eval = value

    def get(self, name, line=0):
        ctx = self
        while ctx is not None:
            if name in ctx.vars:
                return ctx.vars[name]
            gui = ctx.vars.get("gui")
            if gui is not None and not isinstance(gui, Native) and hasattr(gui, name):
                # word fallback into the bound gui module (pylua_gui), so
                # entry_get, table_rows, label_text, ... work as plain words;
                # family words (statusbar, editor, table, ...) become path
                # objects: statusbar/set-text, editor/set-theme, table/rows
                if "_" not in name and callable(getattr(gui, name, None)):
                    return GuiFamily(gui, name)
                return getattr(gui, name)
            ctx = ctx.parent
        raise RebolError(f"{name} has no value", line)

    def has(self, name):
        ctx = self
        while ctx is not None:
            if name in ctx.vars:
                return True
            ctx = ctx.parent
        return False

    def set(self, name, value):
        ctx = self
        while ctx is not None:
            if name in ctx.vars:
                ctx.vars[name] = value
                return value
            if ctx.parent is None:
                ctx.vars[name] = value
                return value
            ctx = ctx.parent

    def define(self, name, value):
        self.vars[name] = value
        return value

    def exports(self):
        return {k: v for k, v in self.vars.items() if not k.startswith("__")}


class Native:
    __slots__ = ("name", "arity", "fn", "literal")

    def __init__(self, name, arity, fn, literal=None):
        self.name = name
        self.arity = arity
        self.fn = fn
        self.literal = literal or set()

    def __repr__(self):
        return f"!{self.name}"

    def __call__(self, ctx, args):
        return self.fn(ctx, args)


class Evaluator:
    def __init__(self):
        self.operators = dict(_OPERATORS)

    # ---------- core do loop ----------

    def do_block(self, block, ctx):
        last = NONE
        i = 0
        n = len(block)
        while i < n:
            v = block[i]
            t = type(v)
            if t is SetWord:
                val, i = self.eval_operand(block, i + 1, ctx)
                val, i = self.maybe_infix(val, block, i, ctx)
                ctx.set(v.name, val)
                last = val
            elif t is SetPath:
                val, i = self.eval_operand(block, i + 1, ctx)
                val, i = self.maybe_infix(val, block, i, ctx)
                self.assign_path(v, val, ctx)
                last = val
            elif t is GetWord:
                last = ctx.get(v.name, v.line)
                i += 1
                last, i = self.maybe_infix(last, block, i, ctx)
            elif t is LitWord:
                last = Word(v.name, v.line)
                i += 1
                last, i = self.maybe_infix(last, block, i, ctx)
            elif t is Word:
                if v.name in self.operators:
                    if i == 0:
                        raise RebolError(f"operator {v.name} needs a left value", v.line)
                    rhs, i = self.eval_operand(block, i + 1, ctx)
                    last = self.operators[v.name](last, rhs)
                else:
                    last, i = self.eval_word(v, block, i, ctx)
                    last, i = self.maybe_infix(last, block, i, ctx)
            elif t is Path:
                last, i = self.eval_path(v, block, i, ctx)
                last, i = self.maybe_infix(last, block, i, ctx)
            elif t is Paren:
                last = self.do_block(v, ctx)
                i += 1
                last, i = self.maybe_infix(last, block, i, ctx)
            elif t is Block:
                last = v
                i += 1
            else:
                last = v
                i += 1
                last, i = self.maybe_infix(last, block, i, ctx)
        return last

    def assign_path(self, path, value, ctx):
        if not path.segments:
            raise RebolError("empty set-path", path.line)
        tail = path.segments[-1]
        base = self._resolve_segments(path.segments[:-1], ctx, path)
        if isinstance(tail, int):
            if isinstance(base, (Block, list)):
                try:
                    base[tail - 1] = value
                    return value
                except IndexError:
                    raise RebolError(
                        f"path {path}: index {tail} out of range", path.line)
            raise RebolError(
                f"cannot set index {tail} on {type(base).__name__}", path.line)
        if not isinstance(tail, Word):
            raise RebolError("set-path must end with a word", path.line)
        from . import vid as _vid
        if _vid.face_setattr(base, tail.name, value):
            return value
        if isinstance(base, dict):
            base[tail.name] = value
            return value
        try:
            setattr(base, tail.name, value)
        except Exception:
            raise RebolError(
                f"cannot set '{tail.name}' on path value", path.line)
        return value

    def maybe_infix(self, val, block, i, ctx):
        n = len(block)
        while i < n:
            v = block[i]
            if type(v) is Word and v.name in self.operators:
                rhs, i2 = self.eval_operand(block, i + 1, ctx)
                val = self.operators[v.name](val, rhs)
                i = i2
            else:
                break
        return val, i

    def eval_operand(self, block, i, ctx):
        if i >= len(block):
            raise RebolError("unexpected end of block: missing value", getattr(block, "line", 0))
        v = block[i]
        t = type(v)
        if t is Word:
            return self.eval_word(v, block, i, ctx)
        if t is Path:
            return self.eval_path(v, block, i, ctx)
        if t is SetPath:
            raise RebolError("set-path used where a value is expected", getattr(v, "line", 0))
        if t is Paren:
            return self.do_block(v, ctx), i + 1
        if t is Block:
            return v, i + 1
        if t is GetWord:
            return ctx.get(v.name, v.line), i + 1
        if t is LitWord:
            return Word(v.name, v.line), i + 1
        return v, i + 1

    def eval_word(self, word, block, i, ctx):
        value = ctx.get(word.name, word.line)
        if isinstance(value, (Native, RebolFunction)):
            return self.call_rebol_value(value, block, i + 1, ctx, word)
        if callable(value):
            args, i2 = self.collect_py_args(value, block, i + 1, ctx)
            try:
                return value(*args), i2
            except RebolError:
                raise
            except Exception as e:
                raise RebolError(f"{word.name}: {e}", word.line)
        return value, i + 1

    def eval_path(self, path, block, i, ctx):
        obj = self._resolve_segments(path.segments, ctx, path)
        if isinstance(obj, (Native, RebolFunction)):
            return self.call_rebol_value(obj, block, i + 1, ctx, path)
        if callable(obj):
            args, i2 = self.collect_py_args(obj, block, i + 1, ctx)
            try:
                return obj(*args), i2
            except RebolError:
                raise
            except Exception as e:
                raise RebolError(f"{path}: {e}", path.line)
        return obj, i + 1

    def _resolve_segments(self, segments, ctx, path):
        head = segments[0]
        obj = ctx.get(head.name, path.line)
        if isinstance(obj, Native):
            if len(segments) > 1 and all(isinstance(s, Word) for s in segments[1:]):
                from .natives import _NATIVES_BY_NAME, resolve_refinement
                full = "/".join([head.name] + [s.name for s in segments[1:]])
                whole = _NATIVES_BY_NAME.get(full)
                if whole is not None:
                    return whole
                refined = resolve_refinement(obj, tuple(s.name for s in segments[1:]))
                if refined is not None:
                    return refined
            if obj.arity == 0 and len(segments) > 1:
                obj = obj.fn(ctx, [])
        for seg in segments[1:]:
            obj = self._path_step(obj, seg, path)
        return obj

    def _path_step(self, obj, seg, path):
        if isinstance(seg, int):
            try:
                return obj[seg - 1]
            except Exception:
                raise RebolError(f"path {path}: index {seg} out of range", path.line)
        name = seg.name
        from . import vid as _vid
        face_val = _vid.face_getattr(obj, name)
        if face_val is not _vid.MISSING:
            return face_val
        if isinstance(obj, dict):
            if name in obj:
                return obj[name]
            raise RebolError(f"path {path}: no key '{name}'", path.line)
        if isinstance(obj, (Block, list, str)):
            attr = {"first": 0, "second": 1, "third": 2, "last": -1}.get(name)
            if attr is not None:
                try:
                    return obj[attr]
                except IndexError:
                    raise RebolError(f"path {path}: index out of range", path.line)
        if not hasattr(obj, name):
            # gui objects expose Python CamelCase methods; allow the
            # Rebol-style lowercase word (w/destroy -> frame.Destroy)
            if name and name[0].isalpha() and name.islower():
                camel = name[0].upper() + name[1:]
                if hasattr(obj, camel):
                    return getattr(obj, camel)
            raise RebolError(f"path {path}: '{type(obj).__name__}' has no attribute '{name}'", path.line)
        return getattr(obj, name)

    _GREEDY_ARG_TYPES = (str, int, float, Pair, Paren, GetWord, LitWord)

    def collect_py_args(self, fn, block, i, ctx):
        required = 0
        has_var = False
        has_optional = False
        target = fn
        if isinstance(fn, GuiFamily):
            base = getattr(fn.gui, fn.family, None)
            if callable(base):
                target = base
        try:
            sig = inspect.signature(target)
        except (TypeError, ValueError):
            sig = None
        if sig is None:
            # opaque callable (C extension, e.g. sqlite3.Connection.execute):
            # greedily consume explicit values/parens, stop at words
            args = []
            while i < len(block) and isinstance(block[i], self._GREEDY_ARG_TYPES) \
                    and not isinstance(block[i], bool):
                val, i = self.eval_operand(block, i, ctx)
                val, i = self.maybe_infix(val, block, i, ctx)
                args.append(val)
            return args, i
        if sig is not None:
            for p in sig.parameters.values():
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
                    if p.default is inspect.Parameter.empty:
                        required += 1
                    else:
                        has_optional = True
                elif p.kind is inspect.Parameter.VAR_POSITIONAL:
                    has_var = True
        args = []
        for _ in range(required):
            val, i = self.eval_operand(block, i, ctx)
            val, i = self.maybe_infix(val, block, i, ctx)
            args.append(val)
        if i < len(block):
            nxt = block[i]
            if has_var:
                # *args callables consume values; a word that resolves to a
                # callable is treated as the next statement's call, other
                # resolving words are arguments (label_text status "hint")
                while i < len(block):
                    nxt = block[i]
                    t = type(nxt)
                    if t in (SetWord, SetPath, Block):
                        break
                    if t is Path:
                        # a get-path headed by a callable word starts the
                        # next statement's call, not an argument here
                        # (window/fit w window/show w must not evaluate
                        # window/show as window_fit's second argument)
                        try:
                            head_val = ctx.get(nxt.segments[0].name, nxt.line)
                        except RebolError:
                            head_val = None
                        if head_val is not None and callable(head_val) \
                                and not isinstance(head_val, (Block, list)):
                            break
                    if t in (Word, GetWord):
                        try:
                            resolved = ctx.get(nxt.name, nxt.line)
                        except RebolError:
                            resolved = None
                        if resolved is not None and callable(resolved) \
                                and not isinstance(resolved, (Block, list)):
                            break
                        args.append(resolved if resolved is not None else nxt)
                        i += 1
                        continue
                    val, i = self.eval_operand(block, i, ctx)
                    val, i = self.maybe_infix(val, block, i, ctx)
                    args.append(val)
            elif has_optional:
                # explicit values (parens, literals) bind to the optional
                # positional parameters in order, e.g.
                # conn/execute "..." (reduce [x]) or window "T" 360 220
                n_opt = sum(
                    1 for p in sig.parameters.values()
                    if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                                  inspect.Parameter.POSITIONAL_OR_KEYWORD)
                    and p.default is not inspect.Parameter.empty)
                while len(args) < required + n_opt and i < len(block):
                    nxt = block[i]
                    t = type(nxt)
                    if t is Paren or t in (str, int, float, Pair):
                        val, i = self.eval_operand(block, i, ctx)
                        val, i = self.maybe_infix(val, block, i, ctx)
                        args.append(val)
                    elif t in (Word, GetWord):
                        # a word that resolves to a plain value binds to the
                        # next optional parameter; a callable word belongs to
                        # the following statement
                        try:
                            resolved = ctx.get(nxt.name, nxt.line)
                        except RebolError:
                            break
                        if resolved is None or (callable(resolved)
                                                and not isinstance(resolved, (Block, list))):
                            break
                        args.append(resolved)
                        i += 1
                    else:
                        break
            elif required == 0:
                takes_operand = type(nxt) is not Word and type(nxt) is not SetWord \
                    and type(nxt) is not SetPath
                if takes_operand:
                    val, i = self.eval_operand(block, i, ctx)
                    val, i = self.maybe_infix(val, block, i, ctx)
                    args.append(val)
        return args, i

    def call_rebol_value(self, value, block, i, ctx, site):
        if isinstance(value, Native):
            arity = value.arity
        else:
            arity = len(value.params)
        args = []
        for arg_index in range(arity):
            if i >= len(block):
                raise RebolError(f"{site}: missing argument for {value}", getattr(site, "line", 0))
            if arg_index in getattr(value, "literal", ()):
                args.append(block[i])
                i += 1
                continue
            arg, i = self.eval_operand(block, i, ctx)
            arg, i = self.maybe_infix(arg, block, i, ctx)
            args.append(arg)
        return self.call_value(value, args, ctx), i

    def call_value(self, value, args, ctx):
        if isinstance(value, Native):
            return value.fn(ctx, args)
        if isinstance(value, RebolFunction):
            local = Context(parent=value.ctx)
            for name, arg in zip(value.params, args):
                local.define(name, arg)
            for name in value.locals:
                local.define(name, NONE)
            try:
                return self.do_block(value.body, local)
            except ReturnSignal as r:
                return r.value
        raise RebolError(f"value is not callable: {mold_value(value)}")


def make_function(name, spec, body, closure_ctx):
    params = []
    locals_ = []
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
            if in_locals:
                locals_.append(item.name)
            else:
                params.append(item.name)
        elif isinstance(item, LitWord):
            (locals_ if in_locals else params).append(item.name)
        elif isinstance(item, (Block, Paren)):
            continue
        else:
            raise RebolError(f"func spec: unsupported item {mold_value(item)}")
    return RebolFunction(name=name, params=params, locals=locals_, body=body, ctx=closure_ctx)
