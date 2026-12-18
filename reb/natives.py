"""Global context: native words for the reb dialect."""
import importlib
import os

from .evaluator import (
    Context, Evaluator, GuiFamily, Native, make_function,
)
from .lexer import lex
from .values import (
    NONE, Block, BreakSignal, GetWord, LitWord, Paren, Path, RebolError,
    ReturnSignal, RebolFunction, SetWord, ThrownSignal, Word, form_value,
    mold_value, truthy,
)


_NATIVES_BY_NAME = {}


def _native(name, arity, literal=None):
    def deco(fn):
        native = Native(name, arity, fn, literal=literal)
        _NATIVES_BY_NAME[name] = native
        return native
    return deco


@_native("do", 1)
def _do(ctx, args):
    v = args[0]
    if isinstance(v, Block):
        return ctx.eval_ref.do_block(v, ctx)
    if isinstance(v, Paren):
        return ctx.eval_ref.do_block(v, ctx)
    if isinstance(v, str):
        from .lexer import lex
        return ctx.eval_ref.do_block(lex(v), ctx)
    if isinstance(v, RebolFunction):
        return ctx.eval_ref.call_value(v, [], ctx)
    if isinstance(v, Word):
        return ctx.get(v.name)
    return v


@_native("reduce", 1)
def _reduce(ctx, args):
    b = args[0]
    if not isinstance(b, Block):
        return b
    ev = ctx.eval_ref
    out = Block(line=b.line)
    i = 0
    while i < len(b):
        val, i = ev.eval_operand(b, i, ctx)
        val, i = ev.maybe_infix(val, b, i, ctx)
        out.append(val)
    return out


@_native("compose", 1)
def _compose(ctx, args):
    ev = ctx.eval_ref

    def compose_block(b):
        out = Block(line=b.line)
        for v in b:
            if isinstance(v, Paren):
                out.append(ev.do_block(v, ctx))
            else:
                out.append(v)
        return out

    return compose_block(args[0]) if isinstance(args[0], Block) else args[0]


@_native("if", 2)
def _if(ctx, args):
    cond, body = args
    if truthy(cond) and isinstance(body, Block):
        return ctx.eval_ref.do_block(body, ctx)
    return NONE


@_native("either", 3)
def _either(ctx, args):
    cond, b1, b2 = args
    branch = b1 if truthy(cond) else b2
    if isinstance(branch, Block):
        return ctx.eval_ref.do_block(branch, ctx)
    return branch


@_native("all", 1)
def _all(ctx, args):
    b = args[0]
    if not isinstance(b, Block):
        return b
    ev = ctx.eval_ref
    last = NONE
    i = 0
    while i < len(b):
        val, i = ev.eval_operand(b, i, ctx)
        val, i = ev.maybe_infix(val, b, i, ctx)
        if not truthy(val):
            return NONE
        last = val
    return last


@_native("any", 1)
def _any(ctx, args):
    b = args[0]
    if not isinstance(b, Block):
        return b
    ev = ctx.eval_ref
    i = 0
    while i < len(b):
        val, i = ev.eval_operand(b, i, ctx)
        val, i = ev.maybe_infix(val, b, i, ctx)
        if truthy(val):
            return val
    return NONE


@_native("foreach", 3, literal={0})
def _foreach(ctx, args):
    word, series, body = args
    name = word.name if isinstance(word, Word) else str(word)
    items = list(series) if isinstance(series, (Block, list, tuple)) else (
        list(series) if isinstance(series, str) else [series])
    last = NONE
    for item in items:
        ctx.set(name, item)
        if isinstance(body, Block):
            try:
                last = ctx.eval_ref.do_block(body, ctx)
            except BreakSignal:
                break
    return last


@_native("repeat", 3, literal={0})
def _repeat(ctx, args):
    word, count, body = args
    name = word.name if isinstance(word, Word) else str(word)
    last = NONE
    for i in range(1, int(count) + 1):
        ctx.set(name, i)
        if isinstance(body, Block):
            try:
                last = ctx.eval_ref.do_block(body, ctx)
            except BreakSignal:
                break
    return last


@_native("loop", 2)
def _loop(ctx, args):
    count, body = args
    last = NONE
    for _ in range(int(count)):
        if isinstance(body, Block):
            try:
                last = ctx.eval_ref.do_block(body, ctx)
            except BreakSignal:
                break
    return last


