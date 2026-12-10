"""Complete PyLua Interpreter Implementation (optimized, NumPy/Pandas-ready).

Updated with:
- Phase 1: Python interop fixes (dunder protocol, exception inheritance, __name__)
- Phase 4: with, yield/generators, decorators, multiple inheritance+MRO,
           slice assignment, async/await, assert, pass
"""
import sys
import os
import types
import threading
import queue
import asyncio
from enum import Enum, auto
from dataclasses import dataclass, field
from typing import List, Optional, Any, Dict

sys.setrecursionlimit(10000)
sys.dont_write_bytecode = True
INTERPRETER_DIR = os.path.dirname(os.path.abspath(__file__))

# ==================== TOKENS ====================
class TokenType(Enum):
    IDENTIFIER = auto(); INTEGER = auto(); FLOAT = auto(); STRING = auto()
    MULTILINE_STRING = auto(); NEWLINE = auto(); EOF = auto()
    PLUS = auto(); MINUS = auto(); STAR = auto(); SLASH = auto()
    FLOOR_DIV = auto(); MOD = auto(); POWER = auto()
    MATMUL = auto()
    EQ = auto(); EQEQ = auto(); NE = auto()
    LT = auto(); LTE = auto(); GT = auto(); GTE = auto()
    PLUS_EQ = auto(); MINUS_EQ = auto(); STAR_EQ = auto()
    SLASH_EQ = auto(); FLOOR_DIV_EQ = auto(); MOD_EQ = auto()
    LPAREN = auto(); RPAREN = auto(); LBRACKET = auto(); RBRACKET = auto()
    LBRACE = auto(); RBRACE = auto(); COMMA = auto(); DOT = auto(); COLON = auto()
    RANGE = auto(); BITWISE_OR = auto()
    AND = auto(); OR = auto(); NOT = auto(); IN = auto(); IS = auto()
    IF = auto(); THEN = auto(); ELSEIF = auto(); ELSE = auto(); END = auto()
    SWITCH = auto(); CASE = auto(); DEFAULT = auto()
    WHILE = auto(); DO = auto(); FOR = auto()
    BREAK = auto(); CONTINUE = auto(); RETURN = auto()
    DEF = auto(); CLASS = auto(); EXTENDS = auto(); SUPER = auto(); LAMBDA = auto()
    TRY = auto(); CATCH = auto(); FINALLY = auto(); RAISE = auto()
    IMPORT = auto(); FROM = auto(); AS = auto()
    TRUE = auto(); FALSE = auto(); NULL = auto()
    # New tokens for Phase 4
    WITH = auto(); YIELD = auto(); ASYNC = auto(); AWAIT = auto()
    ASSERT = auto(); PASS = auto()

KEYWORDS = {
    'and': TokenType.AND, 'or': TokenType.OR, 'not': TokenType.NOT,
    'in': TokenType.IN, 'is': TokenType.IS,
    'if': TokenType.IF, 'then': TokenType.THEN, 'elseif': TokenType.ELSEIF,
    'else': TokenType.ELSE, 'end': TokenType.END,
    'switch': TokenType.SWITCH, 'case': TokenType.CASE, 'default': TokenType.DEFAULT,
    'while': TokenType.WHILE, 'do': TokenType.DO, 'for': TokenType.FOR,
    'break': TokenType.BREAK, 'continue': TokenType.CONTINUE, 'return': TokenType.RETURN,
    'def': TokenType.DEF, 'class': TokenType.CLASS, 'extends': TokenType.EXTENDS,
    'super': TokenType.SUPER, 'lambda': TokenType.LAMBDA,
    'try': TokenType.TRY, 'catch': TokenType.CATCH, 'finally': TokenType.FINALLY,
    'raise': TokenType.RAISE, 'import': TokenType.IMPORT, 'from': TokenType.FROM,
    'as': TokenType.AS, 'true': TokenType.TRUE, 'false': TokenType.FALSE,
    'null': TokenType.NULL,
    # New keywords
    'with': TokenType.WITH, 'yield': TokenType.YIELD,
    'async': TokenType.ASYNC, 'await': TokenType.AWAIT,
    'assert': TokenType.ASSERT, 'pass': TokenType.PASS,
}

# ==================== BASIC DIALECT SUPPORT ====================
# Lowercase BASIC spelling -> canonical PyLua keyword. Looked up only when an
# identifier is not already a native PyLua keyword, so lowercase PyLua code is
# unaffected while uppercase forms work for EVERY keyword (IF, THEN, SUB,
# FUNCTION, DEF, LAMBDA, YIELD, ASYNC, AWAIT, SWITCH, ...).
BASIC_ALIASES = {
    # logical / boolean
    'and': 'and', 'or': 'or', 'not': 'not',
    'true': 'true', 'false': 'false', 'null': 'null', 'nothing': 'null',
    # control flow
    'if': 'if', 'then': 'then', 'else': 'else', 'elseif': 'elseif',
    'end': 'end',
    'endif': 'end', 'endwhile': 'end', 'endfor': 'end', 'endsub': 'end',
    'endfunction': 'end', 'endselect': 'end', 'endtry': 'end',
    'endclass': 'end', 'endwith': 'end', 'endswitch': 'end',
    'while': 'while', 'do': 'do', 'for': 'for',
    'break': 'break', 'continue': 'continue', 'return': 'return',
    'select': 'switch', 'switch': 'switch', 'case': 'case', 'default': 'default',
    'exit': 'break',
    'next': 'end',
    # functions / classes
    'sub': 'def', 'function': 'def', 'def': 'def',
    'class': 'class', 'extends': 'extends', 'inherits': 'extends',
    'super': 'super', 'mybase': 'super', 'parent': 'super',
    'lambda': 'lambda',
    # exceptions
    'try': 'try', 'catch': 'catch', 'finally': 'finally',
    'raise': 'raise', 'throw': 'raise',
    # imports
    'import': 'import', 'imports': 'import', 'from': 'from', 'as': 'as',
    # misc
    'with': 'with', 'yield': 'yield',
    'async': 'async', 'await': 'await',
    'assert': 'assert', 'pass': 'pass',
    'in': 'in', 'is': 'is',
}

# Sanity: every alias target must be a real keyword.
for _basic_word, _canonical in BASIC_ALIASES.items():
    if _canonical not in KEYWORDS:
        raise ImportError(
            f"BASIC alias {_basic_word!r} -> {_canonical!r} is not a PyLua keyword")

# Completeness: every PyLua keyword must have at least one alias entry, so its
# uppercase form is case-insensitively recognised. If a new PyLua keyword is
# added and not mirrored here, this raises at import time.
_missing_aliases = [kw for kw in KEYWORDS if kw not in BASIC_ALIASES]
if _missing_aliases:
    raise ImportError(
        f"BASIC_ALIASES is missing entries for PyLua keywords: "
        f"{_missing_aliases!r}. Add them so uppercase forms remap consistently.")

# Tokens after which a new statement begins (used by next() guard).
_STATEMENT_START_TOKENS = frozenset((
    TokenType.NEWLINE, TokenType.EOF, TokenType.THEN,
    TokenType.DO, TokenType.ELSE,
))
# ==================== END BASIC DIALECT SUPPORT ====================


@dataclass
class Token:
    tok_type: TokenType
    value: Any
    line: int
    col: int
    def __repr__(self): return f"Token({self.tok_type.name}, {self.value!r}, L{self.line})"

# ==================== AST ====================
@dataclass
class Node:
    line: int = 0
    col: int = 0

@dataclass
class NullLiteral(Node): pass
@dataclass
class BoolLiteral(Node): value: bool = False
@dataclass
class IntLiteral(Node): value: int = 0
@dataclass
class FloatLiteral(Node): value: float = 0.0
@dataclass
class StringPart: type: str = ""; value: Any = None
@dataclass
class StringLiteral(Node): parts: List[StringPart] = field(default_factory=list)
@dataclass
class MultilineStringLiteral(Node): parts: List[StringPart] = field(default_factory=list)
@dataclass
class Identifier(Node): name: str = ""
@dataclass
class UnaryOp(Node): op: str = ""; operand: Optional[Node] = None
@dataclass
class BinaryOp(Node): op: str = ""; left: Optional[Node] = None; right: Optional[Node] = None
@dataclass
class ComparisonOp(Node): op: str = ""; left: Optional[Node] = None; right: Optional[Node] = None
@dataclass
class LogicalAnd(Node): left: Optional[Node] = None; right: Optional[Node] = None
@dataclass
class LogicalOr(Node): left: Optional[Node] = None; right: Optional[Node] = None
@dataclass
class NotIn(Node): left: Optional[Node] = None; right: Optional[Node] = None
@dataclass
class IsNot(Node): left: Optional[Node] = None; right: Optional[Node] = None
@dataclass
class TernaryExpr(Node): condition: Optional[Node] = None; true_expr: Optional[Node] = None; false_expr: Optional[Node] = None
@dataclass
class MemberAccess(Node): obj: Optional[Node] = None; member: str = ""
@dataclass
class IndexAccess(Node): obj: Optional[Node] = None; index: Optional[Node] = None
@dataclass
class SliceAccess(Node): obj: Optional[Node] = None; start: Optional[Node] = None; stop: Optional[Node] = None; step: Optional[Node] = None
@dataclass
class FunctionCall(Node):
    func: Optional[Node] = None
    positional_args: List[Node] = field(default_factory=list)
    keyword_args: List[tuple] = field(default_factory=list)
    star_args: List[Node] = field(default_factory=list)
    double_star_kwargs: List[Node] = field(default_factory=list)
@dataclass
class LambdaExpr(Node): params: List[str] = field(default_factory=list); param_defaults: dict = field(default_factory=dict); body: Optional[Node] = None
@dataclass
class ListLiteral(Node): elements: List[Node] = field(default_factory=list)
@dataclass
class DictLiteral(Node): entries: List[tuple] = field(default_factory=list)
@dataclass
class TupleLiteral(Node): elements: List[Node] = field(default_factory=list)
@dataclass
class ListComprehension(Node): element_expr: Optional[Node] = None; loops: List[tuple] = field(default_factory=list)
@dataclass
class DictComprehension(Node): key_expr: Optional[Node] = None; value_expr: Optional[Node] = None; loops: List[tuple] = field(default_factory=list)
@dataclass
class SuperExpr(Node): pass
@dataclass
class Assignment(Node): targets: List[Node] = field(default_factory=list); values: List[Node] = field(default_factory=list)
@dataclass
class CompoundAssignment(Node): target: Optional[Node] = None; op: str = ""; value: Optional[Node] = None
@dataclass
class ExprStatement(Node): expr: Optional[Node] = None
@dataclass
class IfStatement(Node):
    condition: Optional[Node] = None
    then_body: List[Node] = field(default_factory=list)
    elseif_clauses: List[tuple] = field(default_factory=list)
    else_body: Optional[List[Node]] = None
@dataclass
class WhileStatement(Node): condition: Optional[Node] = None; body: List[Node] = field(default_factory=list)
@dataclass
class ForCollectionStatement(Node): var_names: List[str] = field(default_factory=list); iterable: Optional[Node] = None; body: List[Node] = field(default_factory=list)
@dataclass
class ForNumericStatement(Node): var_name: str = ""; start: Optional[Node] = None; end: Optional[Node] = None; step: Optional[Node] = None; body: List[Node] = field(default_factory=list)
@dataclass
class BreakStatement(Node): pass
@dataclass
class ContinueStatement(Node): pass
@dataclass
class ReturnStatement(Node): value: Optional[Node] = None
@dataclass
class FunctionDef(Node):
    name: str = ""
    params: List[str] = field(default_factory=list)
    param_defaults: dict = field(default_factory=dict)
    star_param: Optional[str] = None
    double_star_param: Optional[str] = None
    body: List[Node] = field(default_factory=list)
    is_async: bool = False
    decorators: List[Node] = field(default_factory=list)
@dataclass
class ClassDef(Node):
    name: str = ""
    parents: List[Node] = field(default_factory=list)
    methods: List[FunctionDef] = field(default_factory=list)
    class_assignments: List[tuple] = field(default_factory=list)
    decorators: List[Node] = field(default_factory=list)
@dataclass
class SwitchStatement(Node): expr: Optional[Node] = None; cases: List[tuple] = field(default_factory=list); default_body: Optional[List[Node]] = None
@dataclass
class CaseValueList(Node): values: List[Node] = field(default_factory=list)
@dataclass
class CaseRange(Node): start: Optional[Node] = None; end: Optional[Node] = None
@dataclass
class TryStatement(Node): try_body: List[Node] = field(default_factory=list); catch_clauses: List[tuple] = field(default_factory=list); finally_body: Optional[List[Node]] = None
@dataclass
class RaiseStatement(Node): exception_expr: Optional[Node] = None
@dataclass
class ImportStatement(Node): module_path: str = ""; alias: Optional[str] = None
@dataclass
class FromImportStatement(Node): module_path: str = ""; names: List[tuple] = field(default_factory=list)
# New AST nodes for Phase 4
@dataclass
class WithStatement(Node):
    item_expr: Optional[Node] = None
    var_name: Optional[str] = None
    body: List[Node] = field(default_factory=list)
@dataclass
class YieldStatement(Node): value: Optional[Node] = None
@dataclass
class YieldFromStatement(Node): value: Optional[Node] = None
@dataclass
class AssertStatement(Node):
    expr: Optional[Node] = None
    msg: Optional[Node] = None
@dataclass
class PassStatement(Node): pass
@dataclass
class AwaitExpr(Node): expr: Optional[Node] = None

# ==================== OBJECTS ====================
class ModuleProxy:
    """Binds 'a' in `import a.b` to a namespace that exposes
    .b as an attribute, recursively."""
    __slots__ = ('_prefix', '_children', '_root')
    def __init__(self, prefix, root=None):
        self._prefix = prefix
        self._children = {}
        self._root = root if root is not None else prefix
    def __repr__(self):
        return f"<PyLuaModuleProxy {self._prefix}>"
    def __getattr__(self, name):
        if name in self._children:
            return self._children[name]
        full = self._prefix + "." + name
        try:
            import importlib
            mod = importlib.import_module(full)
            self._children[name] = mod
            return mod
        except ImportError:
            pass
        try:
            import importlib
            root_mod = importlib.import_module(self._root)
            val = getattr(root_mod, name)
            self._children[name] = val
            return val
        except (ImportError, AttributeError):
            raise AttributeError(f"module '{self._prefix}' has no attribute '{name}'")

class PyLuaFunction:
    __slots__ = ('name', 'params', 'param_defaults', 'star_param', 'double_star_param',
                 'body', 'env', '_evaluator', 'is_async', '_is_generator', '_extra_attrs')
    def __init__(self, name, params, param_defaults, star_param, double_star_param, body, env):
        self.name = name; self.params = params; self.param_defaults = param_defaults
        self.star_param = star_param; self.double_star_param = double_star_param
        self.body = body; self.env = env; self._evaluator = None
        self.is_async = False; self._is_generator = None
        self._extra_attrs = {}
    def __call__(self, *args, **kwargs):
        # Phase 1 fix: use self.env, not a fresh evaluator's global env
        if self._evaluator is None:
            raise RuntimeError(f"PyLuaFunction '{self.name}' called before evaluator was attached")
        return self._evaluator._call_pylua_function(self, list(args), dict(kwargs), self.env)
    def __setattr__(self, name, value):
        if name in self.__slots__:
            object.__setattr__(self, name, value)
        else:
            self._extra_attrs[name] = value
    def __getattr__(self, name):
        # Only called when normal lookup fails
        try:
            extra = object.__getattribute__(self, '_extra_attrs')
            if name in extra:
                return extra[name]
        except AttributeError:
            pass
        raise AttributeError(f"PyLuaFunction '{self.name}' has no attribute '{name}'")
    def __repr__(self): return f"<PyLuaFunction {self.name}>"

class PyLuaClass:
    __slots__ = ('name', 'parents', 'methods', '_evaluator', '_mro')
    def __init__(self, name, parents=None):
        self.name = name
        self.parents = parents if parents is not None else []
        self.methods = {}
        self._evaluator = None
        self._mro = None
    def compute_mro(self):
        """Compute the C3 linearization of the class hierarchy."""
        if self._mro is not None:
            return self._mro
        result = [self]
        parent_mros = []
        for parent in self.parents:
            if isinstance(parent, PyLuaClass):
                parent_mros.append(list(parent.compute_mro()))
        parent_mros.append(list(self.parents))
        merged = self._c3_merge(parent_mros)
        result.extend(merged)
        self._mro = result
        return result
    @staticmethod
    def _c3_merge(seqs):
        result = []
        seqs = [list(s) for s in seqs if s]
        while seqs:
            head = None
            for seq in seqs:
                candidate = seq[0]
                if not any(candidate in s[1:] for s in seqs):
                    head = candidate
                    break
            if head is None:
                raise TypeError("Cannot create consistent MRO")
            result.append(head)
            new_seqs = []
            for seq in seqs:
                if seq and seq[0] is head:
                    seq = seq[1:]
                if seq:
                    new_seqs.append(seq)
            seqs = new_seqs
        return result
    def get_method(self, name):
        for cls in self.compute_mro():
            if name in cls.methods:
                return cls.methods[name]
        return None
    def __call__(self, *args, **kwargs):
        if self._evaluator is None:
            raise RuntimeError(f"PyLuaClass '{self.name}' has no evaluator")
        return self._evaluator._instantiate_class(self, list(args), dict(kwargs), self._evaluator.global_env)
    def __setattr__(self, name, value):
        # Allow internal slots to be set normally; route other attribute
        # assignments to the methods dict so they behave like class attributes.
        if name in ('name', 'parents', 'methods', '_evaluator', '_mro'):
            object.__setattr__(self, name, value)
        else:
            self.methods[name] = value
    def __getattr__(self, name):
        # Only called when normal lookup fails (i.e., name not in __slots__).
        try:
            methods = object.__getattribute__(self, 'methods')
            if name in methods:
                return methods[name]
        except AttributeError:
            pass
        raise AttributeError(f"PyLuaClass '{self.name}' has no attribute '{name}'")
    def __repr__(self): return f"<PyLuaClass {self.name}>"

class PyLuaModule:
    __slots__ = ('name', 'attributes')
    def __init__(self, name, attributes): self.name = name; self.attributes = attributes
    def __repr__(self): return f"<PyLuaModule '{self.name}'>"

