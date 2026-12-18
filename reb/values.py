"""Rebol-like value types for the reb dialect."""


class RebolError(Exception):
    """Script-level error raised by the reb dialect."""

    def __init__(self, message, line=0):
        super().__init__(message)
        self.message = message
        self.line = line

    def __str__(self):
        if self.line:
            return f"{self.message} (line {self.line})"
        return self.message


class BreakSignal(Exception):
    pass


class ReturnSignal(Exception):
    def __init__(self, value):
        super().__init__()
        self.value = value


class ThrownSignal(Exception):
    """Raised by `throw`, caught by `catch`."""

    def __init__(self, value):
        super().__init__()
        self.value = value


class _NoneVal:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self):
        return "none"

    def __bool__(self):
        return False


NONE = _NoneVal()


class Word:
    __slots__ = ("name", "line")

    def __init__(self, name, line=0):
        self.name = name
        self.line = line

    def __eq__(self, other):
        return isinstance(other, Word) and self.name == other.name

    def __hash__(self):
        return hash(("Word", self.name))

    def __repr__(self):
        return self.name


class SetWord(Word):
    __slots__ = ()

    def __repr__(self):
        return f"{self.name}:"


class GetWord(Word):
    __slots__ = ()

    def __repr__(self):
        return f":{self.name}"


class LitWord(Word):
    __slots__ = ()

    def __repr__(self):
        return f"'{self.name}"


class Path:
    __slots__ = ("segments", "line")

    def __init__(self, segments, line=0):
        self.segments = segments
        self.line = line

    @property
    def head(self):
        return self.segments[0].name

    def __repr__(self):
        return "/".join(str(s) for s in self.segments)


class SetPath(Path):
    __slots__ = ()

    def __repr__(self):
        return "/".join(str(s) for s in self.segments) + ":"


class Block(list):
    def __init__(self, values=(), line=0):
        super().__init__(values)
        self.line = line

    def __repr__(self):
        return "[" + " ".join(mold_value(v) for v in self) + "]"


class Paren(list):
    def __init__(self, values=(), line=0):
        super().__init__(values)
        self.line = line

    def __repr__(self):
        return "(" + " ".join(mold_value(v) for v in self) + ")"


class RebolFunction:
    __slots__ = ("name", "params", "locals", "body", "ctx")

    def __init__(self, name, params, locals, body, ctx):
        self.name = name
        self.params = params
        self.locals = locals
        self.body = body
        self.ctx = ctx

    def __call__(self, *args):
        # lenient on purpose: gui callbacks invoke functions with an event
        # argument (or none); missing args bind none, extras are dropped
        from .evaluator import Context, Evaluator
        local = Context(parent=self.ctx)
        for idx, name in enumerate(self.params):
            local.define(name, args[idx] if idx < len(args) else NONE)
        for name in self.locals:
            local.define(name, NONE)
        try:
            return Evaluator().do_block(self.body, local)
        except ReturnSignal as r:
            return r.value

    def __repr__(self):
        return f"?{self.name}" if self.name else "?function"


class Pair:
    __slots__ = ("x", "y", "line")

    def __init__(self, x, y, line=0):
        self.x = x
        self.y = y
        self.line = line

    def __eq__(self, other):
        return isinstance(other, Pair) and self.x == other.x and self.y == other.y

    def __hash__(self):
        return hash(("Pair", self.x, self.y))

    def __repr__(self):
        return f"{self.x}x{self.y}"


def truthy(value):
    if value is NONE:
        return False
    if isinstance(value, Block):
        return len(value) > 0
    return bool(value)


def form_value(value):
    """Human-readable rendering (print)."""
    # str first: join/select/print paths hit this constantly in hot loops
    if type(value) is str:
        return value
    if value is NONE:
        return "none"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, Word):
        return value.name
    if isinstance(value, str):
        return value
    if isinstance(value, (Block, list, tuple)):
        return " ".join(form_value(v) for v in value)
    if isinstance(value, float) and value.is_integer():
        return str(value)
    return str(value)


def mold_value(value):
    """Source-compatible rendering (mold/probe)."""
    if isinstance(value, str):
        escaped = value.replace("^", "^^").replace('"', '^"')
        return f'"{escaped}"'
    if isinstance(value, Word):
        return repr(value)
    if isinstance(value, Paren):
        inner = " ".join(mold_value(v) for v in value)
        return f"({inner})"
    if isinstance(value, (Block, list, tuple)):
        inner = " ".join(mold_value(v) for v in value)
        return f"[{inner}]"
    return form_value(value)