@_native("while", 2)
def _while(ctx, args):
    cond_block, body = args
    ev = ctx.eval_ref
    while truthy(ev.do_block(cond_block, ctx)):
        try:
            ev.do_block(body, ctx)
        except BreakSignal:
            break
    return NONE


@_native("until", 1)
def _until(ctx, args):
    body = args[0]
    ev = ctx.eval_ref
    while True:
        try:
            if truthy(ev.do_block(body, ctx)):
                return NONE
        except BreakSignal:
            return NONE


@_native("forever", 1)
def _forever(ctx, args):
    ev = ctx.eval_ref
    while True:
        try:
            ev.do_block(args[0], ctx)
        except BreakSignal:
            break
    return NONE


@_native("break", 0)
def _break(ctx, args):
    raise BreakSignal()


@_native("return", 1)
def _return(ctx, args):
    raise ReturnSignal(args[0] if args else NONE)


@_native("set", 2, literal={0})
def _set(ctx, args):
    word, value = args
    name = word.name if isinstance(word, Word) else str(word)
    return ctx.set(name, value)


@_native("get", 1, literal={0})
def _get(ctx, args):
    word = args[0]
    name = word.name if isinstance(word, Word) else str(word)
    return ctx.get(name)


@_native("func", 2)
def _func(ctx, args):
    spec, body = args
    return make_function("", spec, body, ctx)


@_native("does", 1)
def _does(ctx, args):
    return make_function("", Block(), args[0], ctx)


@_native("has", 2)
def _has(ctx, args):
    spec, body = args
    return make_function("", spec, body, ctx)


@_native("function", 2)
def _function(ctx, args):
    spec, body = args
    return make_function("", spec, body, ctx)


@_native("print", 1)
def _print(ctx, args):
    print(form_value(args[0]))
    return NONE


@_native("prin", 1)
def _prin(ctx, args):
    print(form_value(args[0]), end="")
    return NONE


@_native("probe", 1)
def _probe(ctx, args):
    print(mold_value(args[0]))
    return args[0]


@_native("comment", 1)
def _comment(ctx, args):
    return NONE


@_native("form", 1)
def _form(ctx, args):
    return form_value(args[0])


@_native("mold", 1)
def _mold(ctx, args):
    return mold_value(args[0])


@_native("join", 2)
def _join(ctx, args):
    return form_value(args[0]) + form_value(args[1])


@_native("rejoin", 1)
def _rejoin(ctx, args):
    b = args[0]
    if type(b) is Block:
        # fast path for blocks of plain values and words (no paths, parens
        # or infix operators): resolve words directly instead of running
        # the interpreter per element - hot loops rejoin constantly
        ops = ctx.eval_ref.operators
        fast = True
        for v in b:
            t = type(v)
            if t is Word:
                if v.name in ops:
                    fast = False
                    break
            elif t is Path or t is Paren:
                fast = False
                break
        if fast:
            from .jitrt import wexpr
            return "".join(
                form_value(wexpr(ctx, v.name, getattr(v, "line", 0)))
                if type(v) is Word
                else form_value(ctx.get(v.name, getattr(v, "line", 0)))
                if type(v) is GetWord else form_value(v)
                for v in b)
        ev = ctx.eval_ref
        out = []
        i = 0
        while i < len(b):
            v = b[i]
            if isinstance(v, (Word, Path, GetWord, Paren)):
                val, i = ev.eval_operand(b, i, ctx)
                val, i = ev.maybe_infix(val, b, i, ctx)
                out.append(val)
            else:
                out.append(v)
                i += 1
        return "".join(form_value(v) for v in out)
    return form_value(b)


@_native("length?", 1)
def _length(ctx, args):
    v = args[0]
    if isinstance(v, (Block, list, tuple, str, dict)):
        return len(v)
    raise RebolError("length? expects a series")


@_native("empty?", 1)
def _empty(ctx, args):
    v = args[0]
    return len(v) == 0 if isinstance(v, (Block, list, tuple, str, dict)) else v is NONE


@_native("first", 1)
def _first(ctx, args):
    return args[0][0]


@_native("second", 1)
def _second(ctx, args):
    return args[0][1]


@_native("third", 1)
def _third(ctx, args):
    return args[0][2]


@_native("last", 1)
def _last(ctx, args):
    return args[0][-1]


@_native("pick", 2)
def _pick(ctx, args):
    series, idx = args
    try:
        return series[int(idx) - 1]
    except Exception:
        return NONE