class PyLuaInstance:
    __slots__ = ('class_', 'attributes', '_py_object')
    _SLOT_NAMES = frozenset(('class_', 'attributes', '_py_object'))
    def __init__(self, cls):
        self.class_ = cls; self.attributes = {}; self._py_object = None
    # --- Attribute access for Python interop ---
    def __setattr__(self, name, value):
        if name in self._SLOT_NAMES:
            object.__setattr__(self, name, value)
        else:
            self.attributes[name] = value
    def __getattr__(self, name):
        # Only called when normal lookup fails
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        try:
            attrs = object.__getattribute__(self, 'attributes')
        except AttributeError:
            raise AttributeError(name)
        if name in attrs:
            val = attrs[name]
            if isinstance(val, PyLuaFunction):
                return BoundMethod(val, self)
            return val
        cls = object.__getattribute__(self, 'class_')
        method = cls.get_method(name)
        if method:
            return BoundMethod(method, self)
        py_obj = object.__getattribute__(self, '_py_object')
        if py_obj is not None:
            return getattr(py_obj, name)
        raise AttributeError(f"'{cls.name}' object has no attribute '{name}'")
    def get_member(self, name):
        attrs = self.attributes
        if name in attrs: return attrs[name]
        method = self.class_.get_method(name)
        if method: return BoundMethod(method, self)
        raise AttributeError(f"'{self.class_.name}' object has no attribute '{name}'")
    def set_member(self, name, value): self.attributes[name] = value
    def __repr__(self):
        found, result = self._dispatch_dunder('__repr__')
        if found: return str(result)
        if self._py_object is not None: return repr(self._py_object)
        return f"<PyLuaInstance of {self.class_.name}>"
    # --- Dunder dispatch ---
    def _dispatch_dunder(self, name, args=None, kwargs=None):
        """Call a dunder method on the class. Returns (found, result)."""
        method = self.class_.get_method(name)
        if method is None:
            return (False, None)
        evaluator = method._evaluator
        result = evaluator._call_pylua_function(
            method, args or [], kwargs or {}, method.env, instance=self)
        return (True, result)
    def __len__(self):
        found, result = self._dispatch_dunder('__len__')
        if found: return result
        if self._py_object is not None: return len(self._py_object)
        raise TypeError(f"object of type '{self.class_.name}' has no len()")
    def __iter__(self):
        found, result = self._dispatch_dunder('__iter__')
        if found:
            # If __iter__ returns self, this is an iterator; return self directly
            # to avoid infinite recursion via iter(self) calling __iter__ again.
            if result is self:
                return self
            return iter(result)
        if self._py_object is not None: return iter(self._py_object)
        raise TypeError(f"'{self.class_.name}' object is not iterable")
    def __next__(self):
        found, result = self._dispatch_dunder('__next__')
        if found: return result
        if self._py_object is not None and hasattr(self._py_object, '__next__'):
            return next(self._py_object)
        raise TypeError(f"'{self.class_.name}' object is not an iterator")
    def __getitem__(self, key):
        found, result = self._dispatch_dunder('__getitem__', [key])
        if found: return result
        if self._py_object is not None: return self._py_object[key]
        raise TypeError(f"'{self.class_.name}' object is not subscriptable")
    def __setitem__(self, key, value):
        found, _ = self._dispatch_dunder('__setitem__', [key, value])
        if found: return
        if self._py_object is not None:
            self._py_object[key] = value; return
        raise TypeError(f"'{self.class_.name}' object does not support item assignment")
    def __contains__(self, item):
        found, result = self._dispatch_dunder('__contains__', [item])
        if found: return bool(result)
        if self._py_object is not None: return item in self._py_object
        return item in self.attributes
    def __eq__(self, other):
        found, result = self._dispatch_dunder('__eq__', [other])
        if found: return bool(result)
        if self._py_object is not None: return self._py_object == other
        return self is other
    def __ne__(self, other):
        found, result = self._dispatch_dunder('__ne__', [other])
        if found: return bool(result)
        return not self.__eq__(other)
    def __lt__(self, other):
        found, result = self._dispatch_dunder('__lt__', [other])
        if found: return bool(result)
        if self._py_object is not None: return self._py_object < other
        return NotImplemented
    def __le__(self, other):
        found, result = self._dispatch_dunder('__le__', [other])
        if found: return bool(result)
        if self._py_object is not None: return self._py_object <= other
        return NotImplemented
    def __gt__(self, other):
        found, result = self._dispatch_dunder('__gt__', [other])
        if found: return bool(result)
        if self._py_object is not None: return self._py_object > other
        return NotImplemented
    def __ge__(self, other):
        found, result = self._dispatch_dunder('__ge__', [other])
        if found: return bool(result)
        if self._py_object is not None: return self._py_object >= other
        return NotImplemented
    def __hash__(self):
        found, result = self._dispatch_dunder('__hash__')
        if found: return result
        if self._py_object is not None: return hash(self._py_object)
        return id(self)
    def __str__(self):
        found, result = self._dispatch_dunder('__str__')
        if found: return str(result)
        found, result = self._dispatch_dunder('__repr__')
        if found: return str(result)
        if self._py_object is not None: return str(self._py_object)
        return f"<{self.class_.name}>"
    def __bool__(self):
        found, result = self._dispatch_dunder('__bool__')
        if found: return bool(result)
        found, result = self._dispatch_dunder('__len__')
        if found: return result != 0
        if self._py_object is not None: return bool(self._py_object)
        return True
    def __call__(self, *args, **kwargs):
        found, result = self._dispatch_dunder('__call__', list(args), dict(kwargs))
        if found: return result
        if self._py_object is not None: return self._py_object(*args, **kwargs)
        raise TypeError(f"'{self.class_.name}' object is not callable")
    def __enter__(self):
        found, result = self._dispatch_dunder('__enter__')
        if found: return result
        if self._py_object is not None: return self._py_object.__enter__()
        raise TypeError(f"'{self.class_.name}' object does not support the context manager protocol")
    def __exit__(self, *exc):
        found, result = self._dispatch_dunder('__exit__', list(exc))
        if found: return bool(result)
        if self._py_object is not None: return self._py_object.__exit__(*exc)
        raise TypeError(f"'{self.class_.name}' object does not support the context manager protocol")
    def __add__(self, other):
        found, result = self._dispatch_dunder('__add__', [other])
        if found: return result
        if self._py_object is not None: return self._py_object + other
        return NotImplemented
    def __radd__(self, other):
        found, result = self._dispatch_dunder('__radd__', [other])
        if found: return result
        if self._py_object is not None: return other + self._py_object
        return NotImplemented
    def __sub__(self, other):
        found, result = self._dispatch_dunder('__sub__', [other])
        if found: return result
        if self._py_object is not None: return self._py_object - other
        return NotImplemented
    def __mul__(self, other):
        found, result = self._dispatch_dunder('__mul__', [other])
        if found: return result
        if self._py_object is not None: return self._py_object * other
        return NotImplemented
    def __rmul__(self, other):
        found, result = self._dispatch_dunder('__rmul__', [other])
        if found: return result
        if self._py_object is not None: return other * self._py_object
        return NotImplemented
    def __truediv__(self, other):
        found, result = self._dispatch_dunder('__truediv__', [other])
        if found: return result
        if self._py_object is not None: return self._py_object / other
        return NotImplemented
    def __floordiv__(self, other):
        found, result = self._dispatch_dunder('__floordiv__', [other])
        if found: return result
        if self._py_object is not None: return self._py_object // other
        return NotImplemented
    def __mod__(self, other):
        found, result = self._dispatch_dunder('__mod__', [other])
        if found: return result
        if self._py_object is not None: return self._py_object % other
        return NotImplemented
    def __pow__(self, other):
        found, result = self._dispatch_dunder('__pow__', [other])
        if found: return result
        if self._py_object is not None: return self._py_object ** other
        return NotImplemented
    def __neg__(self):
        found, result = self._dispatch_dunder('__neg__')
        if found: return result
        if self._py_object is not None: return -self._py_object
        raise TypeError(f"bad operand type for unary -: '{self.class_.name}'")
    def __pos__(self):
        found, result = self._dispatch_dunder('__pos__')
        if found: return result
        if self._py_object is not None: return +self._py_object
        raise TypeError(f"bad operand type for unary +: '{self.class_.name}'")
    def __int__(self):
        found, result = self._dispatch_dunder('__int__')
        if found: return int(result)
        if self._py_object is not None: return int(self._py_object)
        raise TypeError(f"int() argument must be a number or string, not '{self.class_.name}'")
    def __float__(self):
        found, result = self._dispatch_dunder('__float__')
        if found: return float(result)
        if self._py_object is not None: return float(self._py_object)
        raise TypeError(f"float() argument must be a number or string, not '{self.class_.name}'")
    def __format__(self, spec):
        found, result = self._dispatch_dunder('__format__', [spec])
        if found: return str(result)
        if self._py_object is not None: return format(self._py_object, spec)
        return str(self)

class BoundMethod:
    __slots__ = ('func', 'instance', 'owner_class')
    def __init__(self, func, instance, owner_class=None):
        self.func = func; self.instance = instance; self.owner_class = owner_class
    def __call__(self, *args, **kwargs):
        evaluator = self.func._evaluator
        this_class = self.owner_class
        if this_class is None:
            for cls in self.instance.class_.compute_mro():
                if cls.methods.get(self.func.name) is self.func:
                    this_class = cls; break
        return evaluator._call_pylua_function(
            self.func, list(args), dict(kwargs),
            self.func.env, instance=self.instance, this_class=this_class)
    def __repr__(self): return f"<BoundMethod {self.func.name}>"

class SuperProxy:
    __slots__ = ('instance', 'start_class')
    def __init__(self, instance, start_class=None):
        self.instance = instance
        self.start_class = start_class if start_class is not None else (
            instance.class_.parents[0] if instance.class_.parents else None)
    def __repr__(self): return f"<super of {self.instance.class_.name}>"

class ClassMethod:
    __slots__ = ('func', 'cls')
    def __init__(self, func, cls): self.func = func; self.cls = cls
    def __call__(self, *args, **kwargs):
        evaluator = self.cls._evaluator
        if self.func.name == 'new':
            return evaluator._instantiate_class(self.cls, list(args), dict(kwargs), evaluator.global_env)
        return evaluator._call_pylua_function(self.func, list(args), dict(kwargs), self.func.env)
    def __repr__(self): return f"<ClassMethod {self.func.name} of {self.cls.name}>"

class Environment:
    __slots__ = ('parent', 'variables')
    def __init__(self, parent=None): self.parent = parent; self.variables = {}
    @property
    def vars(self): return self.variables
    @vars.setter
    def vars(self, value): self.variables = value
    def get(self, name):
        env = self
        while env is not None:
            v = env.variables
            if name in v: return v[name]
            env = env.parent
        raise NameError(f"undefined variable: {name}")
    def has(self, name):
        env = self
        while env is not None:
            if name in env.variables: return True
            env = env.parent
        return False
    def define(self, name, value):
        env = self; parent = env.parent
        if parent is None: self.variables[name] = value; return
        while parent.parent is not None: env = parent; parent = parent.parent
        if name in env.variables: env.variables[name] = value
        else: self.variables[name] = value
    def define_global(self, name, value):
        env = self; parent = env.parent
        while parent is not None: env = parent; parent = parent.parent
        env.variables[name] = value

class BreakSignal(Exception): pass
class ContinueSignal(Exception): pass
class ReturnSignal(Exception):
    __slots__ = ('value',)
    def __init__(self, value=None): self.value = value

# Thread-local state for generators and async
_generator_state = threading.local()
_async_state = threading.local()

class PyLuaGenerator:
    """Generator object for PyLua functions containing yield statements.
    Uses a daemon thread to pause/resume execution at yield points."""
    __slots__ = ('func', 'env_vars', 'evaluator', '_yield_queue', '_next_queue',
                 '_thread', '_started', '_exhausted', '_error')
    def __init__(self, func, env_vars, evaluator):
        self.func = func
        self.env_vars = env_vars
        self.evaluator = evaluator
        self._yield_queue = queue.Queue()
        self._next_queue = queue.Queue()
        self._thread = None
        self._started = False
        self._exhausted = False
        self._error = None
    def _run(self):
        _generator_state.current = self
        func_env = Environment(parent=self.func.env)
        func_env.variables.update(self.env_vars)
        try:
            self.evaluator._execute_block(self.func.body, func_env)
        except ReturnSignal:
            pass
        except Exception as e:
            self._error = e
        finally:
            _generator_state.current = None
        self._yield_queue.put(None)
    def __iter__(self): return self
    def __next__(self):
        if self._exhausted:
            raise StopIteration
        if not self._started:
            self._started = True
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        else:
            self._next_queue.put(None)
        value = self._yield_queue.get()
        if value is None:
            self._exhausted = True
            if self._error:
                raise self._error
            raise StopIteration
        return value
    def __repr__(self):
        return f"<PyLuaGenerator '{self.func.name}'>"

# async def _run_pylua_async(func, env_vars, evaluator):
async def _run_pylua_async(func, env_vars, evaluator):

    """Drive an async PyLua function as a native Python coroutine.
    The body runs synchronously when driven by asyncio.run().
    When _eval_await is called inside, it detects the running event loop
    and resolves awaitables via a thread pool."""
    old = getattr(_async_state, 'current', None)
    _async_state.current = True
    func_env = Environment(parent=func.env)
    func_env.variables.update(env_vars)
    try:
        evaluator._execute_block(func.body, func_env)
    except ReturnSignal as rs:
        return rs.value
    finally:
        _async_state.current = old
    return None

# ==================== EXCEPTIONS ====================
# Phase 1 fix: PyLua exceptions inherit from both PyLuaException AND the
# corresponding Python exception, so Python libraries that catch
# ValueError/TypeError/etc. will properly catch PyLua-raised exceptions.
class PyLuaException(Exception):
    def __init__(self, message, type_name="PyLuaException", line=None, col=None):
        super().__init__(message)
        self.message = message; self.type_name = type_name
        self.line = line; self.col = col

