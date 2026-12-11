"""reb - a standalone Rebol-like dialect interpreter for Python.

Blocks are first-class unevaluated data, words are resolved at `do` time,
and Python modules imported with `import` are used directly through paths
(e.g. `math/sqrt 16`). GUI dialect: `view [ ... ]` drives reb_gui (with
pylua_gui as a fallback). No part of the reb package requires pylua.
"""
from .evaluator import Context, Evaluator, Native
from .lexer import lex
from .natives import make_global_context, run_file, run_module, run_source, run_values
from .values import (
    NONE, Block, GetWord, LitWord, Pair, Paren, Path, RebolError,
    RebolFunction, SetPath, SetWord, ThrownSignal, Word, form_value,
    mold_value,
)

__all__ = [
    "lex", "run_source", "run_file", "run_module", "run_values",
    "make_global_context", "Context", "Evaluator", "Native", "RebolError",
    "Block", "Paren", "Word", "SetWord", "GetWord", "LitWord", "Path",
    "SetPath",
    "Pair", "RebolFunction", "NONE", "form_value", "mold_value",
    "ThrownSignal",
]

__version__ = "0.2.0"