@_native("append", 2)
def _append(ctx, args):
    series, value = args
    if isinstance(series, (Block, list)):
        if isinstance(value, (Block, list)):
            series.extend(value)
        else:
            series.append(value)
        return series
    if isinstance(series, str):
        return series + form_value(value)
    raise RebolError("append expects a series")


@_native("put", 2)
def _put(ctx, args):
    """Append a single value to a series, even when the value is a block."""
    series, value = args
    if isinstance(series, (Block, list)):
        series.append(value)
        return series
    raise RebolError("put expects a series")


@_native("insert", 2)
def _insert(ctx, args):
    series, value = args
    if isinstance(series, (Block, list)):
        items = list(value) if isinstance(value, (Block, list)) else [value]
        for offset, item in enumerate(items):
            series.insert(offset, item)
        return series
    if isinstance(series, str):
        return form_value(value) + series
    raise RebolError("insert expects a series")


@_native("copy", 1)
def _copy(ctx, args):
    v = args[0]
    if isinstance(v, Block):
        return Block(list(v), line=v.line)
    if isinstance(v, list):
        return list(v)
    if isinstance(v, str):
        return str(v)
    return v


@_native("none?", 1)
def _none_q(ctx, args):
    return args[0] is NONE or args[0] is None


@_native("not", 1)
def _not(ctx, args):
    return not truthy(args[0])


@_native("to-string", 1)
def _to_string(ctx, args):
    return form_value(args[0])


@_native("to-integer", 1)
def _to_integer(ctx, args):
    return int(args[0])


@_native("to-decimal", 1)
def _to_decimal(ctx, args):
    return float(args[0])


@_native("to-block", 1)
def _to_block(ctx, args):
    v = args[0]
    if isinstance(v, Block):
        return v
    if isinstance(v, (list, tuple)):
        return Block(list(v))
    return Block([v])


@_native("dict", 1)
def _dict(ctx, args):
    b = args[0]
    if not isinstance(b, Block):
        raise RebolError("dict expects a block of key/value pairs")
    out = {}
    i = 0
    while i < len(b):
        key = b[i]
        if i + 1 >= len(b):
            raise RebolError(f"dict: missing value for key '{form_value(key)}'")
        val = b[i + 1]
        name = key.name if isinstance(key, Word) else form_value(key)
        out[name] = list(val) if isinstance(val, (Block, list)) else val
        i += 2
    return out


@_native("import", 1, literal={0})
def _import(ctx, args):
    name = args[0]
    if isinstance(name, Word):
        name = name.name
    if not isinstance(name, str):
        raise RebolError("import expects a module name string or word")
    try:
        return importlib.import_module(name)
    except ImportError as e:
        raise RebolError(f"import failed for '{name}': {e}")


@_native("read", 1)
def _read(ctx, args):
    path = args[0]
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read()
    except OSError as e:
        raise RebolError(f"read failed for '{path}': {e}")


@_native("write", 2)
def _write(ctx, args):
    path, data = args
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(form_value(data))
    except OSError as e:
        raise RebolError(f"write failed for '{path}': {e}")
    return NONE


@_native("load", 1, literal={0})
def _load(ctx, args):
    from .lexer import lex
    path = args[0]
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            source = f.read()
    except OSError as e:
        raise RebolError(f"load failed for '{path}': {e}")
    return lex(source)


@_native("view", 1)
def _view(ctx, args):
    from .vid import view
    return view(args[0], ctx)


@_native("do-events", 0)
def _do_events(ctx, args):
    from .vid import do_events
    return do_events()


@_native("type?", 1)
def _type_q(ctx, args):
    v = args[0]
    if v is NONE:
        return "none!"
    if isinstance(v, bool):
        return "logic!"
    if isinstance(v, Block):
        return "block!"
    if isinstance(v, Paren):
        return "paren!"
    if isinstance(v, (SetWord, GetWord, LitWord, Word)):
        return "word!"
    if isinstance(v, Path):
        return "path!"
    if isinstance(v, int):
        return "integer!"
    if isinstance(v, float):
        return "decimal!"
    if isinstance(v, str):
        return "string!"
    if isinstance(v, RebolFunction):
        return "function!"
    if callable(v):
        return "native!"
    return f"python/{type(v).__name__}"


# ---------- Rebol core vocabulary (compliance batch) ----------