class ValueError_(ValueError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        ValueError.__init__(self, message)
        PyLuaException.__init__(self, message, "ValueError", line, col)

class TypeError_(TypeError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        TypeError.__init__(self, message)
        PyLuaException.__init__(self, message, "TypeError", line, col)

class IndexError_(IndexError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        IndexError.__init__(self, message)
        PyLuaException.__init__(self, message, "IndexError", line, col)

class KeyError_(KeyError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        KeyError.__init__(self, message)
        PyLuaException.__init__(self, message, "KeyError", line, col)

class NameError_(NameError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        NameError.__init__(self, message)
        PyLuaException.__init__(self, message, "NameError", line, col)

class ZeroDivisionError_(ZeroDivisionError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        ZeroDivisionError.__init__(self, message)
        PyLuaException.__init__(self, message, "ZeroDivisionError", line, col)

class RuntimeError_(RuntimeError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        RuntimeError.__init__(self, message)
        PyLuaException.__init__(self, message, "RuntimeError", line, col)

class ImportError_(ImportError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        ImportError.__init__(self, message)
        PyLuaException.__init__(self, message, "ImportError", line, col)

class AttributeError_(AttributeError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        AttributeError.__init__(self, message)
        PyLuaException.__init__(self, message, "AttributeError", line, col)

class StopIteration_(StopIteration, PyLuaException):
    def __init__(self, message="", line=None, col=None):
        StopIteration.__init__(self, message)
        PyLuaException.__init__(self, message, "StopIteration", line, col)

class FileNotFoundError_(FileNotFoundError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        FileNotFoundError.__init__(self, message)
        PyLuaException.__init__(self, message, "FileNotFoundError", line, col)

class OSError_(OSError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        OSError.__init__(self, message)
        PyLuaException.__init__(self, message, "OSError", line, col)

class NotImplementedError_(NotImplementedError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        NotImplementedError.__init__(self, message)
        PyLuaException.__init__(self, message, "NotImplementedError", line, col)

class OverflowError_(OverflowError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        OverflowError.__init__(self, message)
        PyLuaException.__init__(self, message, "OverflowError", line, col)

class AssertionError_(AssertionError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        AssertionError.__init__(self, message)
        PyLuaException.__init__(self, message, "AssertionError", line, col)

class StopAsyncIteration_(StopAsyncIteration, PyLuaException):
    def __init__(self, message="", line=None, col=None):
        StopAsyncIteration.__init__(self, message)
        PyLuaException.__init__(self, message, "StopAsyncIteration", line, col)

EXCEPTION_TYPES = {
    'ValueError': ValueError_, 'TypeError': TypeError_, 'IndexError': IndexError_,
    'KeyError': KeyError_, 'NameError': NameError_, 'ZeroDivisionError': ZeroDivisionError_,
    'RuntimeError': RuntimeError_, 'ImportError': ImportError_, 'PyLuaException': PyLuaException,
    'AttributeError': AttributeError_, 'StopIteration': StopIteration_,
    'FileNotFoundError': FileNotFoundError_, 'OSError': OSError_,
    'NotImplementedError': NotImplementedError_, 'OverflowError': OverflowError_,
    'AssertionError': AssertionError_, 'StopAsyncIteration': StopAsyncIteration_,
}

def report_error(err_type, message, line=None, col=None, file=None,
                 source=None, filename=None, call_stack=None, exception=None):
    """Format an error with full context (filename, source line, caret, call
    stack) and emit it either to the CLI (stderr) or to a wx GUI window,
    depending on the configured display mode.

    Parameters
    ----------
    err_type : str           e.g. "SyntaxError", "NameError"
    message : str             the error message
    line, col : int | None    1-based source location
    file : file-like | None   destination for CLI mode; defaults to the current
                              sys.stderr (resolved at call time so reassigning
                              sys.stderr during tests still works)
    source : str | None       the full source text of the offending file (used
                              to render the offending line and caret)
    filename : str | None     file the error occurred in
    call_stack : list | None  list of frame dicts captured by the evaluator;
                              the first frame is the innermost
    exception : BaseException | None  the underlying exception object, kept so
                              the GUI can render a Python-style traceback too
    """
    text = _format_error_context(err_type, message, line, col,
                                 source=source, filename=filename,
                                 call_stack=call_stack, exception=exception)
    if _error_display_mode == 'wx':
        _show_wx_error(text)
    else:
        # Resolve sys.stderr at call time so test harnesses that redirect it
        # (and any caller that swaps stderr after import) still see output.
        out = file if file is not None else sys.stderr
        print(text, file=out)

# ==================== ERROR REPORTING (with context) ====================
# Selectable error display modes:
#   'cli' (default) — errors are printed to stderr
#   'wx'             — errors are shown in a wxPython window whose text is
#                      trivially selectable and copyable (Edit -> Copy, or
#                      Ctrl+A then Ctrl+C), as an alternative to the CLI.
_error_display_mode = 'cli'

def set_error_display_mode(mode):
    """Set the error display mode globally.

    Accepts 'cli' (default) or 'wx'. Unknown values fall back to 'cli'.
    """
    global _error_display_mode
    _error_display_mode = mode if mode in ('cli', 'wx') else 'cli'

def get_error_display_mode():
    return _error_display_mode

def _get_source_line(source, line):
    """Return the 1-based source line, or None if unavailable."""
    if not source or line is None or line < 1:
        return None
    lines = source.splitlines()
    if 1 <= line <= len(lines):
        return lines[line - 1]
    return None

def _format_caret(col, line_text):
    """Build a caret line (spaces + '^') aligned under the offending column.

    Tabs in the source line are expanded to 8-column tab stops so the caret
    lines up correctly under a tab-indented line.
    """
    if col is None or col < 1:
        return None
    target = col - 1  # 1-based -> 0-based
    expanded = []
    visual = 0
    for ch in line_text:
        if visual >= target:
            break
        if ch == '\t':
            step = 8 - (visual % 8)
            expanded.append(' ' * step)
            visual += step
        else:
            expanded.append(ch)
            visual += 1
    prefix = ''.join(expanded)
    return prefix + '^'

def _format_error_context(err_type, message, line=None, col=None,
                          source=None, filename=None, call_stack=None,
                          exception=None):
    """Build the full, copy-paste-friendly error text.

    Layout (only sections with content are emitted):
      File "<path>", line N, col C
        <source line>
                       ^      (caret pointing at the column, when col is known)
      <err_type>: <message>

      Traceback (most recent call last):    (only when call_stack is non-empty)
        File "<path>", line N, in <name>
        ...
      <err_type>: <message>
    """
    parts = []
    # Header: location + offending source line + caret
    if line is not None:
        loc_file = filename if filename else "<stdin>"
        if col is not None:
            parts.append(f'  File "{loc_file}", line {line}, col {col}')
        else:
            parts.append(f'  File "{loc_file}", line {line}')
        if source:
            line_text = _get_source_line(source, line)
            if line_text is not None:
                parts.append('    ' + line_text)
                caret = _format_caret(col, line_text)
                if caret:
                    parts.append('    ' + caret)
    parts.append(f"{err_type}: {message}")
    # PyLua call stack
    if call_stack:
        parts.append("")
        parts.append("Traceback (most recent call last):")
        for frame in call_stack:
            f_name = frame.get('name', '<unknown>')
            f_file = frame.get('filename', '<stdin>')
            f_line = frame.get('line', 0)
            parts.append(f'  File "{f_file}", line {f_line}, in {f_name}')
        parts.append(f"{err_type}: {message}")
    # Python-level traceback for unexpected host exceptions only.
    # PyLuaException subclasses are *expected* interpreter errors (NameError,
    # TypeError_, etc.) and already carry a useful location + (optionally) a
    # PyLua call stack, so we suppress the noisy host traceback for them.
    # LexerError and ParseError also surface here as SyntaxErrors — they are
    # expected too, with their own location, so we suppress them as well.
    _expected_types = (PyLuaException, LexerError, ParseError)
    if exception is not None and not call_stack and not isinstance(exception, _expected_types):
        try:
            import traceback as _tb
            tb_text = ''.join(_tb.format_exception(type(exception),
                                                    exception,
                                                    exception.__traceback__))
            # Strip the trailing final exception line (we already wrote it)
            tb_lines = tb_text.rstrip().splitlines()
            if tb_lines:
                parts.append("")
                parts.append("Python traceback (most recent call last):")
                for tl in tb_lines[:-1]:
                    parts.append(tl)
        except Exception:
            pass
    return "\n".join(parts)

def _show_wx_error(text):
    """Display the formatted error text in a wxPython window.

    The window contains a read-only TextCtrl pre-populated with the error and
    selected so the user can immediately copy it with Ctrl+C; an explicit
    "Copy to Clipboard" button is also provided as a fallback. If wxPython is
    not available, falls back to printing to stderr.
    """
    try:
        import wx
    except ImportError:
        print(text, file=sys.stderr)
        return
    try:
        app = wx.App(False)
        app.SetExitOnFrameDelete(True)
        frame = wx.Frame(None, title="PyLua Error", size=(720, 460))
        panel = wx.Panel(frame)
        sizer = wx.BoxSizer(wx.VERTICAL)
        info = wx.StaticText(panel, label="An error occurred while running the script:")
        sizer.Add(info, 0, wx.ALL | wx.EXPAND, 8)
        text_ctrl = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_READONLY
                                | wx.TE_RICH | wx.TE_DONTWRAP)
        text_ctrl.SetValue(text)
        # Pre-select all so Ctrl+C works immediately; the explicit button below
        # is a discoverable fallback for users unfamiliar with the shortcut.
        text_ctrl.SetFocus()
        text_ctrl.SelectAll()
        monospace = wx.Font(10, wx.FONTFAMILY_MODERN, wx.FONTSTYLE_NORMAL,
                            wx.FONTWEIGHT_NORMAL)
        text_ctrl.SetFont(monospace)
        sizer.Add(text_ctrl, 1, wx.ALL | wx.EXPAND, 8)
        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        copy_btn = wx.Button(panel, label="Copy to Clipboard")
        close_btn = wx.Button(panel, label="Close")

        def on_copy(event):
            if wx.TheClipboard.Open():
                wx.TheClipboard.SetData(wx.TextDataObject(text))
                wx.TheClipboard.Close()
                copy_btn.SetLabel("Copied!")
            else:
                wx.MessageBox("Could not open the clipboard.", "Error",
                              wx.ICON_ERROR)

        def on_close(event):
            frame.Close()

        copy_btn.Bind(wx.EVT_BUTTON, on_copy)
        close_btn.Bind(wx.EVT_BUTTON, on_close)
        btn_sizer.Add(copy_btn, 0, wx.RIGHT, 8)
        btn_sizer.Add(close_btn, 0)
        sizer.Add(btn_sizer, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        panel.SetSizer(sizer)
        frame.Centre()
        frame.Show(True)
        app.MainLoop()
    except Exception as e:
        # Any failure inside the GUI path must still surface the error text.
        print(text, file=sys.stderr)
        print(f"\n(PyLua: could not show wx error window: {e})", file=sys.stderr)

# ==================== LEXER ====================
class LexerError(Exception):
    __slots__ = ('message', 'line', 'col')
    def __init__(self, message, line, col): self.message = message; self.line = line; self.col = col
    def __str__(self): return f"PyLuaSyntaxError: {self.message}\n  Line {self.line}, Col {self.col}"

_SINGLE_CHAR_TOKENS = {
    '+': TokenType.PLUS, '-': TokenType.MINUS, '*': TokenType.STAR,
    '/': TokenType.SLASH, '%': TokenType.MOD, '=': TokenType.EQ,
    '<': TokenType.LT, '>': TokenType.GT, '(': TokenType.LPAREN,
    ')': TokenType.RPAREN, '[': TokenType.LBRACKET, ']': TokenType.RBRACKET,
    '{': TokenType.LBRACE, '}': TokenType.RBRACE, ',': TokenType.COMMA,
    '.': TokenType.DOT, ':': TokenType.COLON, '|': TokenType.BITWISE_OR,
    '@': TokenType.MATMUL,
}
_OPEN_BRACKETS = {TokenType.LPAREN, TokenType.LBRACKET, TokenType.LBRACE}
_CLOSE_BRACKETS = {TokenType.RPAREN, TokenType.RBRACKET, TokenType.RBRACE}

class Lexer:
    __slots__ = ('source', 'filename', 'pos', 'line', 'col', 'tokens', 'bracket_depth')
    def __init__(self, source, filename="<stdin>"):
        self.source = source; self.filename = filename; self.pos = 0; self.line = 1; self.col = 1
        self.tokens = []; self.bracket_depth = 0
    def peek(self, offset=0):
        idx = self.pos + offset
        return self.source[idx] if idx < len(self.source) else '\0'
    def advance(self):
        ch = self.source[self.pos]; self.pos += 1
        if ch == '\n': self.line += 1; self.col = 1
        else: self.col += 1
        return ch
    def skip_whitespace_and_comments(self):
        source = self.source; n = len(source); pos = self.pos
        while pos < n:
            ch = source[pos]
            if ch in ' \t\r': pos += 1; self.col += 1
            elif ch == '#':
                nl = source.find('\n', pos)
                if nl == -1: self.pos = n; self.col += (n - pos); return
                self.col += (nl - pos); pos = nl
            else: break
        self.pos = pos
    def read_string(self, quote_char):
        start_line = self.line; start_col = self.col; self.advance()
        parts = []; current_literal = ""; source = self.source; n = len(source)
        while self.pos < n:
            ch = source[self.pos]
            if ch == '\\':
                self.advance()
                if self.pos >= n: break
                next_ch = source[self.pos]
                if next_ch == 'n': current_literal += '\n'; self.advance()
                elif next_ch == 't': current_literal += '\t'; self.advance()
                elif next_ch == '\\': current_literal += '\\'; self.advance()
                elif next_ch == '$': current_literal += '$'; self.advance()
                elif next_ch == quote_char: current_literal += quote_char; self.advance()
                elif next_ch == '{':
                    current_literal += '${'; self.advance()
                    depth = 1
                    while self.pos < n and depth > 0:
                        c = source[self.pos]
                        if c == '{': depth += 1
                        elif c == '}': depth -= 1
                        current_literal += self.advance()
                else: current_literal += next_ch; self.advance()
            elif ch == '$' and self.peek(1) == '{':
                if current_literal: parts.append(('literal', current_literal)); current_literal = ""
                self.advance(); self.advance()
                expr_str = ""; brace_count = 1
                while self.pos < n and brace_count > 0:
                    c = source[self.pos]
                    if c == '{': brace_count += 1
                    elif c == '}':
                        brace_count -= 1
                        if brace_count == 0: self.advance(); break
                    expr_str += self.advance()
                parts.append(('interp', expr_str.strip()))
            elif ch == quote_char: self.advance(); break
            elif ch == '\n': raise LexerError("Unterminated string", start_line, start_col)
            else: current_literal += self.advance()
        if current_literal: parts.append(('literal', current_literal))
        return parts
    def read_raw_string(self, quote_char):
        start_line = self.line; start_col = self.col; self.advance()
        current_literal = ""; source = self.source; n = len(source)
        while self.pos < n:
            ch = source[self.pos]
            if ch == quote_char: self.advance(); break
            elif ch == '\n': raise LexerError("Unterminated raw string", start_line, start_col)
            else: current_literal += self.advance()
        return [('literal', current_literal)]
    def read_raw_multiline_string(self):
        self.advance(); self.advance(); self.advance()
        current_literal = ""; source = self.source; n = len(source); q = '"'
        while self.pos < n:
            if (source[self.pos] == q and self.pos + 2 < n and source[self.pos+1] == q and source[self.pos+2] == q):
                self.advance(); self.advance(); self.advance(); break
            current_literal += self.advance()
        return [('literal', current_literal)]
    def read_multiline_string(self):
        start_line = self.line; start_col = self.col
        self.advance(); self.advance(); self.advance()
        parts = []; current_literal = ""; source = self.source; n = len(source)
        while self.pos < n:
            if (source[self.pos] == '"' and self.pos + 2 < n and source[self.pos+1] == '"' and source[self.pos+2] == '"'):
                self.advance(); self.advance(); self.advance(); break
            ch = source[self.pos]
            if ch == '\\':
                self.advance()
                if self.pos >= n: break
                next_ch = source[self.pos]
                if next_ch == 'n': current_literal += '\n'; self.advance()
                elif next_ch == 't': current_literal += '\t'; self.advance()
                elif next_ch == '\\': current_literal += '\\'; self.advance()
                elif next_ch == '$': current_literal += '$'; self.advance()
                elif next_ch == '"': current_literal += '"'; self.advance()
                elif next_ch == '{':
                    current_literal += '${'; self.advance()
                    depth = 1
                    while self.pos < n and depth > 0:
                        c = source[self.pos]
                        if c == '{': depth += 1
                        elif c == '}': depth -= 1
                        current_literal += self.advance()
                else: current_literal += next_ch; self.advance()
            elif ch == '$' and self.peek(1) == '{':
                if current_literal: parts.append(('literal', current_literal)); current_literal = ""
                self.advance(); self.advance()
                expr_str = ""; brace_count = 1
                while self.pos < n and brace_count > 0:
                    c = source[self.pos]
                    if c == '{': brace_count += 1
                    elif c == '}':
                        brace_count -= 1
                        if brace_count == 0: self.advance(); break
                    expr_str += self.advance()
                parts.append(('interp', expr_str.strip()))
            else: current_literal += self.advance()
        if current_literal: parts.append(('literal', current_literal))
        return parts

    # ---------------- BASIC dialect helpers (added by patch.py) ----------------
    def _strip_line_comments(self):
        """Blank REM comments (whole-word, string-aware), preserving offsets.

        v2: recognises REM at line start OR as a trailing comment after any
        expression, as long as it is a whole word (not part of an identifier
        like REMOVE) and not inside a string literal. String state (double,
        single, triple-double) is tracked so REM inside strings is left alone.
        Blanking replaces comment chars with spaces (same length, same
        newlines) so line/column numbers stay exact.
        """
        source = self.source
        n = len(source)
        if 'rem' not in source.lower():
            return
        out = list(source)
        in_string = None  # None | '"' | "'" | '\"\"\"'
        i = 0
        while i < n:
            ch = source[i]
            # --- string state transitions ---
            if in_string is None:
                if ch == '"':
                    if (i + 2 < n and source[i+1] == '"' and source[i+2] == '"'):
                        in_string = '"""'
                        i += 3
                        continue
                    in_string = '"'
                    i += 1
                    continue
                if ch == "'":
                    in_string = "'"
                    i += 1
                    continue
            elif in_string == '"""':
                if (ch == '"' and i + 2 < n
                        and source[i+1] == '"' and source[i+2] == '"'):
                    in_string = None
                    i += 3
                    continue
                i += 1
                continue
            else:  # single or double quoted
                if ch == '\\':
                    i += 2
                    continue
                if ch == in_string:
                    in_string = None
                    i += 1
                    continue
                i += 1
                continue
            # --- NORMAL state: look for whole-word REM ---
            if ((ch == 'R' or ch == 'r') and i + 2 < n
                    and (source[i+1] == 'E' or source[i+1] == 'e')
                    and (source[i+2] == 'M' or source[i+2] == 'm')):
                prev_ch = source[i-1] if i > 0 else ''
                prev_ok = (prev_ch == '') or not (prev_ch.isalnum() or prev_ch == '_')
                nxt_idx = i + 3
                nxt_ch = source[nxt_idx] if nxt_idx < n else ''
                next_ok = (nxt_ch == '') or not (nxt_ch.isalnum() or nxt_ch == '_')
                if prev_ok and next_ok:
                    k = i
                    while k < n and source[k] != '\n':
                        out[k] = ' '
                        k += 1
                    i = k
                    continue
            i += 1
        new_source = ''.join(out)
        if new_source != source:
            self.source = new_source

    def _remap_identifier(self, ident):
        """Map a non-native identifier to (TokenType, origin_tag) or None.
        Only remaps if the identifier is fully uppercase (e.g., 'SUB', 'IF')
        to avoid breaking lowercase member access like `obj.sub()`."""
        if ident != ident.upper():
            return None
        lower = ident.lower()
        canonical = BASIC_ALIASES.get(lower)
        if canonical is None:
            return None
        origin = None
        if lower == 'next':
            origin = 'next'
        elif lower == 'exit':
            origin = 'exit'
        elif lower == 'select':
            origin = 'select'
        return (KEYWORDS[canonical], origin)

    def _coalesce_basic(self, tokens):
        """Merge same-line multi-word BASIC constructs in the token stream."""
        TT = TokenType
        out = []
        i = 0
        n = len(tokens)
        while i < n:
            tok = tokens[i]
            if i + 1 < n:
                nxt = tokens[i + 1]
                same_line = tok.line == nxt.line

                if tok.tok_type == TT.ELSE and nxt.tok_type == TT.IF and same_line:
                    out.append(Token(TT.ELSEIF, 'elseif', tok.line, tok.col))
                    i += 2
                    continue

                if (tok.tok_type == TT.END and same_line
                        and nxt.tok_type in (TT.IF, TT.WHILE, TT.FOR, TT.DEF,
                                             TT.SWITCH, TT.TRY, TT.CLASS,
                                             TT.WITH, TT.CASE)):
                    out.append(tok)
                    i += 2
                    continue

                if (tok.tok_type == TT.SWITCH
                        and getattr(tok, '_basic_select', False)
                        and nxt.tok_type == TT.CASE and same_line):
                    out.append(tok)
                    i += 2
                    continue

                if tok.tok_type == TT.CASE and nxt.tok_type == TT.ELSE and same_line:
                    out.append(Token(TT.DEFAULT, 'default', tok.line, tok.col))
                    i += 2
                    continue

                if (tok.tok_type == TT.BREAK
                        and getattr(tok, '_basic_exit', False)
                        and nxt.tok_type in (TT.FOR, TT.WHILE, TT.DO) and same_line):
                    out.append(tok)
                    i += 2
                    continue

                if (tok.tok_type == TT.BREAK
                        and getattr(tok, '_basic_exit', False)
                        and nxt.tok_type == TT.DEF and same_line):
                    out.append(Token(TT.RETURN, 'return', tok.line, tok.col))
                    i += 2
                    continue

                if (tok.tok_type == TT.END
                        and getattr(tok, '_basic_next', False)
                        and nxt.tok_type == TT.IDENTIFIER and same_line):
                    out.append(tok)
                    i += 2
                    continue

            out.append(tok)
            i += 1
        return out
    # ---------------- end BASIC dialect helpers ----------------

    def tokenize(self):
        # BASIC: strip REM comments before scanning any character.
        self._strip_line_comments()
        self.tokens = []; tokens = self.tokens; source = self.source; n = len(source)
        while self.pos < n:
            self.skip_whitespace_and_comments()
            if self.pos >= n: break
            ch = source[self.pos]; line = self.line; col = self.col
            if ch == '\n':
                self.advance()
                if self.bracket_depth == 0: tokens.append(Token(TokenType.NEWLINE, '\n', line, col))
                continue
            if ch.isdigit():
                start = self.pos; is_float = False
                while self.pos < n:
                    c = source[self.pos]
                    if c.isdigit(): self.pos += 1; self.col += 1
                    elif c == '.':
                        nxt = source[self.pos+1] if self.pos+1 < n else '\0'
                        if nxt == '.' or nxt == '\0' or not nxt.isdigit(): break
                        is_float = True; self.pos += 1; self.col += 1
                    else: break
                if self.pos < n and source[self.pos] in 'eE':
                    is_float = True; self.pos += 1; self.col += 1
                    if self.pos < n and source[self.pos] in '+-': self.pos += 1; self.col += 1
                    while self.pos < n and source[self.pos].isdigit(): self.pos += 1; self.col += 1
                num_str = source[start:self.pos]
                if is_float: tokens.append(Token(TokenType.FLOAT, float(num_str), line, col))
                else: tokens.append(Token(TokenType.INTEGER, int(num_str), line, col))
                continue
            if ch == '"' or ch == "'":
                is_raw = False
                if (tokens and tokens[-1].tok_type == TokenType.IDENTIFIER and tokens[-1].value == 'r'):
                    is_raw = True; tokens.pop()
                if ch == '"' and self.peek(1) == '"' and self.peek(2) == '"':
                    if is_raw: parts = self.read_raw_multiline_string()
                    else: parts = self.read_multiline_string()
                    tokens.append(Token(TokenType.MULTILINE_STRING, parts, line, col))
                else:
                    if is_raw: parts = self.read_raw_string(ch)
                    else: parts = self.read_string(ch)
                    tokens.append(Token(TokenType.STRING, parts, line, col))
                continue
            if ch.isalpha() or ch == '_':
                start = self.pos
                while self.pos < n:
                    c = source[self.pos]
                    if c.isalnum() or c == '_': self.pos += 1; self.col += 1
                    else: break
                ident = source[start:self.pos]
                # 1) Native PyLua keyword (lowercase only) wins.
                token_type = KEYWORDS.get(ident)
                origin = None
                if token_type is None:
                    # 2) BASIC alias (case-insensitive) with next() guard.
                    remapped = self._remap_identifier(ident)
                    if remapped is not None:
                        lowered = ident.lower()
                        if lowered == 'next':
                            nxt_ch = source[self.pos:self.pos+1]
                            at_start = (not tokens
                                        or tokens[-1].tok_type in _STATEMENT_START_TOKENS)
                            if nxt_ch == '(' or not at_start:
                                remapped = None
                        if remapped is not None:
                            token_type, origin = remapped
                if token_type is None:
                    token_type = TokenType.IDENTIFIER
                tok = Token(token_type, ident, line, col)
                if origin == 'next':
                    tok._basic_next = True
                elif origin == 'exit':
                    tok._basic_exit = True
                elif origin == 'select':
                    tok._basic_select = True
                tokens.append(tok)
                continue
            if self.pos + 3 <= n and source[self.pos:self.pos+3] == '//=':
                self.pos += 3; self.col += 3; tokens.append(Token(TokenType.FLOOR_DIV_EQ, '//=', line, col)); continue
            if self.pos + 2 <= n:
                two = source[self.pos:self.pos+2]
                if two == '**': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.POWER, '**', line, col)); continue
                elif two == '//': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.FLOOR_DIV, '//', line, col)); continue
                elif two == '..': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.RANGE, '..', line, col)); continue
                elif two == '==': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.EQEQ, '==', line, col)); continue
                elif two == '!=': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.NE, '!=', line, col)); continue
                elif two == '<=': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.LTE, '<=', line, col)); continue
                elif two == '>=': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.GTE, '>=', line, col)); continue
                elif two == '+=': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.PLUS_EQ, '+=', line, col)); continue
                elif two == '-=': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.MINUS_EQ, '-=', line, col)); continue
                elif two == '*=': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.STAR_EQ, '*=', line, col)); continue
                elif two == '/=': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.SLASH_EQ, '/=', line, col)); continue
                elif two == '%=': self.pos += 2; self.col += 2; tokens.append(Token(TokenType.MOD_EQ, '%=', line, col)); continue
            tt = _SINGLE_CHAR_TOKENS.get(ch)
            if tt is not None:
                self.pos += 1; self.col += 1
                if tt in _OPEN_BRACKETS: self.bracket_depth += 1
                elif tt in _CLOSE_BRACKETS: self.bracket_depth = max(0, self.bracket_depth - 1)
                tokens.append(Token(tt, ch, line, col)); continue
            raise LexerError(f"Unexpected character: {ch!r}", line, col)
        # BASIC: coalesce same-line multi-word constructs.
        tokens = self._coalesce_basic(tokens)
        tokens.append(Token(TokenType.EOF, None, self.line, self.col))
        return tokens

# ==================== PARSER ====================
class ParseError(Exception):
    __slots__ = ('message', 'line', 'col')
    def __init__(self, message, token=None):
        self.message = message
        if token: self.line = token.line; self.col = token.col
        else: self.line = 0; self.col = 0
    def __str__(self): return f"PyLuaSyntaxError: {self.message}\n  Line {self.line}, Col {self.col}"

class Parser:
    __slots__ = ('tokens', 'pos', 'filename', 'source', 'no_ternary')
    def __init__(self, tokens, filename="<stdin>", source=""):
        self.tokens = tokens; self.pos = 0; self.filename = filename; self.source = source; self.no_ternary = False
    def current(self): return self.tokens[self.pos]
    def peek(self, offset=1):
        idx = self.pos + offset
        return self.tokens[idx] if idx < len(self.tokens) else self.tokens[-1]
    def advance(self): tok = self.tokens[self.pos]; self.pos += 1; return tok
    def expect(self, token_type):
        tok = self.tokens[self.pos]
        if tok.tok_type != token_type: raise ParseError(f"Expected {token_type.name}, got {tok.tok_type.name} ({tok.value!r})", tok)
        self.pos += 1; return tok
    def match(self, *token_types): return self.tokens[self.pos].tok_type in token_types
    def skip_newlines(self):
        tokens = self.tokens; pos = self.pos; n = len(tokens)
        while pos < n and tokens[pos].tok_type == TokenType.NEWLINE: pos += 1
        self.pos = pos
    def parse(self):
        statements = []; self.skip_newlines(); tokens = self.tokens
        while tokens[self.pos].tok_type != TokenType.EOF:
            stmt = self.parse_statement()
            if stmt: statements.append(stmt)
            self.skip_newlines()
        return statements
    def parse_statement(self):
        tok = self.tokens[self.pos]; tt = tok.tok_type
        if tt == TokenType.IF: return self.parse_if()
        elif tt == TokenType.WHILE: return self.parse_while()
        elif tt == TokenType.FOR: return self.parse_for()
        elif tt == TokenType.DEF: return self.parse_function_def()
        elif tt == TokenType.ASYNC:
            if self.peek().tok_type == TokenType.DEF:
                self.pos += 1
                func_def = self.parse_function_def()
                func_def.is_async = True
                return func_def
            # Fall through to expression if not 'async def'
        elif tt == TokenType.CLASS: return self.parse_class_def()
        elif tt == TokenType.SWITCH: return self.parse_switch()
        elif tt == TokenType.TRY: return self.parse_try()
        elif tt == TokenType.RAISE: return self.parse_raise()
        elif tt == TokenType.IMPORT: return self.parse_import()
        elif tt == TokenType.FROM: return self.parse_from_import()
        elif tt == TokenType.WITH: return self.parse_with()
        elif tt == TokenType.YIELD: return self.parse_yield()
        elif tt == TokenType.ASSERT: return self.parse_assert()
        elif tt == TokenType.PASS: self.pos += 1; return PassStatement(line=tok.line, col=tok.col)
        elif tt == TokenType.BREAK: self.pos += 1; return BreakStatement(line=tok.line, col=tok.col)
        elif tt == TokenType.CONTINUE: self.pos += 1; return ContinueStatement(line=tok.line, col=tok.col)
        elif tt == TokenType.RETURN: return self.parse_return()
        elif tt == TokenType.NEWLINE: self.pos += 1; return None
        elif tt == TokenType.MATMUL: return self.parse_decorated()
        return self.parse_expr_or_assignment()
    def parse_decorated(self):
        """Parse @decorator syntax followed by def or class."""
        tok = self.tokens[self.pos]
        decorators = []
        while self.tokens[self.pos].tok_type == TokenType.MATMUL:
            self.pos += 1
            decorator_expr = self.parse_postfix()
            decorators.append(decorator_expr)
            self.skip_newlines()
        tt = self.tokens[self.pos].tok_type
        if tt == TokenType.DEF:
            func_def = self.parse_function_def()
            func_def.decorators = decorators
            return func_def
        elif tt == TokenType.CLASS:
            class_def = self.parse_class_def()
            class_def.decorators = decorators
            return class_def
        else:
            raise ParseError("Expected def or class after decorator", self.tokens[self.pos])
    def parse_with(self):
        tok = self.tokens[self.pos]; self.pos += 1
        item_expr = self.parse_expression()
        var_name = None
        if self.tokens[self.pos].tok_type == TokenType.AS:
            self.pos += 1
            var_name = self.expect(TokenType.IDENTIFIER).value
        self.expect(TokenType.DO)
        body = self.parse_block_until(TokenType.END)
        self.expect(TokenType.END)
        return WithStatement(item_expr=item_expr, var_name=var_name, body=body, line=tok.line, col=tok.col)
    def parse_yield(self):
        tok = self.tokens[self.pos]; self.pos += 1
        if self.tokens[self.pos].tok_type == TokenType.FROM:
            self.pos += 1
            expr = self.parse_expression()
            return YieldFromStatement(value=expr, line=tok.line, col=tok.col)
        if self.tokens[self.pos].tok_type in (TokenType.NEWLINE, TokenType.EOF, TokenType.END,
                                               TokenType.ELSEIF, TokenType.ELSE, TokenType.CASE,
                                               TokenType.DEFAULT, TokenType.CATCH, TokenType.FINALLY):
            return YieldStatement(value=None, line=tok.line, col=tok.col)
        expr = self.parse_expression()
        return YieldStatement(value=expr, line=tok.line, col=tok.col)
    def parse_assert(self):
        tok = self.tokens[self.pos]; self.pos += 1
        expr = self.parse_expression()
        msg = None
        if self.tokens[self.pos].tok_type == TokenType.COMMA:
            self.pos += 1
            msg = self.parse_expression()
        return AssertStatement(expr=expr, msg=msg, line=tok.line, col=tok.col)
    def parse_expr_or_assignment(self):
        tok = self.tokens[self.pos]; expr = self.parse_expression(); tt = self.tokens[self.pos].tok_type
        if tt == TokenType.COMMA:
            targets = [expr]
            while self.tokens[self.pos].tok_type == TokenType.COMMA:
                self.pos += 1; targets.append(self.parse_expression())
            if self.tokens[self.pos].tok_type == TokenType.EQ:
                self.pos += 1; values = self.parse_value_list()
                return Assignment(targets=targets, values=values, line=tok.line, col=tok.col)
            else: raise ParseError("Expected '=' after multiple assignment targets", self.tokens[self.pos])
        if tt == TokenType.EQ:
            self.pos += 1; targets = [expr]; values = self.parse_value_list()
            return Assignment(targets=targets, values=values, line=tok.line, col=tok.col)
        if tt in (TokenType.PLUS_EQ, TokenType.MINUS_EQ, TokenType.STAR_EQ, TokenType.SLASH_EQ, TokenType.FLOOR_DIV_EQ, TokenType.MOD_EQ):
            op_tok = self.tokens[self.pos]; self.pos += 1; value = self.parse_expression()
            op_map = {TokenType.PLUS_EQ: '+', TokenType.MINUS_EQ: '-', TokenType.STAR_EQ: '*', TokenType.SLASH_EQ: '/', TokenType.FLOOR_DIV_EQ: '//', TokenType.MOD_EQ: '%'}
            return CompoundAssignment(target=expr, op=op_map[op_tok.tok_type], value=value, line=tok.line, col=tok.col)
        return ExprStatement(expr=expr, line=tok.line, col=tok.col)
    def parse_value_list(self):
        values = [self.parse_expression()]
        while self.tokens[self.pos].tok_type == TokenType.COMMA: self.pos += 1; values.append(self.parse_expression())
        return values
    def parse_return(self):
        tok = self.tokens[self.pos]; self.pos += 1; tt = self.tokens[self.pos].tok_type
        if tt in (TokenType.NEWLINE, TokenType.EOF, TokenType.END): return ReturnStatement(value=None, line=tok.line, col=tok.col)
        first_expr = self.parse_expression()
        if self.tokens[self.pos].tok_type == TokenType.COMMA:
            elements = [first_expr]
            while self.tokens[self.pos].tok_type == TokenType.COMMA: self.pos += 1; elements.append(self.parse_expression())
            return ReturnStatement(value=TupleLiteral(elements=elements, line=tok.line, col=tok.col), line=tok.line, col=tok.col)
        return ReturnStatement(value=first_expr, line=tok.line, col=tok.col)
    def parse_if(self):
        tok = self.tokens[self.pos]; self.pos += 1; condition = self.parse_expression(); self.expect(TokenType.THEN)
        then_body = self.parse_block_until(TokenType.ELSEIF, TokenType.ELSE, TokenType.END)
        elseif_clauses = []; else_body = None
        while self.tokens[self.pos].tok_type == TokenType.ELSEIF:
            self.pos += 1; cond = self.parse_expression(); self.expect(TokenType.THEN)
            body = self.parse_block_until(TokenType.ELSEIF, TokenType.ELSE, TokenType.END)
            elseif_clauses.append((cond, body))
        if self.tokens[self.pos].tok_type == TokenType.ELSE: self.pos += 1; else_body = self.parse_block_until(TokenType.END)
        self.expect(TokenType.END)
        return IfStatement(condition=condition, then_body=then_body, elseif_clauses=elseif_clauses, else_body=else_body, line=tok.line, col=tok.col)
    def parse_while(self):
        tok = self.tokens[self.pos]; self.pos += 1; condition = self.parse_expression(); self.expect(TokenType.DO)
        body = self.parse_block_until(TokenType.END); self.expect(TokenType.END)
        return WhileStatement(condition=condition, body=body, line=tok.line, col=tok.col)
    def parse_for(self):
        tok = self.tokens[self.pos]; self.pos += 1
        if self.tokens[self.pos].tok_type == TokenType.IDENTIFIER:
            var_tok = self.tokens[self.pos]; self.pos += 1; tt = self.tokens[self.pos].tok_type
            if tt == TokenType.EQ:
                self.pos += 1; start = self.parse_expression(); self.expect(TokenType.COMMA); end = self.parse_expression()
                step = None
                if self.tokens[self.pos].tok_type == TokenType.COMMA: self.pos += 1; step = self.parse_expression()
                self.expect(TokenType.DO); body = self.parse_block_until(TokenType.END); self.expect(TokenType.END)
                return ForNumericStatement(var_name=var_tok.value, start=start, end=end, step=step, body=body, line=tok.line, col=tok.col)
            elif tt == TokenType.IN:
                self.pos += 1; iterable = self.parse_expression(); self.expect(TokenType.DO)
                body = self.parse_block_until(TokenType.END); self.expect(TokenType.END)
                return ForCollectionStatement(var_names=[var_tok.value], iterable=iterable, body=body, line=tok.line, col=tok.col)
            elif tt == TokenType.COMMA:
                self.pos += 1; second_var = self.expect(TokenType.IDENTIFIER); self.expect(TokenType.IN)
                iterable = self.parse_expression(); self.expect(TokenType.DO)
                body = self.parse_block_until(TokenType.END); self.expect(TokenType.END)
                return ForCollectionStatement(var_names=[var_tok.value, second_var.value], iterable=iterable, body=body, line=tok.line, col=tok.col)
            else: raise ParseError(f"Expected '=', 'in', or ',' after variable name", self.tokens[self.pos])
        else: raise ParseError("Expected identifier after 'for'", self.tokens[self.pos])
    def parse_block_until(self, *end_keywords):
        body = []; self.skip_newlines(); tokens = self.tokens; end_set = end_keywords
        while tokens[self.pos].tok_type not in end_set and tokens[self.pos].tok_type != TokenType.EOF:
            stmt = self.parse_statement()
            if stmt: body.append(stmt)
            self.skip_newlines()
        return body
    def parse_function_def(self):
        tok = self.tokens[self.pos]; self.pos += 1; name_tok = self.expect(TokenType.IDENTIFIER); name = name_tok.value
        self.expect(TokenType.LPAREN); params, defaults, star_param, double_star_param = self.parse_params(); self.expect(TokenType.RPAREN)
        body = self.parse_block_until(TokenType.END); self.expect(TokenType.END)
        return FunctionDef(name=name, params=params, param_defaults=defaults, star_param=star_param,
                           double_star_param=double_star_param, body=body, line=tok.line, col=tok.col)
    def parse_params(self):
        params = []; defaults = {}; star_param = None; double_star_param = None
        if self.tokens[self.pos].tok_type == TokenType.RPAREN: return params, defaults, star_param, double_star_param
        while True:
            tt = self.tokens[self.pos].tok_type
            if tt == TokenType.POWER: self.pos += 1; double_star_param = self.expect(TokenType.IDENTIFIER).value
            elif tt == TokenType.STAR: self.pos += 1; star_param = self.expect(TokenType.IDENTIFIER).value
            elif tt == TokenType.IDENTIFIER:
                param_name = self.tokens[self.pos].value; self.pos += 1; params.append(param_name)
                if self.tokens[self.pos].tok_type == TokenType.EQ: self.pos += 1; defaults[param_name] = self.parse_expression()
            else: break
            if self.tokens[self.pos].tok_type == TokenType.COMMA: self.pos += 1
            else: break
        return params, defaults, star_param, double_star_param
    def parse_class_def(self):
        tok = self.tokens[self.pos]; self.pos += 1; name_tok = self.expect(TokenType.IDENTIFIER); name = name_tok.value
        parents = []
        if self.tokens[self.pos].tok_type == TokenType.EXTENDS:
            self.pos += 1
            parents.append(self.parse_postfix())
            while self.tokens[self.pos].tok_type == TokenType.COMMA:
                self.pos += 1; parents.append(self.parse_postfix())
        methods = []; class_assignments = []; self.skip_newlines()
        tokens = self.tokens
        while tokens[self.pos].tok_type not in (TokenType.END, TokenType.EOF):
            tt = tokens[self.pos].tok_type
            if tt == TokenType.DEF:
                methods.append(self.parse_function_def())
            elif tt == TokenType.ASYNC:
                if self.peek().tok_type == TokenType.DEF:
                    self.pos += 1
                    func_def = self.parse_function_def()
                    func_def.is_async = True
                    methods.append(func_def)
                else:
                    stmt = self.parse_statement()
                    if stmt is not None: class_assignments.append(("__body__", stmt))
            elif tt == TokenType.MATMUL:
                # Decorated method inside class body
                stmt = self.parse_decorated()
                if isinstance(stmt, FunctionDef):
                    methods.append(stmt)
                else:
                    class_assignments.append(("__body__", stmt))
            elif tt == TokenType.NEWLINE:
                self.pos += 1
            elif tt == TokenType.IDENTIFIER and self.peek().tok_type == TokenType.EQ:
                assign_tok = tokens[self.pos]; self.pos += 1
                self.expect(TokenType.EQ)
                value_expr = self.parse_expression()
                class_assignments.append((assign_tok.value, value_expr))
            else:
                stmt = self.parse_statement()
                if stmt is not None:
                    class_assignments.append(("__body__", stmt))
            self.skip_newlines()
        self.expect(TokenType.END)
        return ClassDef(name=name, parents=parents, methods=methods,
                        class_assignments=class_assignments, line=tok.line, col=tok.col)
    def parse_switch(self):
        tok = self.tokens[self.pos]; self.pos += 1; expr = self.parse_expression(); self.skip_newlines()
        cases = []; default_body = None
        while self.tokens[self.pos].tok_type == TokenType.CASE:
            self.pos += 1; case_values = self.parse_case_values()
            body = self.parse_block_until(TokenType.CASE, TokenType.DEFAULT, TokenType.END)
            cases.append((case_values, body)); self.skip_newlines()
        if self.tokens[self.pos].tok_type == TokenType.DEFAULT: self.pos += 1; default_body = self.parse_block_until(TokenType.END)
        self.expect(TokenType.END)
        return SwitchStatement(expr=expr, cases=cases, default_body=default_body, line=tok.line, col=tok.col)
    def parse_case_values(self):
        first = self.parse_expression()
        if self.tokens[self.pos].tok_type == TokenType.RANGE: self.pos += 1; end = self.parse_expression(); return CaseRange(start=first, end=end, line=first.line, col=first.col)
        values = [first]
        while self.tokens[self.pos].tok_type == TokenType.COMMA: self.pos += 1; values.append(self.parse_expression())
        if len(values) > 1: return CaseValueList(values=values, line=first.line, col=first.col)
        return first
    def parse_try(self):
        tok = self.tokens[self.pos]; self.pos += 1
        try_body = self.parse_block_until(TokenType.CATCH, TokenType.FINALLY, TokenType.END)
        catch_clauses = []; finally_body = None
        while self.tokens[self.pos].tok_type == TokenType.CATCH:
            self.pos += 1; exc_type = self.expect(TokenType.IDENTIFIER).value; var_name = None
            if self.tokens[self.pos].tok_type == TokenType.AS: self.pos += 1; var_name = self.expect(TokenType.IDENTIFIER).value
            body = self.parse_block_until(TokenType.CATCH, TokenType.FINALLY, TokenType.END)
            catch_clauses.append((exc_type, var_name, body))
        if self.tokens[self.pos].tok_type == TokenType.FINALLY: self.pos += 1; finally_body = self.parse_block_until(TokenType.END)
        self.expect(TokenType.END)
        return TryStatement(try_body=try_body, catch_clauses=catch_clauses, finally_body=finally_body, line=tok.line, col=tok.col)
    def parse_raise(self):
        tok = self.tokens[self.pos]; self.pos += 1; exception_expr = self.parse_expression()
        return RaiseStatement(exception_expr=exception_expr, line=tok.line, col=tok.col)
    def parse_import(self):
        tok = self.tokens[self.pos]; self.pos += 1; parts = [self.expect(TokenType.IDENTIFIER).value]
        while self.tokens[self.pos].tok_type == TokenType.DOT: self.pos += 1; parts.append(self.expect(TokenType.IDENTIFIER).value)
        module_path = ".".join(parts); alias = None
        if self.tokens[self.pos].tok_type == TokenType.AS: self.pos += 1; alias = self.expect(TokenType.IDENTIFIER).value
        return ImportStatement(module_path=module_path, alias=alias, line=tok.line, col=tok.col)
    def parse_from_import(self):
        tok = self.tokens[self.pos]; self.pos += 1; parts = [self.expect(TokenType.IDENTIFIER).value]
        while self.tokens[self.pos].tok_type == TokenType.DOT: self.pos += 1; parts.append(self.expect(TokenType.IDENTIFIER).value)
        module_path = ".".join(parts); self.expect(TokenType.IMPORT); names = []
        while True:
            name = self.expect(TokenType.IDENTIFIER).value; alias = None
            if self.tokens[self.pos].tok_type == TokenType.AS: self.pos += 1; alias = self.expect(TokenType.IDENTIFIER).value
            names.append((name, alias))
            if self.tokens[self.pos].tok_type == TokenType.COMMA: self.pos += 1
            else: break
        return FromImportStatement(module_path=module_path, names=names, line=tok.line, col=tok.col)
    def parse_expression(self): return self.parse_ternary()
    def parse_ternary(self):
        expr = self.parse_or()
        if not self.no_ternary and self.tokens[self.pos].tok_type == TokenType.IF:
            self.pos += 1; condition = self.parse_or(); self.expect(TokenType.ELSE); false_expr = self.parse_ternary()
            return TernaryExpr(condition=condition, true_expr=expr, false_expr=false_expr, line=expr.line, col=expr.col)
        return expr
    def parse_or(self):
        left = self.parse_and()
        while self.tokens[self.pos].tok_type == TokenType.OR:
            op_tok = self.tokens[self.pos]; self.pos += 1; right = self.parse_and()
            left = LogicalOr(left=left, right=right, line=op_tok.line, col=op_tok.col)
        return left
    def parse_and(self):
        left = self.parse_not()
        while self.tokens[self.pos].tok_type == TokenType.AND:
            op_tok = self.tokens[self.pos]; self.pos += 1; right = self.parse_not()
            left = LogicalAnd(left=left, right=right, line=op_tok.line, col=op_tok.col)
        return left
    def parse_not(self):
        if self.tokens[self.pos].tok_type == TokenType.NOT:
            op_tok = self.tokens[self.pos]; self.pos += 1; operand = self.parse_not()
            return UnaryOp(op='not', operand=operand, line=op_tok.line, col=op_tok.col)
        return self.parse_comparison()
    def parse_comparison(self):
        left = self.parse_in_is()
        while True:
            tt = self.tokens[self.pos].tok_type
            if tt in (TokenType.EQEQ, TokenType.NE, TokenType.LT, TokenType.LTE, TokenType.GT, TokenType.GTE):
                op_tok = self.tokens[self.pos]; self.pos += 1; right = self.parse_in_is()
                left = ComparisonOp(op=op_tok.value, left=left, right=right, line=op_tok.line, col=op_tok.col)
            else: break
        return left
    def parse_bitwise(self):
        left = self.parse_additive()
        while self.tokens[self.pos].tok_type == TokenType.BITWISE_OR:
            op_tok = self.tokens[self.pos]; self.pos += 1; right = self.parse_additive()
            left = BinaryOp(op='|', left=left, right=right, line=op_tok.line, col=op_tok.col)
        return left
    def parse_in_is(self):
        left = self.parse_bitwise(); tt = self.tokens[self.pos].tok_type
        if tt == TokenType.IN:
            op_tok = self.tokens[self.pos]; self.pos += 1; right = self.parse_additive()
            return BinaryOp(op='in', left=left, right=right, line=op_tok.line, col=op_tok.col)
        if tt == TokenType.NOT:
            save_pos = self.pos; self.pos += 1
            if self.tokens[self.pos].tok_type == TokenType.IN:
                self.pos += 1; right = self.parse_additive(); return NotIn(left=left, right=right, line=save_pos, col=0)
            else: self.pos = save_pos
        if tt == TokenType.IS:
            op_tok = self.tokens[self.pos]; self.pos += 1
            if self.tokens[self.pos].tok_type == TokenType.NOT:
                self.pos += 1; right = self.parse_additive(); return IsNot(left=left, right=right, line=op_tok.line, col=op_tok.col)
            else: right = self.parse_additive(); return ComparisonOp(op='is', left=left, right=right, line=op_tok.line, col=op_tok.col)
        return left
    def parse_additive(self):
        left = self.parse_multiplicative()
        while True:
            tt = self.tokens[self.pos].tok_type
            if tt == TokenType.PLUS or tt == TokenType.MINUS:
                op_tok = self.tokens[self.pos]; self.pos += 1; right = self.parse_multiplicative()
                left = BinaryOp(op=op_tok.value, left=left, right=right, line=op_tok.line, col=op_tok.col)
            else: break
        return left
    def parse_multiplicative(self):
        left = self.parse_power()
        while True:
            tt = self.tokens[self.pos].tok_type
            if tt in (TokenType.STAR, TokenType.SLASH, TokenType.FLOOR_DIV, TokenType.MOD, TokenType.MATMUL):
                op_tok = self.tokens[self.pos]; self.pos += 1; right = self.parse_power()
                left = BinaryOp(op=op_tok.value, left=left, right=right, line=op_tok.line, col=op_tok.col)
            else: break
        return left
    def parse_power(self):
        base = self.parse_unary()
        if self.tokens[self.pos].tok_type == TokenType.POWER:
            op_tok = self.tokens[self.pos]; self.pos += 1; exp = self.parse_power()
            return BinaryOp(op='**', left=base, right=exp, line=op_tok.line, col=op_tok.col)
        return base
    def parse_unary(self):
        tt = self.tokens[self.pos].tok_type
        if tt == TokenType.AWAIT:
            tok = self.tokens[self.pos]; self.pos += 1; operand = self.parse_unary()
            return AwaitExpr(expr=operand, line=tok.line, col=tok.col)
        if tt == TokenType.MINUS:
            op_tok = self.tokens[self.pos]; self.pos += 1; operand = self.parse_unary()
            return UnaryOp(op='-', operand=operand, line=op_tok.line, col=op_tok.col)
        if tt == TokenType.PLUS: self.pos += 1; return self.parse_unary()
        return self.parse_postfix()
    def parse_postfix(self):
        expr = self.parse_primary()
        while True:
            tt = self.tokens[self.pos].tok_type
            if tt == TokenType.DOT:
                dot_tok = self.tokens[self.pos]; self.pos += 1; member_tok = self.expect(TokenType.IDENTIFIER)
                expr = MemberAccess(obj=expr, member=member_tok.value, line=dot_tok.line, col=dot_tok.col)
            elif tt == TokenType.LBRACKET:
                bracket_tok = self.tokens[self.pos]; self.pos += 1; start = None; stop = None; step = None
                if self.tokens[self.pos].tok_type == TokenType.COLON:
                    self.pos += 1
                    if self.tokens[self.pos].tok_type not in (TokenType.COLON, TokenType.RBRACKET): stop = self.parse_expression()
                    if self.tokens[self.pos].tok_type == TokenType.COLON:
                        self.pos += 1
                        if self.tokens[self.pos].tok_type != TokenType.RBRACKET: step = self.parse_expression()
                    self.expect(TokenType.RBRACKET)
                    expr = SliceAccess(obj=expr, start=start, stop=stop, step=step, line=bracket_tok.line, col=bracket_tok.col)
                else:
                    first_expr = self.parse_expression()
                    if self.tokens[self.pos].tok_type == TokenType.COLON:
                        self.pos += 1; start = first_expr
                        if self.tokens[self.pos].tok_type not in (TokenType.COLON, TokenType.RBRACKET): stop = self.parse_expression()
                        if self.tokens[self.pos].tok_type == TokenType.COLON:
                            self.pos += 1
                            if self.tokens[self.pos].tok_type != TokenType.RBRACKET: step = self.parse_expression()
                        self.expect(TokenType.RBRACKET)
                        expr = SliceAccess(obj=expr, start=start, stop=stop, step=step, line=bracket_tok.line, col=bracket_tok.col)
                    else:
                        if self.tokens[self.pos].tok_type == TokenType.COMMA:
                            elements = [first_expr]
                            while self.tokens[self.pos].tok_type == TokenType.COMMA:
                                self.pos += 1
                                elements.append(self.parse_expression())
                            self.expect(TokenType.RBRACKET)
                            index_expr = TupleLiteral(elements=elements, line=bracket_tok.line, col=bracket_tok.col)
                            expr = IndexAccess(obj=expr, index=index_expr, line=bracket_tok.line, col=bracket_tok.col)
                        else:
                            self.expect(TokenType.RBRACKET)
                            expr = IndexAccess(obj=expr, index=first_expr, line=bracket_tok.line, col=bracket_tok.col)
            elif tt == TokenType.LPAREN:
                paren_tok = self.tokens[self.pos]; self.pos += 1
                positional_args, keyword_args, star_args, double_star_kwargs = self.parse_call_args()
                self.expect(TokenType.RPAREN)
                expr = FunctionCall(func=expr, positional_args=positional_args, keyword_args=keyword_args, star_args=star_args, double_star_kwargs=double_star_kwargs, line=paren_tok.line, col=paren_tok.col)
            else: break
        return expr
    def parse_call_args(self):
        positional_args = []; keyword_args = []; star_args = []; double_star_kwargs = []
        if self.tokens[self.pos].tok_type == TokenType.RPAREN: return positional_args, keyword_args, star_args, double_star_kwargs
        seen_keyword = False
        while True:
            tt = self.tokens[self.pos].tok_type
            if tt == TokenType.POWER: self.pos += 1; double_star_kwargs.append(self.parse_expression()); seen_keyword = True
            elif tt == TokenType.STAR: self.pos += 1; star_args.append(self.parse_expression())
            elif tt == TokenType.IDENTIFIER and self.tokens[self.pos+1].tok_type == TokenType.EQ:
                name = self.tokens[self.pos].value; self.pos += 2; value = self.parse_expression()
                keyword_args.append((name, value)); seen_keyword = True
            else:
                if seen_keyword: raise ParseError("Positional argument follows keyword argument", self.tokens[self.pos])
                positional_args.append(self.parse_expression())
            if self.tokens[self.pos].tok_type == TokenType.COMMA:
                self.pos += 1
                if self.tokens[self.pos].tok_type == TokenType.RPAREN: break
            else: break
        return positional_args, keyword_args, star_args, double_star_kwargs
    def parse_primary(self):
        tok = self.tokens[self.pos]; tt = tok.tok_type
        if tt == TokenType.NULL: self.pos += 1; return NullLiteral(line=tok.line, col=tok.col)
        elif tt == TokenType.TRUE: self.pos += 1; return BoolLiteral(value=True, line=tok.line, col=tok.col)
        elif tt == TokenType.FALSE: self.pos += 1; return BoolLiteral(value=False, line=tok.line, col=tok.col)
        elif tt == TokenType.INTEGER: self.pos += 1; return IntLiteral(value=tok.value, line=tok.line, col=tok.col)
        elif tt == TokenType.FLOAT: self.pos += 1; return FloatLiteral(value=tok.value, line=tok.line, col=tok.col)
        elif tt == TokenType.STRING:
            self.pos += 1; parts = []
            for p in tok.value:
                if p[0] == 'literal': parts.append(StringPart(type='literal', value=p[1]))
                elif p[0] == 'interp':
                    sub_lexer = Lexer(p[1]); sub_tokens = sub_lexer.tokenize(); sub_parser = Parser(sub_tokens)
                    interp_nodes = sub_parser.parse()
                    if interp_nodes: parts.append(StringPart(type='interp', value=interp_nodes[0]))
                    else: parts.append(StringPart(type='interp', value=NullLiteral()))
            return StringLiteral(parts=parts, line=tok.line, col=tok.col)
        elif tt == TokenType.MULTILINE_STRING:
            self.pos += 1; parts = []
            for p in tok.value:
                if p[0] == 'literal': parts.append(StringPart(type='literal', value=p[1]))
                elif p[0] == 'interp':
                    sub_lexer = Lexer(p[1]); sub_tokens = sub_lexer.tokenize(); sub_parser = Parser(sub_tokens)
                    interp_nodes = sub_parser.parse()
                    if interp_nodes: parts.append(StringPart(type='interp', value=interp_nodes[0]))
                    else: parts.append(StringPart(type='interp', value=NullLiteral()))
            return MultilineStringLiteral(parts=parts, line=tok.line, col=tok.col)
        elif tt == TokenType.IDENTIFIER: self.pos += 1; return Identifier(name=tok.value, line=tok.line, col=tok.col)
        elif tt == TokenType.SUPER: self.pos += 1; return SuperExpr(line=tok.line, col=tok.col)
        elif tt == TokenType.LAMBDA: return self.parse_lambda()
        elif tt == TokenType.LPAREN:
            self.pos += 1; expr = self.parse_expression()
            if self.tokens[self.pos].tok_type == TokenType.COMMA:
                elements = [expr]
                while self.tokens[self.pos].tok_type == TokenType.COMMA:
                    self.pos += 1
                    if self.tokens[self.pos].tok_type == TokenType.RPAREN:
                        break
                    elements.append(self.parse_expression())
                self.expect(TokenType.RPAREN)
                return TupleLiteral(elements=elements, line=tok.line, col=tok.col)
            self.expect(TokenType.RPAREN); return expr
        elif tt == TokenType.LBRACKET: return self.parse_list_literal_or_comprehension()
        elif tt == TokenType.LBRACE: return self.parse_dict_literal_or_comprehension()
        else: raise ParseError(f"Unexpected token in expression: {tt.name} ({tok.value!r})", tok)
    def parse_lambda(self):
        tok = self.tokens[self.pos]; self.pos += 1; params = []; param_defaults = {}
        if self.tokens[self.pos].tok_type == TokenType.IDENTIFIER:
            params.append(self.tokens[self.pos].value); self.pos += 1
            while self.tokens[self.pos].tok_type == TokenType.COMMA: self.pos += 1; params.append(self.expect(TokenType.IDENTIFIER).value)
        self.expect(TokenType.COLON); body = self.parse_expression()
        return LambdaExpr(params=params, param_defaults=param_defaults, body=body, line=tok.line, col=tok.col)
    def parse_list_literal_or_comprehension(self):
        tok = self.tokens[self.pos]; self.pos += 1
        if self.tokens[self.pos].tok_type == TokenType.RBRACKET: self.pos += 1; return ListLiteral(elements=[], line=tok.line, col=tok.col)
        first_elem = self.parse_expression()
        if self.tokens[self.pos].tok_type == TokenType.FOR:
            loops = self.parse_comprehension_loops(); self.expect(TokenType.RBRACKET)
            return ListComprehension(element_expr=first_elem, loops=loops, line=tok.line, col=tok.col)
        elements = [first_elem]
        while self.tokens[self.pos].tok_type == TokenType.COMMA:
            self.pos += 1
            if self.tokens[self.pos].tok_type == TokenType.RBRACKET: break
            elements.append(self.parse_expression())
        self.expect(TokenType.RBRACKET); return ListLiteral(elements=elements, line=tok.line, col=tok.col)
    def parse_dict_literal_or_comprehension(self):
        tok = self.tokens[self.pos]; self.pos += 1
        if self.tokens[self.pos].tok_type == TokenType.RBRACE: self.pos += 1; return DictLiteral(entries=[], line=tok.line, col=tok.col)
        key = self.parse_expression()
        if self.tokens[self.pos].tok_type != TokenType.COLON: raise ParseError(f"Expected ':' in dictionary, got {self.tokens[self.pos].tok_type.name}", self.tokens[self.pos])
        self.pos += 1; value = self.parse_expression()
        if self.tokens[self.pos].tok_type == TokenType.FOR:
            loops = self.parse_comprehension_loops(); self.expect(TokenType.RBRACE)
            return DictComprehension(key_expr=key, value_expr=value, loops=loops, line=tok.line, col=tok.col)
        entries = [(key, value)]
        while self.tokens[self.pos].tok_type == TokenType.COMMA:
            self.pos += 1
            if self.tokens[self.pos].tok_type == TokenType.RBRACE: break
            k = self.parse_expression()
            if self.tokens[self.pos].tok_type != TokenType.COLON: raise ParseError(f"Expected ':' in dictionary, got {self.tokens[self.pos].tok_type.name}", self.tokens[self.pos])
            self.pos += 1; v = self.parse_expression(); entries.append((k, v))
        self.expect(TokenType.RBRACE); return DictLiteral(entries=entries, line=tok.line, col=tok.col)
    def parse_comprehension_loops(self):
        loops = []
        while self.tokens[self.pos].tok_type == TokenType.FOR:
            self.pos += 1; var_name = self.expect(TokenType.IDENTIFIER).value; self.expect(TokenType.IN)
            old_no_ternary = self.no_ternary
            try: self.no_ternary = True; iterable = self.parse_expression()
            finally: self.no_ternary = old_no_ternary
            filter_expr = None
            if self.tokens[self.pos].tok_type == TokenType.IF: self.pos += 1; filter_expr = self.parse_expression()
            loops.append((var_name, iterable, filter_expr))
        return loops