def _values_equal(a, b):
    if isinstance(a, Word) and isinstance(b, Word):
        return a.name.lower() == b.name.lower()
    if isinstance(a, Word) and isinstance(b, str):
        return a.name.lower() == b.lower()
    if isinstance(a, str) and isinstance(b, Word):
        return a.lower() == b.name.lower()
    if a is NONE or b is NONE:
        return a is b
    try:
        return a == b
    except Exception:
        return a is b


@_native("case", 1, literal={0})
def _case(ctx, args):
    """case [cond1 [body1] cond2 [body2] ...] - first truthy condition wins."""
    b = args[0]
    if not isinstance(b, Block):
        raise RebolError("case expects a block of condition/action pairs")
    ev = ctx.eval_ref
    i = 0
    while i + 1 < len(b):
        cond, i = ev.eval_operand(b, i, ctx)
        cond, i = ev.maybe_infix(cond, b, i, ctx)
        body = b[i]
        i += 1
        if truthy(cond):
            if isinstance(body, Block):
                return ev.do_block(body, ctx)
            return body
    return NONE


def _do_switch(ctx, value, cases, default):
    if not isinstance(cases, Block):
        raise RebolError("switch expects a cases block")
    i = 0
    while i + 1 < len(cases):
        key = cases[i]
        body = cases[i + 1]
        i += 2
        keys = key if isinstance(key, (Block, list)) else [key]
        if any(_values_equal(k, value) for k in keys):
            if isinstance(body, Block):
                return ctx.eval_ref.do_block(body, ctx)
            return body
    if default is not None:
        if isinstance(default, Block):
            return ctx.eval_ref.do_block(default, ctx)
        return default
    return NONE


@_native("switch", 2, literal={1})
def _switch(ctx, args):
    return _do_switch(ctx, args[0], args[1], None)


@_native("switch/default", 3, literal={1})
def _switch_default(ctx, args):
    return _do_switch(ctx, args[0], args[1], args[2])


@_native("find", 2)
def _find(ctx, args):
    series, value = args
    if isinstance(series, str):
        needle = value if isinstance(value, str) else form_value(value)
        idx = series.find(needle)
        return series[idx:] if idx >= 0 else NONE
    if isinstance(series, (Block, list, tuple)):
        for idx, item in enumerate(series):
            if _values_equal(item, value):
                rest = list(series[idx:])
                return Block(rest, line=getattr(series, "line", 0)) \
                    if isinstance(series, Block) else rest
    return NONE


@_native("select", 2)
def _select(ctx, args):
    series, key = args
    if isinstance(series, dict):
        name = key.name if isinstance(key, Word) else form_value(key)
        return series.get(name, NONE)
    if isinstance(series, (Block, list, tuple)):
        for idx, item in enumerate(series[:-1]):
            if _values_equal(item, key):
                return series[idx + 1]
    return NONE


@_native("remove", 1)
def _remove(ctx, args):
    s = args[0]
    if isinstance(s, (Block, list)):
        if s:
            del s[0]
        return s
    if isinstance(s, str):
        return s[1:]
    raise RebolError("remove expects a series")


@_native("clear", 1)
def _clear(ctx, args):
    s = args[0]
    if isinstance(s, (Block, list)):
        del s[:]
        return s
    if isinstance(s, str):
        return ""
    raise RebolError("clear expects a series")


@_native("sort", 1)
def _sort(ctx, args):
    s = args[0]
    if isinstance(s, (Block, list)):
        try:
            s.sort()
        except TypeError:
            s.sort(key=form_value)
        return s
    if isinstance(s, str):
        return "".join(sorted(s))
    raise RebolError("sort expects a series")


@_native("reverse", 1)
def _reverse(ctx, args):
    s = args[0]
    if isinstance(s, (Block, list)):
        s.reverse()
        return s
    if isinstance(s, str):
        return s[::-1]
    raise RebolError("reverse expects a series")


@_native("unique", 1)
def _unique(ctx, args):
    s = args[0]
    if isinstance(s, (Block, list)):
        out = []
        for item in s:
            if not any(_values_equal(item, seen) for seen in out):
                out.append(item)
        return Block(out, line=getattr(s, "line", 0)) if isinstance(s, Block) else out
    if isinstance(s, str):
        return "".join(dict.fromkeys(s))
    raise RebolError("unique expects a series")