# ==================== EVALUATOR ====================
def is_truthy(value):
    if value is None or value is False: return False
    if value is True: return True
    t = type(value)
    if t is int or t is float: return value != 0
    if t is str or t is list or t is tuple or t is dict: return len(value) > 0
    if isinstance(value, PyLuaInstance):
        bool_method = value.class_.get_method('__bool__')
        if bool_method:
            return is_truthy(bool_method._evaluator._call_pylua_function(
                bool_method, [], {}, bool_method.env, instance=value))
        len_method = value.class_.get_method('__len__')
        if len_method:
            return len_method._evaluator._call_pylua_function(
                len_method, [], {}, len_method.env, instance=value) != 0
        return True
    if isinstance(value, (PyLuaClass, PyLuaFunction, BoundMethod, ClassMethod, SuperProxy,
                         PyLuaGenerator)):
        return True
    try:
        return bool(value)
    except (TypeError, ValueError) as e:
        raise TypeError_(f"truth value of {t.__name__} is ambiguous: {e}")

def _contains_yield(body):
    """Recursively check if a body contains a yield statement."""
    for node in body:
        if isinstance(node, (YieldStatement, YieldFromStatement)):
            return True
        for attr in ('body', 'then_body', 'else_body', 'finally_body', 'try_body'):
            nested = getattr(node, attr, None)
            if isinstance(nested, list) and _contains_yield(nested):
                return True
        elseif_clauses = getattr(node, 'elseif_clauses', None)
        if elseif_clauses:
            for cond, body in elseif_clauses:
                if _contains_yield(body):
                    return True
        else_body = getattr(node, 'else_body', None)
        if else_body and _contains_yield(else_body):
            return True
        catch_clauses = getattr(node, 'catch_clauses', None)
        if catch_clauses:
            for exc_type, var_name, body in catch_clauses:
                if _contains_yield(body):
                    return True
        cases = getattr(node, 'cases', None)
        if cases:
            for case_values, body in cases:
                if _contains_yield(body):
                    return True
        default_body = getattr(node, 'default_body', None)
        if default_body and _contains_yield(default_body):
            return True
    return False


# =================================================================
# CLI COLOR SYSTEM (added by patchcli.py): bright / dim / RGB / bg
# =================================================================
_RESET = "\033[0m"

_FG = {
    "black": "30", "red": "31", "green": "32", "yellow": "33",
    "blue": "34", "magenta": "35", "cyan": "36", "white": "37",
    "gray": "90", "grey": "90",
    "bright_black": "90", "bright_red": "91", "bright_green": "92",
    "bright_yellow": "93", "bright_blue": "94", "bright_magenta": "95",
    "bright_cyan": "96", "bright_white": "97",
}
_BG = {k: str(int(v) + 10) for k, v in _FG.items()}

def _resolve_color(name, is_bg=False):
    """Resolve a color spec to an ANSI escape string.
    Accepts: "red", "bright_red", "dim_green", "bg:blue",
             "#FF8800", (255, 136, 0). Returns "" if unknown."""
    if name is None:
        return ""
    if isinstance(name, (list, tuple)) and len(name) == 3:
        try:
            r, g, b = int(name[0]), int(name[1]), int(name[2])
            code = "48" if is_bg else "38"
            return "\033[" + code + ";2;" + str(r) + ";" + str(g) + ";" + str(b) + "m"
        except (TypeError, ValueError):
            return ""
    s = str(name).strip().lower()
    if not s:
        return ""
    if s.startswith("#") and len(s) == 7:
        try:
            r, g, b = int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16)
            code = "48" if is_bg else "38"
            return "\033[" + code + ";2;" + str(r) + ";" + str(g) + ";" + str(b) + "m"
        except ValueError:
            return ""
    if s.startswith("bg:"):
        s = s[3:]
        is_bg = True
    dim = False
    bright = False
    if s.startswith("dim_"):
        dim = True
        s = s[4:]
    if s.startswith("bright_"):
        bright = True
        s = s[7:]
    code = (_BG if is_bg else _FG).get(s)
    if code is None:
        return ""
    prefix = ""
    if dim:
        prefix = "\033[2m"
    elif bright:
        prefix = "\033[1m"
    return prefix + "\033[" + code + "m"

def _cls():
    """Clear the terminal screen and home the cursor."""
    try:
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()
    except Exception:
        pass
    return None

def _locate(row, col):
    """Move cursor to 1-based (row, col)."""
    try:
        sys.stdout.write("\033[" + str(max(1, int(row))) + ";"
                         + str(max(1, int(col))) + "H")
        sys.stdout.flush()
    except (TypeError, ValueError):
        pass
    return None
# =================================================================

class Evaluator:
    def __init__(self):
        self.global_env = Environment(); self._dispatch = {}; self._module_cache = {}
        # Call-stack tracking. Each entry is a dict: {'name', 'filename', 'line'}.
        # The innermost (current) frame is the LAST element of the list. We
        # expose this so report_error() can render a PyLua traceback, and so
        # exceptions raised mid-execution can capture a snapshot of the stack
        # at the point they were raised.
        self._call_stack = []
        self._setup_dispatch(); self.setup_builtins()
        self._install_uppercase_builtin_aliases()
    def _setup_dispatch(self):
        d = self._dispatch
        d[NullLiteral] = self._eval_null; d[BoolLiteral] = self._eval_bool; d[IntLiteral] = self._eval_int; d[FloatLiteral] = self._eval_float
        d[StringLiteral] = self._eval_string; d[MultilineStringLiteral] = self._eval_string; d[Identifier] = self._eval_identifier
        d[UnaryOp] = self._eval_unary; d[BinaryOp] = self._eval_binary; d[ComparisonOp] = self._eval_comparison
        d[LogicalAnd] = self._eval_logical_and; d[LogicalOr] = self._eval_logical_or; d[NotIn] = self._eval_not_in; d[IsNot] = self._eval_is_not
        d[TernaryExpr] = self._eval_ternary; d[MemberAccess] = self._eval_member_access; d[IndexAccess] = self._eval_index_access
        d[SliceAccess] = self._eval_slice_access; d[FunctionCall] = self._eval_function_call; d[LambdaExpr] = self._eval_lambda
        d[ListLiteral] = self._eval_list; d[DictLiteral] = self._eval_dict; d[TupleLiteral] = self._eval_tuple
        d[ListComprehension] = self._eval_list_comp; d[DictComprehension] = self._eval_dict_comp; d[SuperExpr] = self._eval_super
        d[Assignment] = self._eval_assignment; d[CompoundAssignment] = self._eval_compound_assignment; d[ExprStatement] = self._eval_expr_statement
        d[IfStatement] = self._eval_if; d[WhileStatement] = self._eval_while; d[ForCollectionStatement] = self._eval_for_collection
        d[ForNumericStatement] = self._eval_for_numeric; d[BreakStatement] = self._eval_break; d[ContinueStatement] = self._eval_continue
        d[ReturnStatement] = self._eval_return; d[FunctionDef] = self._eval_function_def; d[ClassDef] = self._eval_class_def
        d[SwitchStatement] = self._eval_switch; d[TryStatement] = self._eval_try; d[RaiseStatement] = self._eval_raise
        d[ImportStatement] = self._eval_import; d[FromImportStatement] = self._eval_from_import
        # New dispatch entries
        d[WithStatement] = self._eval_with
        d[YieldStatement] = self._eval_yield
        d[YieldFromStatement] = self._eval_yield_from
        d[AssertStatement] = self._eval_assert
        d[PassStatement] = self._eval_pass
        d[AwaitExpr] = self._eval_await
    def _install_uppercase_builtin_aliases(self):
        """Register uppercase aliases for every builtin name so BASIC code can
        write PRINT, INPUT, LEN, TYPE, RANGE, VALUEERROR, etc.

        Only the top-level global namespace is affected; member access
        (np.pi, obj.method) stays case-sensitive. Dunder names (__name__,
        __file__, __dir__) are skipped because uppercase forms are pointless
        and could collide with future internals.
        """
        vars_ = self.global_env.variables
        # Snapshot because we mutate during iteration.
        for name in list(vars_.keys()):
            if name.startswith('__') and name.endswith('__'):
                continue
            upper = name.upper()
            if upper != name and upper not in vars_:
                vars_[upper] = vars_[name]

    def setup_builtins(self):
        env = self.global_env
        def builtin_print(*args, sep=" ", ends="\n", color=None, bg=None, **kwargs):
            text = sep.join(str(a) for a in args)
            fg = _resolve_color(color, is_bg=False) if color is not None else ""
            bgs = _resolve_color(bg, is_bg=True) if bg is not None else ""
            if fg or bgs:
                text = fg + bgs + text + _RESET
            print(text + ends, end=""); return None
        env.define('print', builtin_print)
        # Phase 1: __name__ defaults to '__main__'; overridden for modules
        env.define('__name__', '__main__')
        def builtin_cwd(): return os.getcwd()
        env.define('cwd', builtin_cwd)
        def builtin_interpreter_dir(): return INTERPRETER_DIR
        env.define('interpreter_dir', builtin_interpreter_dir)
        def builtin_script_dir():
            if env.has('__file__'): return os.path.dirname(os.path.abspath(env.get('__file__')))
            return os.getcwd()
        env.define('script_dir', builtin_script_dir)
        def builtin_input(prompt="", color=None):
            code = _resolve_color(color, is_bg=False) if color is not None else ""
            p = (code + str(prompt) + _RESET) if code else str(prompt)
            return input(p)
        env.define('input', builtin_input); env.define('len', len)
        env.define('cls', _cls); env.define('locate', _locate)
        def builtin_type(obj=None, bases=None, ns=None):
            if bases is not None and ns is not None:
                return type(obj, bases, ns)
            if obj is None: return "null"
            t = type(obj)
            if t is bool: return "bool"
            if t is int: return "int"
            if t is float: return "float"
            if t is str: return "string"
            if t is list: return "list"
            if t is dict: return "dict"
            if t is tuple: return "tuple"
            if isinstance(obj, PyLuaFunction): return "function"
            if isinstance(obj, PyLuaClass): return "class"
            if isinstance(obj, PyLuaInstance): return obj.class_.name
            if isinstance(obj, PyLuaGenerator): return "generator"
            module = getattr(t, '__module__', '')
            if module.startswith('numpy') or module.startswith('pandas'):
                return t.__name__
            return t.__name__
        env.define('type', builtin_type)
        def builtin_isinstance(obj, cls):
            if isinstance(cls, PyLuaClass):
                if not isinstance(obj, PyLuaInstance): return False
                current = obj.class_
                for c in current.compute_mro():
                    if c == cls: return True
                return False
            elif isinstance(cls, type): return isinstance(obj, cls)
            elif hasattr(cls, '_pylua_type'): return isinstance(obj, cls._pylua_type)
            return False
        env.define('isinstance', builtin_isinstance)
        def builtin_int(val):
            if isinstance(val, str): return int(val)
            if isinstance(val, float): return int(val)
            if isinstance(val, bool): return int(val)
            if val is None: raise TypeError_("cannot convert null to int")
            return int(val)
        builtin_int._pylua_type = int; env.define('int', builtin_int)
        def builtin_float(val):
            if isinstance(val, str): return float(val)
            if isinstance(val, int): return float(val)
            if isinstance(val, bool): return float(val)
            if val is None: raise TypeError_("cannot convert null to float")
            return float(val)
        builtin_float._pylua_type = float; env.define('float', builtin_float)
        def builtin_string(val):
            if val is None: return "null"
            return str(val)
        builtin_string._pylua_type = str; env.define('string', builtin_string)
        def builtin_bool(val): return is_truthy(val)
        builtin_bool._pylua_type = bool; env.define('bool', builtin_bool)
        def builtin_list(iterable=None):
            if iterable is None: return []
            if isinstance(iterable, dict): return list(iterable.keys())
            if isinstance(iterable, PyLuaGenerator): return list(iterable)
            return list(iterable)
        builtin_list._pylua_type = list; env.define('list', builtin_list)
        def builtin_dict(**kwargs): return dict(kwargs)
        builtin_dict._pylua_type = dict; env.define('dict', builtin_dict)
        import builtins as _py_builtins
        for _name in (
            'tuple', 'set', 'frozenset', 'bytes', 'bytearray',
            'iter', 'next', 'all', 'any', 'callable',
            'getattr', 'setattr', 'hasattr', 'delattr',
            'repr', 'hex', 'oct', 'bin', 'id', 'hash', 'format',
            'vars', 'dir', 'chr', 'ord', 'sorted', 'reversed',
            'min', 'max', 'sum', 'abs', 'round',
            'enumerate', 'zip', 'map', 'filter',
        ):
            if hasattr(_py_builtins, _name):
                env.define(_name, getattr(_py_builtins, _name))
        env.define('range', range); env.define('open', open)
        # Expose asyncio for async/await support
        env.define('asyncio', asyncio)
        def builtin_map(func, *iterables):
            if isinstance(func, (PyLuaFunction, BoundMethod)):
                result = []
                for args in zip(*iterables): result.append(self._call_function(func, list(args), [], [], [], self.global_env))
                return result
            return list(map(func, *iterables))
        env.define('map', builtin_map)
        def builtin_reversed(seq):
            return list(reversed(seq))
        env.define('reversed', builtin_reversed)
        def builtin_filter(func, iterable):
            if isinstance(func, (PyLuaFunction, BoundMethod)):
                result = []
                for item in iterable:
                    val = self._call_function(func, [item], [], [], [], self.global_env)
                    if is_truthy(val): result.append(item)
                return result
            return list(filter(func, iterable))
        env.define('filter', builtin_filter)
        def builtin_min(*args, key=None):
            if len(args) == 1 and isinstance(args[0], (list, tuple)): items = args[0]
            else: items = args
            if key is not None:
                if isinstance(key, (PyLuaFunction, BoundMethod)):
                    def py_key_func(item): return self._call_function(key, [item], [], [], [], self.global_env)
                    return min(items, key=py_key_func)
                return min(items, key=key)
            return min(items)
        env.define('min', builtin_min)
        def builtin_max(*args, key=None):
            if len(args) == 1 and isinstance(args[0], (list, tuple)): items = args[0]
            else: items = args
            if key is not None:
                if isinstance(key, (PyLuaFunction, BoundMethod)):
                    def py_key_func(item): return self._call_function(key, [item], [], [], [], self.global_env)
                    return max(items, key=py_key_func)
                return max(items, key=key)
            return max(items)
        env.define('max', builtin_max)

        # ==== PYLUA DEBUG MODULE ====
        # A SimpleNamespace (NOT a dict) so `debug.sethook(...)` resolves
        # through PyLua's generic getattr() member-access path.
        import types as _dbg_types
        _dbg = _dbg_types.SimpleNamespace()

        def _dbg_sethook(hook, mask="l"):
            self._debug_hook = hook
            self._debug_mask = str(mask)
            return None

        def _dbg_gethook():
            return (getattr(self, "_debug_hook", None),
                    getattr(self, "_debug_mask", ""))

        def _dbg_clearhook():
            self._debug_hook = None
            self._debug_mask = ""
            return None

        def _dbg_traceback():
            import traceback as _tb
            return _tb.format_exc()

        def _dbg_getinfo(level=1):
            return {"currentline": getattr(self, "_debug_line", 0),
                    "source": getattr(self, "_debug_file", "<unknown>"),
                    "name": getattr(self, "_debug_func", "<module>")}

        def _dbg_line():
            return getattr(self, "_debug_line", 0)

        _dbg.sethook = _dbg_sethook
        _dbg.gethook = _dbg_gethook
        _dbg.clearhook = _dbg_clearhook
        _dbg.traceback = _dbg_traceback
        _dbg.getinfo = _dbg_getinfo
        _dbg.line = _dbg_line
        env.define('debug', _dbg)
        # ==== END PYLUA DEBUG MODULE ====
        for name, exc_class in EXCEPTION_TYPES.items():
            def make_exc_ctor(ec):
                def ctor(msg=""): return ec(msg)
                return ctor
            env.define(name, make_exc_ctor(exc_class))
    def evaluate_program(self, statements):
        result = None
        for stmt in statements:
            try: result = self.evaluate(stmt, self.global_env)
            except BreakSignal: pass
            except ContinueSignal: pass
            except ReturnSignal: pass
        return result
    def _err(self, exc_class, message, node=None):
        line = getattr(node, 'line', None) if node is not None else None
        col = getattr(node, 'col', None) if node is not None else None
        exc = exc_class(message, line=line, col=col)
        # Attach a snapshot of the current PyLua call stack so the eventual
        # report_error() call can render a proper traceback.
        exc.call_stack = list(self._call_stack)
        return exc
    def _callerr(self, exc_class, message):
        """Construct a PyLua exception for an error raised while binding
        arguments / invoking a function, attaching the current call-stack
        snapshot. Used by _call_pylua_function so argument-mismatch errors
        still produce a proper traceback."""
        exc = exc_class(message)
        exc.call_stack = list(self._call_stack)
        return exc
    def evaluate(self, node, env):
        try: return self._dispatch[type(node)](node, env)
        except PyLuaException as e:
            if e.line is None: e.line = getattr(node, 'line', None); e.col = getattr(node, 'col', None)
            # Backfill the call stack snapshot if the exception was raised
            # without one (e.g. by a builtin or by _call_function below).
            if not getattr(e, 'call_stack', None):
                e.call_stack = list(self._call_stack)
            raise
        except (BreakSignal, ContinueSignal, ReturnSignal): raise
        except NameError as e: raise self._err(NameError_, str(e), node)
        except TypeError as e: raise self._err(TypeError_, str(e), node)
        except Exception as e:
            type_name = type(e).__name__
            exc_class = EXCEPTION_TYPES.get(type_name)
            if exc_class is not None:
                exc = exc_class(str(e), line=getattr(node, 'line', None), col=getattr(node, 'col', None))
                exc.call_stack = list(self._call_stack)
                raise exc
            raise self._err(PyLuaException, f"{type_name}: {e}", node)
    def _eval_null(self, node, env): return None
    def _eval_bool(self, node, env): return node.value
    def _eval_int(self, node, env): return node.value
    def _eval_float(self, node, env): return node.value
    def _eval_string(self, node, env):
        parts = node.parts
        if len(parts) == 1 and parts[0].type == 'literal': return parts[0].value
        out = []
        for part in parts:
            if part.type == 'literal': out.append(part.value)
            else:
                val = self.evaluate(part.value, env)
                out.append(str(val) if val is not None else "null")
        return "".join(out)
    def _eval_identifier(self, node, env):
        name = node.name; e = env
        while e is not None:
            v = e.variables
            if name in v: return v[name]
            e = e.parent
        raise self._err(NameError_, f"undefined variable: {name}", node)
    def _eval_unary(self, node, env):
        operand = self.evaluate(node.operand, env); op = node.op
        if op == '-': return -operand
        elif op == 'not': return not is_truthy(operand)
        else: raise self._err(RuntimeError_, f"Unknown unary operator: {op}", node)
    def _eval_binary(self, node, env):
        left = self.evaluate(node.left, env); right = self.evaluate(node.right, env); op = node.op
        if op == '+':
            if isinstance(left, str) or isinstance(right, str): return str(left) + str(right)
            return left + right
        elif op == '-': return left - right
        elif op == '*': return left * right
        elif op == '@': return left @ right
        elif op == '/':
            if right == 0: raise self._err(ZeroDivisionError_, "division by zero", node)
            return left / right
        elif op == '//':
            if right == 0: raise self._err(ZeroDivisionError_, "floor division by zero", node)
            return left // right
        elif op == '%':
            if right == 0: raise self._err(ZeroDivisionError_, "modulo by zero", node)
            return left % right
        elif op == '**': return left ** right
        elif op == '|': return left | right
        elif op == 'in': return self._membership_test(left, right)
        else: raise self._err(RuntimeError_, f"Unknown binary operator: {op}", node)
    def _eval_comparison(self, node, env):
        left = self.evaluate(node.left, env); right = self.evaluate(node.right, env); op = node.op
        if op == '==': return left == right
        elif op == '!=': return left != right
        elif op == '<': return left < right
        elif op == '<=': return left <= right
        elif op == '>': return left > right
        elif op == '>=': return left >= right
        elif op == 'is': return left is right
        else: raise self._err(RuntimeError_, f"Unknown comparison operator: {op}", node)
    def _eval_logical_and(self, node, env):
        left = self.evaluate(node.left, env)
        if not is_truthy(left): return left
        return self.evaluate(node.right, env)
    def _eval_logical_or(self, node, env):
        left = self.evaluate(node.left, env)
        if is_truthy(left): return left
        return self.evaluate(node.right, env)
    def _eval_not_in(self, node, env): return not self._membership_test(self.evaluate(node.left, env), self.evaluate(node.right, env))
    def _eval_is_not(self, node, env): return self.evaluate(node.left, env) is not self.evaluate(node.right, env)
    def _eval_ternary(self, node, env):
        cond = self.evaluate(node.condition, env)
        if is_truthy(cond): return self.evaluate(node.true_expr, env)
        return self.evaluate(node.false_expr, env)
    def _eval_member_access(self, node, env): return self._member_access(self.evaluate(node.obj, env), node.member, env, node)
    def _eval_index_access(self, node, env): return self._index_access(self.evaluate(node.obj, env), self.evaluate(node.index, env), node)
    def _eval_slice_access(self, node, env):
        obj = self.evaluate(node.obj, env)
        start = self.evaluate(node.start, env) if node.start else None
        stop = self.evaluate(node.stop, env) if node.stop else None
        step = self.evaluate(node.step, env) if node.step else None
        return self._slice_access(obj, start, stop, step, node)
    def _eval_function_call(self, node, env):
        # Special case: super() returns a SuperProxy, don't treat it as a call
        if isinstance(node.func, SuperExpr):
            return self._eval_super(node.func, env)
        func = self.evaluate(node.func, env)
        positional_args = [self.evaluate(arg, env) for arg in node.positional_args]
        keyword_args = [(name, self.evaluate(expr, env)) for name, expr in node.keyword_args]
        star_args = [self.evaluate(arg, env) for arg in node.star_args]
        double_star_kwargs = [self.evaluate(arg, env) for arg in node.double_star_kwargs]
        return self._call_function(func, positional_args, keyword_args, star_args, double_star_kwargs, env, node)
    def _eval_lambda(self, node, env):
        func = PyLuaFunction(name="<lambda>", params=node.params, param_defaults=node.param_defaults, star_param=None, double_star_param=None, body=[ReturnStatement(value=node.body)], env=env)
        func._evaluator = self; return func
    def _eval_list(self, node, env): return [self.evaluate(e, env) for e in node.elements]
    def _eval_dict(self, node, env):
        entries = {}
        for key_expr, value_expr in node.entries: entries[self.evaluate(key_expr, env)] = self.evaluate(value_expr, env)
        return entries
    def _eval_tuple(self, node, env): return tuple(self.evaluate(e, env) for e in node.elements)
    def _eval_list_comp(self, node, env): return self._evaluate_comprehension(node, env, False)
    def _eval_dict_comp(self, node, env): return self._evaluate_comprehension(node, env, True)
    def _eval_super(self, node, env):
        try: instance = env.get('self')
        except NameError: raise self._err(RuntimeError_, "super used outside of a method", node)
        if not isinstance(instance, PyLuaInstance): raise self._err(RuntimeError_, "super requires 'self' to be a class instance", node)
        try: this_class = env.get('__this_class__')
        except NameError: this_class = instance.class_
        mro = instance.class_.compute_mro()
        start_class = None
        for i, cls in enumerate(mro):
            if cls is this_class and i + 1 < len(mro): start_class = mro[i + 1]; break
        if start_class is None: start_class = this_class.parents[0] if this_class.parents else None
        if start_class is None: raise self._err(RuntimeError_, f"class '{this_class.name}' has no parent class", node)
        return SuperProxy(instance, start_class)
    def _eval_assignment(self, node, env):
        evaluate = self.evaluate; values = [evaluate(v, env) for v in node.values]; targets = node.targets
        if len(targets) > 1 and len(values) == 1:
            val = values[0]
            if isinstance(val, (tuple, list)): values = list(val)
        if len(targets) == 1 and len(values) == 1: self._assign(targets[0], values[0], env, node)
        elif len(targets) == len(values):
            for t, v in zip(targets, values): self._assign(t, v, env, node)
        else: raise self._err(RuntimeError_, f"number of targets ({len(targets)}) doesn't match number of values ({len(values)})", node)
        return None
    def _eval_compound_assignment(self, node, env):
        target_val = self.evaluate(node.target, env); value = self.evaluate(node.value, env); op = node.op
        if op == '+':
            if isinstance(target_val, str) or isinstance(value, str): new_val = str(target_val) + str(value)
            else: new_val = target_val + value
        elif op == '-': new_val = target_val - value
        elif op == '*': new_val = target_val * value
        elif op == '/':
            if value == 0: raise self._err(ZeroDivisionError_, "division by zero", node)
            new_val = target_val / value
        elif op == '//':
            if value == 0: raise self._err(ZeroDivisionError_, "floor division by zero", node)
            new_val = target_val // value
        elif op == '%':
            if value == 0: raise self._err(ZeroDivisionError_, "modulo by zero", node)
            new_val = target_val % value
        else: raise self._err(RuntimeError_, f"Unknown compound operator: {op}", node)
        self._assign(node.target, new_val, env, node); return None
    def _eval_expr_statement(self, node, env): return self.evaluate(node.expr, env)
    def _eval_if(self, node, env):
        if is_truthy(self.evaluate(node.condition, env)): return self._execute_block(node.then_body, env)
        for elseif_cond, elseif_body in node.elseif_clauses:
            if is_truthy(self.evaluate(elseif_cond, env)): return self._execute_block(elseif_body, env)
        if node.else_body: return self._execute_block(node.else_body, env)
        return None
    def _eval_while(self, node, env):
        evaluate = self.evaluate; condition = node.condition; body = node.body
        while is_truthy(evaluate(condition, env)):
            try: self._execute_block(body, env)
            except BreakSignal: break
            except ContinueSignal: continue
        return None
    def _eval_for_collection(self, node, env):
        iterable = self.evaluate(node.iterable, env); loop_env = Environment(parent=env)
        var_names = node.var_names; body = node.body; single = len(var_names) == 1
        v0 = var_names[0]; v1 = var_names[1] if not single else None
        loop_vars = loop_env.variables; execute_block = self._execute_block
        for item in iterable:
            if single: loop_vars[v0] = item
            else:
                if isinstance(item, tuple) and len(item) == 2: loop_vars[v0] = item[0]; loop_vars[v1] = item[1]
                else: raise self._err(RuntimeError_, "expected pairs for two-variable iteration", node)
            try: execute_block(body, loop_env)
            except BreakSignal: break
            except ContinueSignal: continue
        return None
    def _eval_for_numeric(self, node, env):
        start = self.evaluate(node.start, env); end = self.evaluate(node.end, env)
        step = self.evaluate(node.step, env) if node.step else 1
        loop_env = Environment(parent=env); body = node.body; var_name = node.var_name
        loop_vars = loop_env.variables; execute_block = self._execute_block
        if step > 0:
            i = start
            while i <= end:
                loop_vars[var_name] = i
                try: execute_block(body, loop_env)
                except BreakSignal: break
                except ContinueSignal: pass
                i += step
        elif step < 0:
            i = start
            while i >= end:
                loop_vars[var_name] = i
                try: execute_block(body, loop_env)
                except BreakSignal: break
                except ContinueSignal: pass
                i += step
        else: raise self._err(ValueError_, "step cannot be zero", node)
        return None
    def _eval_break(self, node, env): raise BreakSignal()
    def _eval_continue(self, node, env): raise ContinueSignal()
    def _eval_return(self, node, env): raise ReturnSignal(self.evaluate(node.value, env) if node.value else None)
    def _eval_function_def(self, node, env):
        func = PyLuaFunction(name=node.name, params=node.params, param_defaults=node.param_defaults,
                            star_param=node.star_param, double_star_param=node.double_star_param,
                            body=node.body, env=env)
        func._evaluator = self
        func.is_async = node.is_async
        func.is_async = getattr(node, 'is_async', False)
        env.define(node.name, func)
        # Apply decorators
        decorators = getattr(node, 'decorators', [])
        if decorators:
            result = func
            for decorator_expr in reversed(decorators):
                decorator = self.evaluate(decorator_expr, env)
                if isinstance(decorator, (PyLuaFunction, BoundMethod, ClassMethod)):
                    result = self._call_function(decorator, [result], [], [], [], env)
                elif callable(decorator):
                    result = decorator(result)
                else:
                    raise self._err(TypeError_, f"'{type(decorator).__name__}' object is not callable", node)
            env.define(node.name, result)
            return result
        return func
    def _eval_class_def(self, node, env):
        cls = PyLuaClass(name=node.name)
        cls._evaluator = self
        for parent_node in node.parents:
            parent = self.evaluate(parent_node, env)
            cls.parents.append(parent)
        for method_def in node.methods:
            method_func = PyLuaFunction(name=method_def.name, params=method_def.params,
                                        param_defaults=method_def.param_defaults,
                                        star_param=method_def.star_param,
                                        double_star_param=method_def.double_star_param,
                                        body=method_def.body, env=env)
            method_func._evaluator = self
            method_func.is_async = getattr(method_def, 'is_async', False)
            cls.methods[method_def.name] = method_func
        for entry in getattr(node, 'class_assignments', []):
            cname, cexpr = entry
            if cname == "__body__":
                try:
                    self.evaluate(cexpr, env)
                except Exception:
                    pass
                continue
            try:
                value = self.evaluate(cexpr, env)
            except Exception:
                continue
            cls.methods[cname] = value
        env.define(node.name, cls)
        # Apply decorators
        decorators = getattr(node, 'decorators', [])
        if decorators:
            result = cls
            for decorator_expr in reversed(decorators):
                decorator = self.evaluate(decorator_expr, env)
                if isinstance(decorator, (PyLuaFunction, BoundMethod, ClassMethod)):
                    result = self._call_function(decorator, [result], [], [], [], env)
                elif callable(decorator):
                    result = decorator(result)
                else:
                    raise self._err(TypeError_, f"'{type(decorator).__name__}' object is not callable", node)
            env.define(node.name, result)
            return result
        return cls
    def _eval_switch(self, node, env):
        switch_val = self.evaluate(node.expr, env); matched = False
        for case_values, body in node.cases:
            if self._case_matches(switch_val, case_values, env): self._execute_block(body, env); matched = True; break
        if not matched and node.default_body: self._execute_block(node.default_body, env)
        return None
    def _eval_try(self, node, env):
        try: self._execute_block(node.try_body, env)
        except PyLuaException as e:
            caught = False
            for exc_type_name, var_name, catch_body in node.catch_clauses:
                if isinstance(e, EXCEPTION_TYPES.get(exc_type_name, PyLuaException)):
                    catch_env = Environment(parent=env)
                    if var_name: catch_env.variables[var_name] = e.message
                    self._execute_block(catch_body, catch_env); caught = True; break
            if not caught: raise
        except Exception as e:
            caught = False
            for exc_type_name, var_name, catch_body in node.catch_clauses:
                if exc_type_name == type(e).__name__ or exc_type_name == 'PyLuaException':
                    catch_env = Environment(parent=env)
                    if var_name: catch_env.variables[var_name] = str(e)
                    self._execute_block(catch_body, catch_env); caught = True; break
            if not caught: raise
        finally:
            if node.finally_body: self._execute_block(node.finally_body, env)
        return None
    def _eval_raise(self, node, env):
        exc = self.evaluate(node.exception_expr, env)
        if isinstance(exc, PyLuaException):
            if exc.line is None: exc.line = node.line; exc.col = node.col
            raise exc
        elif isinstance(exc, Exception): raise exc
        else: raise self._err(RuntimeError_, "raise requires an exception", node)
    # --- New evaluators for Phase 4 ---
    def _eval_with(self, node, env):
        obj = self.evaluate(node.item_expr, env)
        if not hasattr(obj, '__enter__') or not hasattr(obj, '__exit__'):
            obj_type = type(obj).__name__
            if isinstance(obj, PyLuaInstance): obj_type = obj.class_.name
            raise self._err(RuntimeError_, f"'{obj_type}' object does not support the context manager protocol", node)
        entered = obj.__enter__()
        if node.var_name:
            env.variables[node.var_name] = entered
        try:
            self._execute_block(node.body, env)
        except Exception as e:
            handled = obj.__exit__(type(e), e, e.__traceback__)
            if not is_truthy(handled):
                raise
        else:
            obj.__exit__(None, None, None)
        return None
    def _eval_yield(self, node, env):
        value = self.evaluate(node.value, env) if node.value else None
        gen = getattr(_generator_state, 'current', None)
        if gen is None:
            raise self._err(RuntimeError_, "yield outside of a generator function", node)
        gen._yield_queue.put(value)
        gen._next_queue.get()
        return None
    def _eval_yield_from(self, node, env):
        iterable = self.evaluate(node.value, env)
        gen = getattr(_generator_state, 'current', None)
        if gen is None:
            raise self._err(RuntimeError_, "yield from outside of a generator function", node)
        for item in iterable:
            gen._yield_queue.put(item)
            gen._next_queue.get()
        return None
    def _eval_assert(self, node, env):
        value = self.evaluate(node.expr, env)
        if not is_truthy(value):
            if node.msg:
                msg = self.evaluate(node.msg, env)
                raise self._err(AssertionError_, str(msg), node)
            raise self._err(AssertionError_, "assertion failed", node)
        return None
    def _eval_pass(self, node, env): return None
    def _eval_await(self, node, env):
        awaitable = self.evaluate(node.expr, env)
        if not hasattr(awaitable, '__await__'):
            return awaitable
        # Drive the awaitable to completion
        try:
            loop = asyncio.get_running_loop()
            # Already in an event loop — use a thread with a new loop
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(asyncio.run, awaitable)
                return future.result()
        except RuntimeError:
            # No running event loop — safe to use asyncio.run
            return asyncio.run(awaitable)
    def _load_pylua_module(self, module_path, caller_env):
        cache_key = f"pylua::{module_path}"
        if cache_key in self._module_cache: return self._module_cache[cache_key]
        script_dir = os.getcwd()
        if caller_env.has('__dir__'): script_dir = caller_env.get('__dir__')
        cwd = os.getcwd()
        parts = module_path.rsplit('.', 1)
        if len(parts) == 2:
            path_part = parts[0].replace('.', os.sep)
            ext = parts[1]
            rel_path = f"{path_part}.{ext}"
        else:
            rel_path = module_path.replace('.', os.sep)
        # Phase 1: include sys.path in search dirs
        search_dirs = [
            os.path.join(script_dir, 'modules'),
            os.path.join(cwd, 'libs'),
            script_dir
        ] + list(sys.path)
        full_path = None
        for base_dir in search_dirs:
            candidate = os.path.join(base_dir, rel_path)
            if os.path.isfile(candidate):
                full_path = candidate
                break
        if not full_path:
            raise ImportError_(f"PyLua module file not found: {module_path} (searched in modules/, libs/, and sys.path)")
        try:
            with open(full_path, 'r', encoding='utf-8') as f: source = f.read()
        except UnicodeDecodeError:
            with open(full_path, 'r', encoding='utf-8-sig') as f: source = f.read()
        lexer = Lexer(source, full_path); tokens = lexer.tokenize()
        parser = Parser(tokens, full_path, source); ast_nodes = parser.parse()
        module_env = Environment(parent=self.global_env)
        # Phase 1: set __name__ on the module
        module_env.define('__name__', module_path)
        module_env.define('__file__', os.path.abspath(full_path))
        module_env.define('__dir__', os.path.dirname(os.path.abspath(full_path)))
        for stmt in ast_nodes:
            res = self.evaluate(stmt, module_env)
            if isinstance(res, ReturnSignal): break
        module_attrs = {k: v for k, v in module_env.variables.items() if not k.startswith('__')}
        mod_obj = PyLuaModule(module_path, module_attrs)
        self._module_cache[cache_key] = mod_obj
        return mod_obj
    def _find_reb_file(self, module_path, caller_env):
        script_dir = os.getcwd()
        if caller_env.has('__dir__'): script_dir = caller_env.get('__dir__')
        cwd = os.getcwd()
        rel_path = module_path if module_path.endswith('.reb') else module_path.replace('.', os.sep) + '.reb'
        search_dirs = [
            os.path.join(script_dir, 'modules'),
            os.path.join(cwd, 'libs'),
            script_dir, cwd,
        ] + list(sys.path)
        for base_dir in search_dirs:
            candidate = os.path.join(base_dir, rel_path)
            if os.path.isfile(candidate): return candidate
        return None
    def _load_reb_module(self, module_path, caller_env):
        cache_key = f"reb::{module_path}"
        if cache_key in self._module_cache: return self._module_cache[cache_key]
        full_path = self._find_reb_file(module_path, caller_env)
        if not full_path:
            raise ImportError_(f"Rebol module file not found: {module_path} (searched in modules/, libs/, and sys.path)")
        try:
            from reb import run_module
        except ImportError as e:
            raise ImportError_(f"the 'reb' package is required to import .reb modules: {e}")
        exports = run_module(full_path)
        mod_obj = PyLuaModule(module_path, exports)
        self._module_cache[cache_key] = mod_obj
        return mod_obj
    def _eval_import(self, node, env):
        module_path = node.module_path
        if module_path.endswith('.reb'):
            base_name = os.path.basename(module_path)
            alias = node.alias or os.path.splitext(base_name)[0]
            mod = self._load_reb_module(module_path, env); env.define(alias, mod)
            return None
        module_path = node.module_path
        if module_path.endswith(('.pylua', '.lua', '.txt')):
            base_name = os.path.basename(module_path)
            alias = node.alias or os.path.splitext(base_name)[0]
            mod = self._load_pylua_module(module_path, env); env.define(alias, mod)
            return None
        parts = module_path.split('.')
        root_name = parts[0] if parts else module_path
        try:
            import importlib
            try:
                mod = importlib.import_module(module_path)
            except ImportError:
                mod = importlib.import_module(root_name)
        except ImportError as e:
            raise self._err(ImportError_, f"cannot import Python module '{module_path}': {e}", node)
        if node.alias:
            env.define(node.alias, mod)
        else:
            if len(parts) > 1:
                proxy = ModuleProxy(root_name, root_name)
                env.define(root_name, proxy)
            else:
                env.define(module_path, mod)
        return None
    def _eval_from_import(self, node, env):
        module_path = node.module_path
        if module_path.endswith('.reb'):
            mod = self._load_reb_module(module_path, env)
            for name, alias in node.names:
                attr_alias = alias or name
                if name in mod.attributes: env.define(attr_alias, mod.attributes[name])
                else: raise self._err(ImportError_, f"cannot import name '{name}' from Rebol module '{module_path}'", node)
            return None
        if module_path.endswith(('.pylua', '.lua', '.txt')):
            mod = self._load_pylua_module(module_path, env)
            for name, alias in node.names:
                attr_alias = alias or name
                if name in mod.attributes: env.define(attr_alias, mod.attributes[name])
                else: raise self._err(ImportError_, f"cannot import name '{name}' from PyLua module '{module_path}'", node)
        else:
            try:
                import importlib; mod = importlib.import_module(module_path)
                for name, alias in node.names:
                    attr_alias = alias or name
                    if hasattr(mod, name): env.define(attr_alias, getattr(mod, name))
                    else: raise self._err(ImportError_, f"cannot import name '{name}' from '{module_path}'", node)
            except ImportError as e: raise self._err(ImportError_, str(e), node)
        return None
    def _membership_test(self, item, container):
        t = type(container)
        if t is list or t is tuple or t is str or t is dict: return item in container
        if isinstance(container, PyLuaInstance):
            # Dispatch to __contains__ dunder if defined
            contains_method = container.class_.get_method('__contains__')
            if contains_method is not None:
                result = contains_method._evaluator._call_pylua_function(
                    contains_method, [item], {}, contains_method.env, instance=container)
                return is_truthy(result)
            # Fall back to checking instance attributes
            return item in container.attributes
        try:
            return item in container
        except TypeError:
            return False
    def _member_access(self, obj, member, env, node=None):
        if isinstance(obj, PyLuaInstance):
            attrs = obj.attributes
            if member in attrs:
                result = attrs[member]
                if isinstance(result, PyLuaFunction): return BoundMethod(result, obj)
                return result
            method = obj.class_.get_method(member)
            if method is not None:
                # Class attribute (set via decorator or class-level assignment)
                if isinstance(method, PyLuaFunction):
                    return BoundMethod(method, obj)
                return method
            py_obj = obj._py_object
            if py_obj is not None:
                try: return getattr(py_obj, member)
                except AttributeError: pass
            raise self._err(NameError_, f"'{obj.class_.name}' object has no attribute '{member}'", node)
        elif isinstance(obj, PyLuaClass):
            if member == 'new': return ClassMethod(PyLuaFunction('new', [], {}, None, None, [], obj), obj)
            # Phase 1: expose __name__ as an alias for the class's name attribute
            if member == '__name__':
                return obj.name
            method = obj.get_method(member)
            if method is not None:
                if isinstance(method, PyLuaFunction):
                    return ClassMethod(method, obj)
                # Non-function class attribute (e.g. set by decorator)
                return method
            # Fall back to Python-level attribute access (covers 'name' and
            # any other slots-based attributes the host Python may have set)
            try:
                return getattr(obj, member)
            except AttributeError:
                pass
            raise self._err(NameError_, f"class '{obj.name}' has no attribute '{member}'", node)
        elif isinstance(obj, PyLuaModule):
            if member in obj.attributes: return obj.attributes[member]
            raise self._err(NameError_, f"module '{obj.name}' has no attribute '{member}'", node)
        elif isinstance(obj, ModuleProxy):
            return getattr(obj, member)
        elif isinstance(obj, dict):
            try: method = getattr(obj, member)
            except AttributeError: raise self._err(NameError_, f"dict has no attribute '{member}'", node)
            if member in ('keys', 'values', 'items'):
                def wrapped(*args, **kwargs): return list(method(*args, **kwargs))
                return wrapped
            return method
        elif isinstance(obj, list) or isinstance(obj, str):
            try: return getattr(obj, member)
            except AttributeError: raise self._err(NameError_, f"{type(obj).__name__} has no attribute '{member}'", node)
        elif isinstance(obj, SuperProxy):
            method = obj.start_class.get_method(member)
            if method: return BoundMethod(method, obj.instance)
            raise self._err(NameError_, f"super has no attribute '{member}'", node)
        else:
            try: return getattr(obj, member)
            except AttributeError: raise self._err(NameError_, f"object has no attribute '{member}'", node)
    def _index_access(self, obj, index, node=None):
        t = type(obj)
        if t is list or t is tuple or t is str:
            try: return obj[index]
            except IndexError: raise self._err(IndexError_, f"index out of range: {index}", node)
            except TypeError: raise self._err(TypeError_, f"invalid index type: {type(index).__name__}", node)
        elif t is dict:
            try: return obj[index]
            except KeyError: raise self._err(KeyError_, f"key not found: {index}", node)
        elif isinstance(obj, PyLuaInstance):
            # Delegate to __getitem__ via dunder protocol
            try: return obj[index]
            except TypeError: raise self._err(TypeError_, f"instances do not support indexing", node)
        else:
            try: return obj[index]
            except (IndexError, KeyError) as e:
                exc_class = IndexError_ if isinstance(e, IndexError) else KeyError_
                raise self._err(exc_class, str(e), node)
            except Exception as e:
                raise self._err(TypeError_, f"cannot index with {type(index).__name__}: {e}", node)
    def _slice_access(self, obj, start, stop, step, node=None):
        t = type(obj)
        if t is list or t is tuple or t is str: return obj[start:stop:step]
        try:
            return obj[start:stop:step]
        except Exception as e:
            raise self._err(TypeError_, f"cannot slice {type(obj).__name__}: {e}", node)
    def _call_function(self, func, positional_args, keyword_args, star_args, double_star_kwargs, env, node=None):
        if star_args or double_star_kwargs:
            all_positional = list(positional_args)
            for sa in star_args:
                if isinstance(sa, (list, tuple)): all_positional.extend(sa)
                else: all_positional.append(sa)
            all_keywords = dict(keyword_args)
            for dskw in double_star_kwargs:
                if isinstance(dskw, dict): all_keywords.update(dskw)
        else:
            all_positional = positional_args
            all_keywords = dict(keyword_args) if keyword_args else {}
        if isinstance(func, PyLuaFunction): return self._call_pylua_function(func, all_positional, all_keywords, env)
        elif isinstance(func, ClassMethod):
            if func.func.name == 'new': return self._instantiate_class(func.cls, all_positional, all_keywords, env)
            return self._call_pylua_function(func.func, all_positional, all_keywords, env)
        elif isinstance(func, BoundMethod):
            this_class = None; target = func.func
            for cls in func.instance.class_.compute_mro():
                if cls.methods.get(target.name) is target: this_class = cls; break
            return self._call_pylua_function(func.func, all_positional, all_keywords, env, instance=func.instance, this_class=this_class)
        elif isinstance(func, PyLuaClass): return self._instantiate_class(func, all_positional, all_keywords, env)
        elif callable(func):
            try: return func(*all_positional, **all_keywords)
            except PyLuaException: raise
            except Exception as e: raise self._err(PyLuaException, str(e), node)
        else: raise self._err(TypeError_, f"'{type(func).__name__}' object is not callable", node)
    def _call_pylua_function(self, func, positional_args, keyword_args, caller_env, instance=None, this_class=None):
        self._debug_func = func.name
        args = {}; params = func.params; num_params = len(params)
        star_param = func.star_param; double_star_param = func.double_star_param
        # When instance is provided (method call), auto-bind 'self' and
        # bind positional_args starting from params[1].
        if instance is not None and params and params[0] == 'self':
            args['self'] = instance
            bind_params = params[1:]
        else:
            bind_params = params
        num_bind = len(bind_params)
        if star_param is None and double_star_param is None and not keyword_args:
            n = len(positional_args)
            if n > num_bind: raise self._callerr(TypeError_, f"{func.name}() takes {num_bind} positional arguments but {n} were given")
            for i in range(n): args[bind_params[i]] = positional_args[i]
        else:
            for i, arg in enumerate(positional_args):
                if i < num_bind: args[bind_params[i]] = arg
                elif star_param: args.setdefault(star_param, []).append(arg)
                else: raise self._callerr(TypeError_, f"{func.name}() takes {num_bind} positional arguments but {len(positional_args)} were given")
            for name, value in keyword_args.items():
                if name in args: raise self._callerr(TypeError_, f"{func.name}() got multiple values for argument '{name}'")
                if name in bind_params: args[name] = value
                elif name == 'self': continue
                elif double_star_param: args.setdefault(double_star_param, {})[name] = value
                else: raise self._callerr(TypeError_, f"{func.name}() got an unexpected keyword argument '{name}'")
        defaults = func.param_defaults
        for param in bind_params:
            if param not in args:
                if defaults and param in defaults: args[param] = self.evaluate(defaults[param], caller_env)
                else: raise self._callerr(TypeError_, f"{func.name}() missing required argument: '{param}'")
        if star_param and star_param not in args: args[star_param] = []
        if double_star_param and double_star_param not in args: args[double_star_param] = {}
        # Check for generator function (contains yield)
        if func._is_generator is None:
            func._is_generator = _contains_yield(func.body)
        if func._is_generator:
            gen_env_vars = dict(args)
            if instance is not None and 'self' not in gen_env_vars: gen_env_vars['self'] = instance
            if this_class is not None: gen_env_vars['__this_class__'] = this_class
            return PyLuaGenerator(func, gen_env_vars, self)
        # Check for async function
        if func.is_async:
            gen_env_vars = dict(args)
            if instance is not None and 'self' not in gen_env_vars: gen_env_vars['self'] = instance
            if this_class is not None: gen_env_vars['__this_class__'] = this_class
            return _run_pylua_async(func, gen_env_vars, self)
        # Normal execution
        func_env = Environment(parent=func.env); func_env.variables.update(args)
        if instance is not None and 'self' not in func_env.variables: func_env.variables['self'] = instance
        if this_class is not None: func_env.variables['__this_class__'] = this_class
        # Push a call-stack frame so errors raised inside this function can
        # render a proper PyLua traceback. The 'line' field is updated by
        # _execute_block as each statement executes.
        frame = {'name': func.name,
                 'filename': getattr(self, '_current_filename', '<stdin>'),
                 'line': func.body[0].line if func.body else 0}
        self._call_stack.append(frame)
        try:
            self._execute_block(func.body, func_env); return None
        except ReturnSignal as rs: return rs.value
        finally:
            # Pop our frame, but keep the snapshot captured on any in-flight
            # exception intact (snapshots are list copies, not references).
            if self._call_stack and self._call_stack[-1] is frame:
                self._call_stack.pop()
            elif self._call_stack:
                # The frame may not be at the top if an inner call already
                # unwound; remove it by identity to be safe.
                try: self._call_stack.remove(frame)
                except ValueError: pass
    def _instantiate_class(self, cls, positional_args, keyword_args, env):
        # Check for Python parent
        py_parent = None
        for parent in cls.parents:
            if not isinstance(parent, PyLuaClass):
                py_parent = parent
                break
        if py_parent is not None:
            evaluator_ref = self; pylua_cls = cls; method_wrappers = {}
            for method_name, method_func in cls.methods.items():
                if not isinstance(method_func, PyLuaFunction): continue
                def make_wrapper(mf):
                    def wrapper(self_py, *args, **kwargs):
                        pylua_inst = self_py._pylua_instance
                        return evaluator_ref._call_pylua_function(mf, list(args), dict(kwargs), evaluator_ref.global_env, instance=pylua_inst, this_class=pylua_cls)
                    return wrapper
                method_wrappers[method_name] = make_wrapper(method_func)
            pylua_instance = PyLuaInstance(cls)
            def make_init_wrapper():
                def __init__(self_py, *args, **kwargs):
                    self_py._pylua_instance = pylua_instance
                    super(py_cls, self_py).__init__(*args, **kwargs)
                return __init__
            method_wrappers['__init__'] = make_init_wrapper()
            py_cls = type(cls.name, (py_parent,), method_wrappers)
            try:
                py_instance = py_cls(*positional_args, **keyword_args); pylua_instance._py_object = py_instance
                # Call PyLua __init__ or new if defined
                init_method = cls.get_method('__init__')
                if init_method is None:
                    init_method = cls.get_method('new')
                if init_method:
                    self._call_pylua_function(init_method, positional_args, keyword_args, env, instance=pylua_instance, this_class=cls)
                return pylua_instance
            except Exception as e: raise self._callerr(RuntimeError_, f"Failed to instantiate {cls.name}: {e}")
        # Pure PyLua class
        instance = PyLuaInstance(cls)
        init_method = cls.get_method('__init__')
        if init_method is None:
            init_method = cls.get_method('new')
        if init_method:
            self._call_pylua_function(init_method, positional_args, keyword_args, env, instance=instance, this_class=cls)
        return instance
    def _execute_block(self, statements, env):
        dispatch = self._dispatch
        for stmt in statements:
            _hk = getattr(self, "_debug_hook", None)
            if (_hk is not None
                    and not getattr(self, "_debug_in_hook", False)
                    and "l" in getattr(self, "_debug_mask", "")):
                self._debug_in_hook = True
                try:
                    _ln = getattr(stmt, "line", 0)
                    self._debug_line = _ln
                    if isinstance(_hk, PyLuaFunction):
                        self._call_pylua_function(_hk, ["line", _ln], {}, env)
                    elif callable(_hk):
                        _hk("line", _ln)
                except Exception:
                    pass
                finally:
                    self._debug_in_hook = False
            try: dispatch[type(stmt)](stmt, env)
            except PyLuaException as e:
                if e.line is None: e.line = getattr(stmt, 'line', None); e.col = getattr(stmt, 'col', None)
                # Backfill the call stack snapshot if the exception didn't
                # already carry one (e.g. raised inside a builtin).
                if not getattr(e, 'call_stack', None):
                    e.call_stack = list(self._call_stack)
                # Keep the top frame's line number in sync with the offending
                # statement so the reported traceback points at the right place.
                if self._call_stack:
                    self._call_stack[-1]['line'] = getattr(stmt, 'line', self._call_stack[-1].get('line', 0))
                    e.call_stack = list(self._call_stack)
                raise
            except (BreakSignal, ContinueSignal, ReturnSignal): raise
            except NameError as e: raise self._err(NameError_, str(e), stmt)
            except TypeError as e: raise self._err(TypeError_, str(e), stmt)
            except Exception as e: raise self._err(PyLuaException, str(e), stmt)
        return None
    def _assign(self, target, value, env, node=None):
        if isinstance(target, Identifier):
            name = target.name; e = env
            while e is not None:
                v = e.variables
                if name in v: v[name] = value; return
                e = e.parent
            env.variables[name] = value
        elif isinstance(target, MemberAccess):
            obj = self.evaluate(target.obj, env)
            if isinstance(obj, PyLuaInstance): obj.attributes[target.member] = value
            elif isinstance(obj, dict): obj[target.member] = value
            else: setattr(obj, target.member, value)
        elif isinstance(target, IndexAccess):
            obj = self.evaluate(target.obj, env); index = self.evaluate(target.index, env)
            if isinstance(obj, (list, dict)): obj[index] = value
            elif isinstance(obj, PyLuaInstance):
                # Delegate to __setitem__
                try: obj[index] = value
                except TypeError: raise self._err(TypeError_, f"cannot assign to index of {obj.class_.name}", node)
            else:
                try: obj[index] = value
                except Exception as e: raise self._err(TypeError_, f"cannot assign to index of {type(obj).__name__}: {e}", node)
        elif isinstance(target, SliceAccess):
            # Phase 4: slice assignment
            obj = self.evaluate(target.obj, env)
            start = self.evaluate(target.start, env) if target.start else None
            stop = self.evaluate(target.stop, env) if target.stop else None
            step = self.evaluate(target.step, env) if target.step else None
            sl = slice(start, stop, step)
            if isinstance(obj, (list, str, bytes, bytearray)):
                obj[sl] = value
            elif isinstance(obj, PyLuaInstance):
                try: obj[sl] = value
                except TypeError: raise self._err(TypeError_, f"cannot slice-assign to {obj.class_.name}", node)
            else:
                try: obj[sl] = value
                except Exception as e: raise self._err(TypeError_, f"cannot slice-assign to {type(obj).__name__}: {e}", node)
        else: raise self._err(RuntimeError_, "invalid assignment target", node)
    def _case_matches(self, switch_val, case_values, env):
        if isinstance(case_values, CaseRange):
            start = self.evaluate(case_values.start, env); end = self.evaluate(case_values.end, env)
            return start <= switch_val <= end
        elif isinstance(case_values, CaseValueList):
            for v in case_values.values:
                if switch_val == self.evaluate(v, env): return True
            return False
        else: return switch_val == self.evaluate(case_values, env)
    def _evaluate_comprehension(self, node, env, is_dict=False):
        results = {} if is_dict else []; loops = node.loops; evaluate = self.evaluate
        if len(loops) == 1:
            var_name, iterable_expr, filter_expr = loops[0]; iterable = evaluate(iterable_expr, env)
            if is_dict:
                key_expr = node.key_expr; value_expr = node.value_expr
                if filter_expr is None:
                    for item in iterable:
                        inner_env = Environment(parent=env); inner_env.variables[var_name] = item
                        results[evaluate(key_expr, inner_env)] = evaluate(value_expr, inner_env)
                else:
                    for item in iterable:
                        inner_env = Environment(parent=env); inner_env.variables[var_name] = item
                        if is_truthy(evaluate(filter_expr, inner_env)): results[evaluate(key_expr, inner_env)] = evaluate(value_expr, inner_env)
            else:
                element_expr = node.element_expr
                if filter_expr is None:
                    for item in iterable:
                        inner_env = Environment(parent=env); inner_env.variables[var_name] = item
                        results.append(evaluate(element_expr, inner_env))
                else:
                    for item in iterable:
                        inner_env = Environment(parent=env); inner_env.variables[var_name] = item
                        if is_truthy(evaluate(filter_expr, inner_env)): results.append(evaluate(element_expr, inner_env))
            return results
        def recurse(loop_idx, local_env):
            if loop_idx >= len(loops):
                if is_dict: results[evaluate(node.key_expr, local_env)] = evaluate(node.value_expr, local_env)
                else: results.append(evaluate(node.element_expr, local_env))
                return
            var_name, iterable_expr, filter_expr = loops[loop_idx]
            for item in evaluate(iterable_expr, local_env):
                inner_env = Environment(parent=local_env); inner_env.variables[var_name] = item
                if filter_expr and not is_truthy(evaluate(filter_expr, inner_env)): continue
                recurse(loop_idx + 1, inner_env)
        recurse(0, env); return results