@_native("replace", 3)
def _replace(ctx, args):
    series, old, new = args
    if isinstance(series, str):
        needle = old if isinstance(old, str) else form_value(old)
        return series.replace(needle, form_value(new), 1)
    if isinstance(series, (Block, list)):
        for idx, item in enumerate(series):
            if _values_equal(item, old):
                series[idx] = new
                break
        return series
    raise RebolError("replace expects a series")


@_native("uppercase", 1)
def _uppercase(ctx, args):
    v = args[0]
    if isinstance(v, str):
        return v.upper()
    if isinstance(v, (Block, list)):
        return [x.upper() if isinstance(x, str) else x for x in v]
    raise RebolError("uppercase expects a string")


@_native("lowercase", 1)
def _lowercase(ctx, args):
    v = args[0]
    if isinstance(v, str):
        return v.lower()
    if isinstance(v, (Block, list)):
        return [x.lower() if isinstance(x, str) else x for x in v]
    raise RebolError("lowercase expects a string")


@_native("trim", 1)
def _trim(ctx, args):
    v = args[0]
    if isinstance(v, str):
        return v.strip()
    raise RebolError("trim expects a string")


@_native("absolute", 1)
def _absolute(ctx, args):
    return abs(args[0])


@_native("negate", 1)
def _negate(ctx, args):
    return -args[0]


@_native("round", 1)
def _round(ctx, args):
    v = args[0]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    import math
    return v if isinstance(v, int) else (
        int(math.floor(v + 0.5)) if v >= 0 else -int(math.floor(-v + 0.5)))


@_native("power", 2)
def _power(ctx, args):
    return args[0] ** args[1]


@_native("random", 1)
def _random(ctx, args):
    import random
    v = args[0]
    if isinstance(v, bool):
        return random.random() < 0.5
    if isinstance(v, int):
        return random.randint(1, v)
    if isinstance(v, float):
        return random.random() * v
    raise RebolError("random expects a number or logic")


@_native("attempt", 1, literal={0})
def _attempt(ctx, args):
    b = args[0]
    if isinstance(b, Block):
        try:
            return ctx.eval_ref.do_block(b, ctx)
        except (BreakSignal, ReturnSignal, ThrownSignal):
            raise
        except Exception:
            return NONE
    return b


@_native("throw", 1)
def _throw(ctx, args):
    raise ThrownSignal(args[0] if args else NONE)


@_native("catch", 1, literal={0})
def _catch(ctx, args):
    b = args[0]
    if not isinstance(b, Block):
        raise RebolError("catch expects a block")
    try:
        return ctx.eval_ref.do_block(b, ctx)
    except ThrownSignal as t:
        return t.value


@_native("block?", 1)
def _block_q(ctx, args):
    return isinstance(args[0], (Block, list))


@_native("string?", 1)
def _string_q(ctx, args):
    return isinstance(args[0], str)


@_native("integer?", 1)
def _integer_q(ctx, args):
    return isinstance(args[0], int) and not isinstance(args[0], bool)


@_native("decimal?", 1)
def _decimal_q(ctx, args):
    return isinstance(args[0], float)


@_native("word?", 1)
def _word_q(ctx, args):
    return isinstance(args[0], Word)


@_native("logic?", 1)
def _logic_q(ctx, args):
    return isinstance(args[0], bool)


# ---------- refinements (copy/deep and friends) ----------

def _deep_copy(v):
    if isinstance(v, Block):
        return Block([_deep_copy(x) for x in v], line=v.line)
    if isinstance(v, Paren):
        return Paren([_deep_copy(x) for x in v], line=v.line)
    if isinstance(v, list):
        return [_deep_copy(x) for x in v]
    return v


def _append_only(series, value):
    """append/only: add the value as a single element, never splice blocks."""
    if isinstance(series, (Block, list)):
        series.append(value)
        return series
    if isinstance(series, str):
        return series + form_value(value)
    raise RebolError("append expects a series")


_REFINEMENTS = {
    ("copy", ("deep",)): _deep_copy,
    ("append", ("only",)): _append_only,
}


def resolve_refinement(native, names):
    """Return a plain callable for a refined native (e.g. copy/deep)."""
    return _REFINEMENTS.get((native.name, tuple(names)))