# ==================== CLI ====================
def run_source(source, filename="<stdin>"):
    try:
        lexer = Lexer(source, filename); tokens = lexer.tokenize()
        parser = Parser(tokens, filename, source); statements = parser.parse()
        evaluator = Evaluator()
        # Make the current filename available to the call-stack tracker so
        # error frames report the right File path.
        evaluator._current_filename = filename
        # Phase 1: set __name__ to '__main__' for the main script
        evaluator.global_env.define('__name__', '__main__')
        try:
            import os as _os
            def builtin_cwd(): return _os.getcwd()
            evaluator.global_env.define('cwd', builtin_cwd)
            if filename and filename != "<stdin>":
                abs_path = _os.path.abspath(filename); script_directory = os.path.dirname(abs_path)
                evaluator.global_env.define('__file__', abs_path)
                evaluator.global_env.define('__main_script__', abs_path)
                evaluator.global_env.define('__dir__', script_directory)
                def builtin_script_dir(): return script_directory
                evaluator.global_env.define('script_dir', builtin_script_dir)
            else:
                cwd_path = _os.getcwd(); evaluator.global_env.define('__dir__', cwd_path)
                def builtin_script_dir(): return cwd_path
                evaluator.global_env.define('script_dir', builtin_script_dir)
        except Exception: pass
        evaluator.evaluate_program(statements)
    except LexerError as e:
        report_error("SyntaxError", e.message, e.line, e.col,
                     source=source, filename=filename, exception=e)
        sys.exit(1)
    except ParseError as e:
        report_error("SyntaxError", e.message, e.line, e.col,
                     source=source, filename=filename, exception=e)
        sys.exit(1)
    except PyLuaException as e:
        report_error(e.type_name, e.message, e.line, e.col,
                     source=source, filename=filename,
                     call_stack=getattr(e, 'call_stack', None), exception=e)
        sys.exit(1)
    except SystemExit:
        raise
    except Exception as e:
        report_error("RuntimeError", str(e),
                     source=source, filename=filename, exception=e)
        sys.exit(1)