def make_global_context():
    ctx = Context()
    ev = Evaluator()
    ctx.eval_ref = ev
    ctx.define("none", NONE)
    ctx.define("true", True)
    ctx.define("false", False)
    import sys as _sys
    module = _sys.modules[__name__]
    for objname in dir(module):
        obj = getattr(module, objname)
        if isinstance(obj, Native):
            ctx.define(obj.name, obj)
    _try_bind_gui(ctx)
    return ctx


def run_source(source, filename="<rebol>", ctx=None):
    block = lex(source)
    return run_values(block, filename=filename, ctx=ctx)


def run_values(block, filename="<rebol>", ctx=None):
    if len(block) < 2 or not (isinstance(block[0], Word) and block[0].name.lower() == "rebol") \
            or not isinstance(block[1], Block):
        raise RebolError(
            "missing 'Rebol []' dialect header: a reb script must start with "
            "Rebol [...] on its first line")
    if ctx is None:
        ctx = make_global_context()
        _bind_script_info(ctx, filename)
        _try_bind_gui(ctx)
    ctx.eval_ref.do_block(Block(list(block[2:]), line=block.line), ctx)
    return ctx


def run_module(path):
    """Run a .reb file in a fresh context; return its exported bindings."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            source = f.read()
    except OSError as e:
        raise RebolError(f"cannot read module '{path}': {e}")
    ctx = make_global_context()
    _bind_script_info(ctx, path)
    _try_bind_gui(ctx)
    block = lex(source)
    if len(block) >= 2 and isinstance(block[0], Word) and block[0].name.lower() == "rebol" \
            and isinstance(block[1], Block):
        block = Block(list(block[2:]), line=block.line)
    ctx.eval_ref.do_block(block, ctx)
    return ctx.exports()


def run_file(path, ctx=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            source = f.read()
    except OSError as e:
        raise RebolError(f"cannot read script '{path}': {e}")
    return run_source(source, filename=os.path.abspath(path), ctx=ctx)


def _bind_script_info(ctx, filename):
    if filename and filename != "<rebol>":
        directory = os.path.dirname(os.path.abspath(filename))
        ctx.define("__file__", os.path.abspath(filename))
        ctx.define("__dir__", directory)
        ctx.define("script-dir", directory)


def _import_first(*names):
    """Import the first available module (reb_* preferred, pylua_* fallback)."""
    for name in names:
        try:
            return importlib.import_module(name)
        except ImportError:
            continue
    return None


def _try_bind_gui(ctx):
    gui = _import_first("reb_gui", "pylua_gui")
    if gui is None:
        return
    ctx.define("gui", gui)
    # expose every public gui function as a word (entry_get, table_rows,
    # label_text, ...); natives and user bindings keep precedence
    bound_raw = {}
    families = set()
    for name in dir(gui):
        if name.startswith("_"):
            continue
        obj = getattr(gui, name, None)
        if not callable(obj):
            continue
        if "_" in name:
            families.add(name.split("_", 1)[0])
        elif not ctx.has(name):
            ctx.define(name, obj)
            bound_raw[name] = obj
    # expose every family as a path object: statusbar/set-text,
    # editor/set-theme, tabs/select ... (family_verb -> family/verb).
    # Wrap every bound base word too: a family's verbs may live behind a
    # dynamic __getattr__ that dir() cannot see (label_text next to a
    # bound label method), and GuiFamily.__call__ still forwards bare
    # calls to the base function.
    for name in bound_raw:
        ctx.vars[name] = GuiFamily(gui, name)
    for fam in sorted(families):
        if not ctx.has(fam):
            ctx.define(fam, GuiFamily(gui, fam))
    # optional gui extension modules (richtext editor, spreadsheet grid,
    # IDE completion helper); each binds independently when importable
    for logical in ("richtext", "sheets", "idehelper"):
        mod = _import_first(f"reb_{logical}", f"pylua_{logical}")
        if mod is None:
            continue
        for name in dir(mod):
            if name.startswith("_"):
                continue
            if ctx.has(name):
                continue
            obj = getattr(mod, name)
            if callable(obj):
                ctx.define(name, obj)
    # pyluacompiler exposes builtin shims (list, tuple, ...) that must not
    # leak into the dialect; bind only its transpiler entry points
    try:
        import pyluacompiler as _compiler
    except ImportError:
        pass
    else:
        for name in ("compile_pylua_to_py", "compile_to_native"):
            if not ctx.has(name) and callable(getattr(_compiler, name, None)):
                ctx.define(name, getattr(_compiler, name))