def run_jit(source, filename="<jit>"):
    try:
        from pyluacompiler import compile_pylua_to_py
        import os as _os; import subprocess
        abs_path = _os.path.abspath(filename); script_dir = _os.path.dirname(abs_path)
        output_path = compile_pylua_to_py(abs_path)
        abs_output_path = _os.path.abspath(output_path)
        result = subprocess.run([sys.executable, abs_output_path], cwd=script_dir)
        sys.exit(result.returncode)
    except (LexerError, ParseError) as e:
        report_error("SyntaxError", e.message, e.line, e.col,
                     source=source, filename=filename, exception=e)
        sys.exit(1)
    except SystemExit: raise
    except ImportError:
        run_source(source, filename)
    except Exception as e:
        print(f"PyLuaJITError: {e}", file=sys.stderr)
        print("PyLuaJIT: falling back to interpreter mode.", file=sys.stderr)
        run_source(source, filename)

def _dbg_run(filename):
    """Run a script with line tracing on (added by patchpylua.py)."""
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            source = f.read()
    except UnicodeDecodeError:
        with open(filename, 'r', encoding='utf-8-sig') as f:
            source = f.read()
    except OSError as e:
        print("PyLuaDebugError: %s" % e, file=sys.stderr)
        sys.exit(1)

    abs_path = os.path.abspath(filename)
    script_dir = os.path.dirname(abs_path)
    base = os.path.basename(abs_path)

    def _trace(event, line):
        print("[DEBUG] %s %s:%s" % (event, base, line))

    try:
        lexer = Lexer(source, filename)
        tokens = lexer.tokenize()
        parser = Parser(tokens, filename, source)
        statements = parser.parse()
        evaluator = Evaluator()
        evaluator._current_filename = filename
        evaluator._debug_hook = _trace
        evaluator._debug_mask = "l"
        evaluator._debug_file = abs_path
        g = evaluator.global_env
        g.define('__name__', '__main__')
        g.define('__file__', abs_path)
        g.define('__main_script__', abs_path)
        g.define('__dir__', script_dir)
        g.define('script_dir', lambda: script_dir)
        evaluator.evaluate_program(statements)
    except LexerError as e:
        report_error("SyntaxError", e.message, e.line, e.col,
                     source=source, filename=filename, exception=e)
        sys.exit(1)
    except ParseError as e:
        report_error("SyntaxError", e.message, e.line, e.col,
                     source=source, filename=filename, exception=e)
        sys.exit(1)
    except PyLuaException as e:
        report_error(e.type_name, e.message, e.line, e.col,
                     source=source, filename=filename,
                     call_stack=getattr(e, 'call_stack', None), exception=e)
        sys.exit(1)
    except SystemExit:
        raise
    except Exception as e:
        report_error("RuntimeError", str(e),
                     source=source, filename=filename, exception=e)
        sys.exit(1)


def _print_usage(stream=sys.stderr):
    usage = (
        "Usage:\n"
        "  pylua <file>                  Run a PyLua script file\n"
        "  pylua -c <code>               Run a PyLua one-liner\n"
        "  pylua --jit <file>             Run with the JIT compiler (falls back to interpreter)\n"
        "  pylua --debug <file>           Run with line tracing enabled\n"
        "  pylua --native <file>          Compile to native code and run\n"
        "  pylua --err <file>             Run a script; on error, show a wx GUI window\n"
        "                                with copy-pasteable error text (instead of the CLI)\n"
        "  pylua --err -c <code>          Same as above, but for a one-liner\n"
        "  pylua --err --jit <file>       Combine --err with --jit\n"
        "  pylua --err --debug <file>     Combine --err with --debug\n"
        "  pylua                         No arguments: open a file dialog, or start REPL\n"
        "\n"
        "Error display mode (--err):\n"
        "  When --err is given, any runtime/syntax error is shown in a wxPython\n"
        "  window whose text is pre-selected for easy copying (Ctrl+C), with an\n"
        "  explicit 'Copy to Clipboard' button as a fallback. If wx is not\n"
        "  installed, errors fall back to stderr.\n"
    )
    print(usage, file=stream)


def main():
    argv = list(sys.argv[1:])

    # --- --err flag (mode selector, may be combined with other flags) ---
    # When present, errors are shown in a wx GUI window instead of stderr.
    # It is stripped from argv here so the rest of main() is unchanged.
    if '--err' in argv:
        argv.remove('--err')
        set_error_display_mode('wx')

    if argv:
        first = argv[0]

        # --- NEW: Native Compilation Flag ---
        if first == '--native' and len(argv) > 1:
            filename = argv[1]
            try:
                with open(filename, 'r', encoding='utf-8') as f:
                    source = f.read()
            except UnicodeDecodeError:
                with open(filename, 'r', encoding='utf-8-sig') as f:
                    source = f.read()

            from pyluacompiler import compile_to_native
            compile_to_native(filename)
            return
        # ------------------------------------

        if first == '--debug' and len(argv) > 1:
            _dbg_run(argv[1])
            return
        if first == '--jit' and len(argv) > 1:
            filename = argv[1]
            try:
                with open(filename, 'r', encoding='utf-8') as f: source = f.read()
            except UnicodeDecodeError:
                with open(filename, 'r', encoding='utf-8-sig') as f: source = f.read()
            run_jit(source, filename); return
        if first == '-c':
            if len(argv) > 1: run_source(argv[1])
            else:
                print("Usage: pylua -c <code>", file=sys.stderr); sys.exit(1)
            return
        if first in ('-h', '--help', 'help'):
            _print_usage(sys.stdout)
            return
        # Treat any unknown leading option as an error so users see usage.
        if first.startswith('-') and first != '-':
            print(f"PyLua: unknown option '{first}'", file=sys.stderr)
            _print_usage(sys.stderr)
            sys.exit(2)
        # Default: a filename to run.
        filename = first
        try:
            with open(filename, 'r', encoding='utf-8') as f: source = f.read()
        except UnicodeDecodeError:
            with open(filename, 'r', encoding='utf-8-sig') as f: source = f.read()
        run_source(source, filename); return
    # No filename given: open a file dialog (if a GUI is available) or REPL.
    filename = _pick_file_dialog()
    if filename:
        try:
            with open(filename, 'r', encoding='utf-8') as f: source = f.read()
        except UnicodeDecodeError:
            with open(filename, 'r', encoding='utf-8-sig') as f: source = f.read()
        run_source(source, filename); return
    print("PyLua interactive mode. Type Ctrl+D or Ctrl+C to exit.")
    evaluator = Evaluator(); lines = []; prompt = ">>> "
    evaluator.global_env.define('__name__', '__main__')
    while True:
        try:
            line = input(prompt); lines.append(line); source = "\n".join(lines)
            try:
                lexer = Lexer(source); tokens = lexer.tokenize(); parser = Parser(tokens)
                stmts = parser.parse()
                if stmts or not source.strip(): evaluator.evaluate_program(stmts); lines = []; prompt = ">>> "
                else: prompt = "... "
            except (LexerError, ParseError) as e:
                if "Expected" in str(e) and any(kw in str(e) for kw in ["END", "THEN", "DO"]): prompt = "... "; continue
                # In the REPL, surface the formatted context (filename is <stdin>).
                report_error("SyntaxError", e.message, e.line, e.col,
                             source=source, filename="<stdin>", exception=e)
                lines = []; prompt = ">>> "
        except EOFError: print(); break
        except KeyboardInterrupt: print(); lines = []; prompt = ">>> "

def _pick_file_dialog():
    try:
        import wx; app = wx.App(False); app.SetExitOnFrameDelete(False)
        dlg = wx.FileDialog(None, "Open file", wildcard="All files (*.*)|*.*", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
        path = None
        if dlg.ShowModal() == wx.ID_OK: path = dlg.GetPath()
        dlg.Destroy(); app.Destroy(); return path
    except Exception: pass
    try:
        import tkinter as tk; from tkinter import filedialog
        root = tk.Tk(); root.withdraw()
        path = filedialog.askopenfilename(title="Open file", filetypes=[("All files", "*.*")])
        root.destroy(); return path or None
    except Exception: return None

if __name__ == '__main__': main()
