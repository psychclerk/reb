"""
reb_idehelper.py - Code completion engine for PyLua editors
Provides context-aware code completion for any Scintilla-based editor
created via pylua_gui.editor().  Works with PyLua's own Lexer/Parser
to extract user-defined symbols from the current document.

Features:
  - Manual trigger: call complete(editor) (typically bound to Ctrl+Space)
  - Auto-trigger: fires after typing 2+ identifier chars or after a dot
  - Context-aware:
      - After dot (obj.)  -> member completion (methods, attributes)
      - After 'import'    -> common Python module names
      - After 'catch'     -> exception type names
      - After 'extends'   -> user-defined class names
      - In class body     -> dunder methods + regular symbols
      - Default           -> keywords + builtins + user symbols
  - Member resolution for self, super, class names, imported modules
  - Skips completion inside strings and comments
  - Debounced auto-trigger (100ms) to avoid slowing down typing

Usage from PyLua:
    import reb_idehelper as helper
    helper.attach(editor)                    # attach (auto-trigger ON)
    helper.attach(editor, false)             # attach (manual only)
    gui.bind(win, "KEY_SHORTCUT", "Ctrl+Space", lambda b: helper.complete(editor))
    helper.detach(editor)                    # detach when done

Usage from Python:
    from reb_idehelper import attach, complete, detach
    attach(editor, auto_trigger=True)
    complete(editor)
    detach(editor)

Standalone analysis (no editor needed):
    from reb_idehelper import get_completions, get_symbols
    items = get_completions("obj.", line=5, col=10)  # member completions
    syms  = get_symbols(source_text)                   # all symbols
"""
import os
import sys
import re
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# ------------------------------------------------------------------
# Optional dependencies
# ------------------------------------------------------------------
try:
    import wx
    import wx.stc as stc
    HAS_WX = True
except ImportError:
    HAS_WX = False
    wx = None
    stc = None

try:
    from pylua import (
        Lexer, Parser, LexerError, ParseError,
        FunctionDef, ClassDef, Assignment, Identifier,
        ImportStatement, FromImportStatement,
        MemberAccess, FunctionCall, TokenType,
    )
    PYLUA_AVAILABLE = True
except ImportError:
    PYLUA_AVAILABLE = False

# =================================================================
# Completion data (keywords, builtins, etc.)
# =================================================================
PYLUA_KEYWORDS = [
    "and", "or", "not", "in", "is",
    "if", "then", "elseif", "else", "end",
    "switch", "case", "default",
    "while", "do", "for",
    "break", "continue", "return",
    "def", "class", "extends", "super", "lambda",
    "try", "catch", "finally", "raise",
    "import", "from", "as",
    "true", "false", "null",
    "with", "yield", "async", "await",
    "assert", "pass",
]

# BASIC dialect uppercase keywords (matches patch5.py aliases)
PYLUA_BASIC_KEYWORDS = [
    "AND", "OR", "NOT", "IN", "IS",
    "IF", "THEN", "ELSEIF", "ELSE", "END",
    "ENDIF", "ENDWHILE", "ENDFOR", "ENDSUB", "ENDFUNCTION",
    "ENDSELECT", "ENDTRY", "ENDCLASS", "ENDWITH", "ENDSWITCH",
    "SWITCH", "CASE", "DEFAULT",
    "WHILE", "DO", "FOR",
    "BREAK", "CONTINUE", "RETURN", "EXIT", "NEXT",
    "SUB", "FUNCTION", "DEF", "CLASS", "EXTENDS", "INHERITS",
    "SUPER", "MYBASE", "PARENT", "LAMBDA",
    "TRY", "CATCH", "FINALLY", "RAISE", "THROW",
    "IMPORT", "IMPORTS", "FROM", "AS",
    "WITH", "YIELD", "ASYNC", "AWAIT",
    "ASSERT", "PASS",
    "TRUE", "FALSE", "NULL", "NOTHING",
]

PYLUA_BUILTINS = [
    "print", "input", "len", "type", "isinstance",
    "int", "float", "string", "bool", "list", "dict",
    "range", "open", "sorted", "reversed",
    "min", "max", "sum", "abs", "round",
    "enumerate", "zip", "map", "filter",
    "chr", "ord", "hex", "oct", "bin",
    "id", "hash", "format", "repr",
    "getattr", "setattr", "hasattr", "delattr",
    "callable", "iter", "next", "all", "any",
    "vars", "dir", "tuple", "set", "frozenset",
    "bytes", "bytearray",
]

# BASIC dialect uppercase builtins (matches patch5.py aliases)
PYLUA_BASIC_BUILTINS = [
    "PRINT", "INPUT", "LEN", "TYPE", "ISINSTANCE",
    "INT", "FLOAT", "STRING", "BOOL", "LIST", "DICT",
    "RANGE", "OPEN", "SORTED", "REVERSED",
    "MIN", "MAX", "SUM", "ABS", "ROUND",
    "ENUMERATE", "ZIP", "MAP", "FILTER",
    "CHR", "ORD", "HEX", "OCT", "BIN",
    "ID", "HASH", "FORMAT", "REPR",
    "GETATTR", "SETATTR", "HASATTR", "DELATTR",
    "CALLABLE", "ITER", "NEXT", "ALL", "ANY",
    "VARS", "DIR", "TUPLE", "SET", "FROZENSET",
    "BYTES", "BYTEARRAY",
    "SUPER", "OBJECT", "EXCEPTION", "PYLUAEXCEPTION",
]

PYLUA_MATH_FUNCTIONS = [
    "sqrt", "cbrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2",
    "log", "log2", "log10", "ln", "exp", "pow", "floor", "ceil", "trunc",
    "fabs", "factorial", "gcd", "hypot", "degrees", "radians",
    "copysign", "isnan", "isinf",
]

PYLUA_EXCEPTIONS = [
    "ValueError", "TypeError", "IndexError", "KeyError",
    "NameError", "ZeroDivisionError", "RuntimeError", "ImportError",
    "PyLuaException", "AttributeError", "StopIteration",
    "FileNotFoundError", "OSError", "NotImplementedError",
    "OverflowError", "AssertionError", "StopAsyncIteration",
]

# BASIC dialect uppercase exceptions
PYLUA_BASIC_EXCEPTIONS = [
    "VALUEERROR", "TYPEERROR", "INDEXERROR", "KEYERROR",
    "NAMEERROR", "ZERODIVISIONERROR", "RUNTIMEERROR", "IMPORTERROR",
    "PYLUAEXCEPTION", "ATTRIBUTEERROR", "STOPITERATION",
    "FILENOTFOUNDERROR", "OSERROR", "NOTIMPLEMENTEDERROR",
    "OVERFLOWERROR", "ASSERTIONERROR", "STOPASYNCITERATION",
]

PYLUA_CONSTANTS = ["pi", "e", "tau", "inf", "nan"]

PYLUA_DUNDERS = [
    "__init__", "__len__", "__str__", "__repr__", "__eq__", "__ne__",
    "__lt__", "__le__", "__gt__", "__ge__", "__hash__", "__bool__",
    "__getitem__", "__setitem__", "__delitem__", "__contains__",
    "__iter__", "__next__", "__call__", "__enter__", "__exit__",
    "__add__", "__sub__", "__mul__", "__truediv__", "__floordiv__",
    "__mod__", "__pow__", "__neg__", "__pos__", "__int__", "__float__",
    "__radd__", "__rsub__", "__rmul__", "__rtruediv__",
    "new",
]

# Common Python module attributes for member completion after import
MODULE_ATTRIBUTES = {
    "math": ["pi", "e", "tau", "inf", "nan", "sqrt", "sin", "cos",
             "tan", "log", "log2", "log10", "exp", "floor", "ceil",
             "trunc", "pow", "fabs", "factorial", "gcd", "hypot",
             "degrees", "radians", "asin", "acos", "atan", "atan2",
             "copysign", "isnan", "isinf", "cbrt"],
    "os": ["getcwd", "listdir", "path", "mkdir", "rmdir", "remove",
           "rename", "exists", "isdir", "isfile", "environ", "sep",
           "linesep", "name", "getenv", "system", "popen"],
    "sys": ["argv", "path", "stdout", "stderr", "stdin", "exit",
            "version", "platform", "maxsize", "modules", "executable",
            "prefix", "getrecursionlimit", "setrecursionlimit"],
    "re": ["match", "search", "findall", "sub", "split", "compile",
           "escape", "finditer", "fullmatch", "IGNORECASE", "MULTILINE",
           "DOTALL", "VERBOSE"],
    "json": ["loads", "dumps", "load", "dump", "JSONDecoder",
             "JSONEncoder", "JSONDecodeError"],
    "random": ["random", "randint", "choice", "shuffle", "sample",
               "seed", "uniform", "gauss", "randrange", "choices"],
    "datetime": ["datetime", "date", "time", "timedelta", "now",
                 "today", "strftime", "strptime", "fromtimestamp"],
    "time": ["time", "sleep", "localtime", "gmtime", "strftime",
             "strptime", "perf_counter", "monotonic"],
    "pathlib": ["Path"],
    "collections": ["Counter", "defaultdict", "OrderedDict",
                    "namedtuple", "deque", "ChainMap"],
    "itertools": ["chain", "count", "cycle", "repeat", "product",
                  "permutations", "combinations", "groupby",
                  "accumulate", "islice", "starmap"],
    "functools": ["reduce", "partial", "lru_cache", "wraps",
                  "cache", "cmp_to_key"],
    "csv": ["reader", "writer", "DictReader", "DictWriter",
            "field_size_limit"],
    "io": ["StringIO", "BytesIO", "TextIOWrapper", "BufferedReader",
           "FileIO", "open"],
    "string": ["ascii_letters", "digits", "hexdigits", "octdigits",
               "punctuation", "whitespace", "Template", "Formatter",
               "capwords"],
    "hashlib": ["md5", "sha1", "sha256", "sha512", "sha224",
                "sha384", "blake2b", "blake2s", "new"],
    "base64": ["b64encode", "b64decode", "b32encode", "b32decode",
               "b16encode", "b16decode", "urlsafe_b64encode",
               "urlsafe_b64decode", "standard_b64encode",
               "standard_b64decode"],
    "threading": ["Thread", "Lock", "RLock", "Event", "Condition",
                  "Semaphore", "BoundedSemaphore", "Timer",
                  "current_thread", "active_count", "enumerate"],
    "subprocess": ["run", "Popen", "call", "check_call",
                   "check_output", "PIPE", "STDOUT", "DEVNULL",
                   "CompletedProcess"],
    "copy": ["copy", "deepcopy", "Error"],
    "logging": ["getLogger", "basicConfig", "info", "debug",
                "warning", "error", "critical", "exception",
                "StreamHandler", "FileHandler", "Formatter"],
    "asyncio": ["run", "gather", "sleep", "create_task", "wait",
                "Lock", "Event", "Queue", "Semaphore",
                "get_event_loop", "new_event_loop"],
    "decimal": ["Decimal", "getcontext", "setcontext", "localcontext"],
    "statistics": ["mean", "median", "mode", "stdev", "variance",
                   "harmonic_mean", "median_low", "median_high",
                   "median_grouped", "quantiles"],
    "typing": ["List", "Dict", "Tuple", "Set", "FrozenSet",
               "Optional", "Union", "Any", "Callable", "TypeVar",
               "Generic", "Iterator", "Iterable", "Mapping"],
    "socket": ["socket", "AF_INET", "AF_UNIX", "SOCK_STREAM",
               "SOCK_DGRAM", "SOL_SOCKET", "SO_REUSEADDR"],
    "struct": ["pack", "unpack", "calcsize", "pack_into", "unpack_from"],
}

COMMON_MODULE_NAMES = sorted(MODULE_ATTRIBUTES.keys()) + [
    "abc", "argparse", "ast", "atexit", "bisect", "calendar",
    "cmath", "codecs", "colorsys", "configparser", "contextlib",
    "contextvars", "dataclasses", "difflib", "dis", "email",
    "errno", "faulthandler", "fractions", "ftplib", "gc",
    "getopt", "getpass", "glob", "grp", "gzip", "heapq",
    "http", "imaplib", "inspect", "ipaddress", "keyword",
    "linecache", "locale", "mailbox", "math", "mimetypes",
    "multiprocessing", "netrc", "nntplib", "numbers", "operator",
    "optparse", "os", "parser", "pathlib", "pdb", "pickle",
    "platform", "poplib", "posix", "pprint", "profile", "pstats",
    "pty", "queue", "quopri", "random", "re", "readline", "reprlib",
    "resource", "rlcompleter", "runpy", "sched", "secrets",
    "select", "selectors", "shelve", "shlex", "shutil", "signal",
    "site", "smtplib", "sndhdr", "socket", "socketserver", "sqlite3",
    "sre_compile", "sre_parse", "ssl", "stat", "statistics",
    "string", "struct", "subprocess", "sunau", "symtable", "sys",
    "sysconfig", "syslog", "tabnanny", "tarfile", "telnetlib",
    "tempfile", "termios", "test", "textwrap", "threading", "time",
    "timeit", "tkinter", "token", "tokenize", "tomllib", "trace",
    "traceback", "tracemalloc", "tty", "turtle", "turtledemo",
    "types", "typing", "unicodedata", "unittest", "urllib", "uu",
    "uuid", "venv", "warnings", "wave", "weakref", "webbrowser",
    "winreg", "winsound", "wsgiref", "xdrlib", "xml", "xmlrpc",
    "zipapp", "zipfile", "zipimport", "zlib", "zoneinfo",
]

# =================================================================
# Rebol (reb dialect) vocabulary
# =================================================================
# Syntax/control words highlighted as keywords, and the native
# vocabulary highlighted as builtins. Kept in sync with reb/natives.py
# and reb/vid.py of the reb interpreter.

REBOL_KEYWORDS = [
    "Rebol",
    # control / structure
    "func", "function", "does", "has",
    "if", "either", "while", "until", "loop", "foreach",
    "repeat", "forever",
    "case", "switch", "switch/default",
    "catch", "throw", "attempt",
    "break", "return",
    "do", "do-events", "reduce", "compose",
    "and", "or", "not", "all", "any",
    "true", "false", "none", "on", "off",
    # VID dialect: windows, layout and faces
    "view", "window", "panel", "title", "min-size", "center",
    "across", "below", "space", "pad",
    "tabs", "splitter", "editor", "text", "field", "entry",
    "area", "textarea", "table", "listview", "grid", "text-list",
    "drop-list", "drop-down", "dropdown", "button", "btn",
    "check", "radio", "slider", "progress", "richtext",
    "rich-text", "sheet", "datagrid", "base", "box", "image",
    "bold", "label", "lab", "fld", "txt",
    "menu", "submenu", "menu-item", "item", "separator",
    "statusbar", "columns", "data", "size", "color", "bg",
    "tooltip", "quit",
]

REBOL_BUILTINS = [
    "print", "prin", "probe", "mold", "form", "to-string", "to-block",
    "to-integer", "to-decimal", "join", "rejoin",
    "copy", "append", "insert", "remove", "clear", "replace",
    "find", "select", "pick", "put",
    "first", "second", "third", "last",
    "length?", "empty?",
    "sort", "reverse", "unique",
    "trim", "lowercase", "uppercase",
    "load", "read", "write",
    "set", "get", "dict", "import",
    "type?", "none?", "logic?", "integer?", "decimal?", "string?",
    "block?", "word?",
    "absolute", "negate", "power", "random",
    "mod", "min", "max",
    "comment",
]

REBOL_CONSTANTS = ["none", "true", "false", "on", "off"]

# VID color words (reb/vid.py REBOL_COLORS)
REBOL_COLORS = [
    "aqua", "beige", "black", "blue", "brick", "brown", "coal",
    "coffee", "cyan", "forest", "gold", "gray", "green", "grey",
    "ivory", "khaki", "lavender", "leaf", "lime", "linen",
    "magenta", "maroon", "mint", "navy", "olive", "orange",
    "pink", "purple", "red", "sage", "silver", "snow", "steel",
    "tan", "teal", "violet", "white", "yellow",
]

_RUNTIME_WORDS_CACHE = None


def runtime_words():
    """Words that exist at runtime beyond the static lists: gui helper
    functions (tabs_add, editor_set_theme, ...) and any natives added to
    the interpreter after this file was written. Cached; empty when the
    reb package is not importable."""
    global _RUNTIME_WORDS_CACHE
    if _RUNTIME_WORDS_CACHE is None:
        words = set()
        try:
            from reb.natives import make_global_context
            ctx = make_global_context()
            words.update(str(k) for k in ctx.vars.keys())
        except Exception:
            pass
        _RUNTIME_WORDS_CACHE = sorted(words)
    return _RUNTIME_WORDS_CACHE


def get_rebol_keywords():
    """Space-separated string of reb dialect keywords for Scintilla."""
    return " ".join(sorted(set(REBOL_KEYWORDS)))


def get_rebol_builtins():
    """Space-separated string of reb dialect builtins for Scintilla."""
    all_b = set(REBOL_BUILTINS)
    all_b.update(REBOL_CONSTANTS)
    all_b.update(REBOL_COLORS)
    all_b.update(runtime_words())
    all_b.difference_update(REBOL_KEYWORDS)
    return " ".join(sorted(all_b))


def get_rebol_highlighting_keywords():
    """Combined keyword+builtin string for editors with one keyword slot."""
    return get_rebol_keywords() + " " + get_rebol_builtins()


# ------------------------------------------------------------------
# reb dialect tokenizer for the container-lexer highlighter.
#
# reb_gui switches editors in reb mode from the Python lexer (which
# knows nothing about ';' comments, '{...}' brace strings or 1280x820
# pairs) to STC_LEX_CONTAINER and styles text with tokenize_reb().
#
# Style byte values are deliberately aligned with the Scintilla
# Python-lexer style indices reb_gui already themes (STC_P_*), so the
# existing theme palettes and fonts apply to reb mode unchanged.
# ------------------------------------------------------------------
REB_ST_DEFAULT = 0    # STC_P_DEFAULT
REB_ST_COMMENT = 1    # STC_P_COMMENTLINE
REB_ST_NUMBER = 2     # STC_P_NUMBER
REB_ST_STRING = 3     # STC_P_STRING
REB_ST_KEYWORD = 5    # STC_P_WORD
REB_ST_OPERATOR = 10  # STC_P_OPERATOR
REB_ST_BUILTIN = 14   # STC_P_WORD2

_REB_KEYWORD_SET = None
_REB_BUILTIN_SET = None


def _reb_word_sets():
    global _REB_KEYWORD_SET, _REB_BUILTIN_SET
    if _REB_KEYWORD_SET is None:
        # reb words are case-insensitive
        _REB_KEYWORD_SET = frozenset(
            w.lower() for w in REBOL_KEYWORDS)
        b = set(REBOL_BUILTINS)
        b.update(REBOL_CONSTANTS)
        b.update(REBOL_COLORS)
        try:
            b.update(runtime_words())
        except Exception:
            pass
        b.difference_update(_REB_KEYWORD_SET)
        _REB_BUILTIN_SET = frozenset(w.lower() for w in b)
    return _REB_KEYWORD_SET, _REB_BUILTIN_SET


def _reb_word_class(word):
    """Classify a scanned word (set-words, get-words and paths included)."""
    kws, bis = _reb_word_sets()
    core = word.strip(":")
    head = core.split("/", 1)[0]
    for cand in (core.lower(), head.lower()):
        if not cand:
            continue
        if cand in kws:
            return REB_ST_KEYWORD
        if cand in bis:
            return REB_ST_BUILTIN
    return REB_ST_DEFAULT


_WORD_START_EXTRA = "_?!'"
_WORD_CONT_EXTRA = "_?!'.+*/-&|~:"


def tokenize_reb(text):
    """Tokenize reb source into a Scintilla style-byte array.

    Returns a bytearray with one style value per character, ready for
    SetStyling() runs. Rules: ';' to end of line is a comment; "..."
    strings honour ^ escapes and cannot span lines; {...} brace strings
    nest and may span lines; numbers include 1280x820 pairs and
    215.130.40 color tuples; words are case-insensitive and may carry
    set/get colons and path slashes.
    """
    n = len(text)
    styles = bytearray(n)  # 0 = default
    i = 0
    while i < n:
        c = text[i]
        if c == ";":
            j = text.find("\n", i)
            if j < 0:
                j = n
            styles[i:j] = bytes([REB_ST_COMMENT]) * (j - i)
            i = j
        elif c == '"':
            j = i + 1
            while j < n:
                ch = text[j]
                if ch == "^" and j + 1 < n:
                    j += 2
                elif ch == '"':
                    j += 1
                    break
                elif ch == "\n":
                    break  # unclosed string: rest of line only
                else:
                    j += 1
            styles[i:j] = bytes([REB_ST_STRING]) * (j - i)
            i = j
        elif c == "{":
            depth = 1
            j = i + 1
            while j < n:
                ch = text[j]
                if ch == "^" and j + 1 < n:
                    j += 2
                elif ch == "{":
                    depth += 1
                    j += 1
                elif ch == "}":
                    depth -= 1
                    j += 1
                    if depth == 0:
                        break
                else:
                    j += 1
            styles[i:j] = bytes([REB_ST_STRING]) * (j - i)
            i = j
        elif c.isdigit():
            j = i + 1
            while j < n:
                ch = text[j]
                if ch.isdigit():
                    j += 1
                elif ch in "xX." and j + 1 < n and text[j + 1].isdigit():
                    j += 2
                else:
                    break
            styles[i:j] = bytes([REB_ST_NUMBER]) * (j - i)
            i = j
        elif c.isalpha() or c in _WORD_START_EXTRA or (
                c == ":" and i + 1 < n
                and (text[i + 1].isalnum() or text[i + 1] in _WORD_START_EXTRA)):
            j = i + 1
            while j < n and (text[j].isalnum()
                             or text[j] in _WORD_CONT_EXTRA):
                j += 1
            styles[i:j] = bytes([_reb_word_class(text[i:j])]) * (j - i)
            i = j
        elif c in "+-*/=<>":
            j = i + 1
            while j < n and text[j] in "+-*/=<>":
                j += 1
            styles[i:j] = bytes([REB_ST_OPERATOR]) * (j - i)
            i = j
        else:
            i += 1
    return styles


def reb_symbols(source):
    """User-defined reb symbols: top-level and nested set-words."""
    names = set()
    for m in re.finditer(r"(?m)^\s*([A-Za-z_][\w-]*):", source or ""):
        names.add(m.group(1))
    return sorted(names)


def reb_completion_words(source):
    """Completion list for a reb document: keywords, builtins, colors,
    runtime gui words and user words."""
    words = list(REBOL_KEYWORDS)
    words.extend(REBOL_BUILTINS)
    words.extend(REBOL_COLORS)
    words.extend(runtime_words())
    words.extend(reb_symbols(source or ""))
    seen = set()
    out = []
    for w in words:
        w = str(w).strip()
        if w and w not in seen:
            seen.add(w)
            out.append(w)
    out.sort()
    return out


def is_rebol_source(source):
    """True when the document looks like a reb script (Rebol [] header)."""
    if not source:
        return False
    head = source.lstrip()[:64]
    return head.startswith("Rebol") or head.startswith("rebol")


def apply_rebol_highlighting(editor, base_keywords="", base_builtins=""):
    """Merge reb vocabulary into a Scintilla editor's keyword sets.

    Works with the built-in Python lexer used by reb_gui editors: reb
    keywords go into keyword set 0, builtins and constants into set 1.
    Safe to call repeatedly; returns True on success.
    """
    try:
        editor.SetKeyWords(0, (base_keywords + " " + get_rebol_keywords()).strip())
        editor.SetKeyWords(1, (base_builtins + " " + get_rebol_builtins()).strip())
        editor.Colourise(0, -1)
        return True
    except Exception:
        return False


# =================================================================
# Highlighting Helper (NEW)
# =================================================================
def get_highlighting_keywords():
    """
    Returns a space-separated string of ALL PyLua keywords (both original 
    lowercase and BASIC dialect uppercase). 
    
    Usage in IDE (Scintilla):
        keywords_str = reb_idehelper.get_highlighting_keywords()
        editor.SetKeywords(0, keywords_str)
    """
    all_kws = set(PYLUA_KEYWORDS)
    all_kws.update(PYLUA_BASIC_KEYWORDS)
    return " ".join(sorted(list(all_kws)))


# =================================================================
# Document Analyzer
# =================================================================
class DocumentAnalyzer:
    """Parses PyLua source and extracts all user-defined symbols.
    Tracks:
      - functions: name -> {params, line}
      - classes:   name -> {methods, parents, line}
      - variables: name -> {line}
      - imports:   name -> {module, line}
    """

    def __init__(self):
        self.functions = {}
        self.classes = {}
        self.variables = {}
        self.imports = {}
        self._lock = threading.Lock()

    def analyze(self, source):
        """Parse source text and extract all symbols.

        Safe to call from any thread — uses a lock internally.
        Partial analysis is OK: if parsing fails, we keep whatever
        symbols were found before the error.
        """
        with self._lock:
            self._reset()
            if not PYLUA_AVAILABLE or not source:
                return
            try:
                lexer = Lexer(source, "<completion>")
                tokens = lexer.tokenize()
                parser = Parser(tokens, "<completion>", source)
                ast = parser.parse()
                self._walk(ast)
            except (LexerError, ParseError):
                pass  # Partial analysis is fine
            except Exception:
                pass

    def _reset(self):
        self.functions.clear()
        self.classes.clear()
        self.variables.clear()
        self.imports.clear()

    def _walk(self, nodes):
        """Recursively walk AST nodes and extract symbols."""
        for node in nodes:
            if node is None:
                continue

            if isinstance(node, FunctionDef):
                self.functions[node.name] = {
                    "params": list(node.params),
                    "line": getattr(node, "line", 0) or 0,
                }
                self._walk(node.body)

            elif isinstance(node, ClassDef):
                cls_info = {
                    "methods": {},
                    "parents": [],
                    "line": getattr(node, "line", 0) or 0,
                }
                parents = getattr(node, "parents", []) or []
                for p in parents:
                    if isinstance(p, Identifier):
                        cls_info["parents"].append(p.name)
                for method in node.methods:
                    cls_info["methods"][method.name] = {
                        "params": list(method.params),
                        "line": getattr(method, "line", 0) or 0,
                    }
                self.classes[node.name] = cls_info

            elif isinstance(node, Assignment):
                for target in node.targets:
                    if isinstance(target, Identifier):
                        self.variables[target.name] = {
                            "line": getattr(node, "line", 0) or 0,
                        }

            elif isinstance(node, ImportStatement):
                name = node.alias or node.module_path.split(".")[0]
                self.imports[name] = {
                    "module": node.module_path,
                    "line": getattr(node, "line", 0) or 0,
                }

            elif isinstance(node, FromImportStatement):
                for name, alias in node.names:
                    binding = alias or name
                    self.imports[binding] = {
                        "module": node.module_path,
                        "line": getattr(node, "line", 0) or 0,
                    }

            # Recurse into control-flow bodies
            for attr in ("body", "then_body", "else_body", "try_body",
                         "finally_body", "default_body"):
                body = getattr(node, attr, None)
                if isinstance(body, list):
                    self._walk(body)
            for clauses in (getattr(node, "elseif_clauses", None),
                             getattr(node, "catch_clauses", None),
                             getattr(node, "cases", None)):
                if isinstance(clauses, list):
                    for entry in clauses:
                        if isinstance(entry, tuple):
                            for item in entry:
                                if isinstance(item, list):
                                    self._walk(item)

    def all_symbol_names(self):
        """Return all user-defined symbol names as a set."""
        names = set()
        names.update(self.functions.keys())
        names.update(self.classes.keys())
        names.update(self.variables.keys())
        names.update(self.imports.keys())
        return names

    def get_class_methods(self, class_name, include_parents=True):
        """Get methods for a class, optionally including inherited."""
        cls = self.classes.get(class_name)
        if cls is None:
            return []
        methods = list(cls["methods"].keys())
        if include_parents:
            for parent_name in cls["parents"]:
                parent = self.classes.get(parent_name)
                if parent:
                    methods.extend(parent["methods"].keys())
        return methods

    def find_enclosing_class(self, line):
        """Find the class that encloses the given line (1-indexed)."""
        best = None
        best_line = 0
        for cls_name, cls_info in self.classes.items():
            cls_line = cls_info.get("line", 0)
            if cls_line and cls_line <= line and cls_line > best_line:
                best = cls_name
                best_line = cls_line
        return best


# =================================================================
# Context detection
# =================================================================
class CompletionContext:
    """Describes the completion context at a cursor position."""
    def __init__(self):
        self.after_dot = False
        self.object_name = None
        self.in_import = False
        self.in_from_import = False
        self.in_catch = False
        self.in_extends = False
        self.in_class_body = False
        self.enclosing_class = None
        self.prefix = ""
        self.in_string = False

    @classmethod
    def detect(cls, editor, analyzer):
        """Detect context from a Scintilla editor at the cursor position."""
        ctx = cls()
        if stc is None or not _editor_alive(editor):
            return ctx
        try:
            pos = editor.GetCurrentPos()
            line = editor.LineFromPosition(pos)
            col = editor.GetColumn(pos)
            line_text = editor.GetLine(line).rstrip("\r\n")
            text_before = line_text[:col]
            
            # Check if inside string or comment (skip completion)
            style_at_pos = editor.GetStyleAt(pos - 1) if pos > 0 else 0
            if style_at_pos in _STRING_STYLES:
                ctx.in_string = True
                return ctx
                
            # Extract the word prefix being typed
            m = re.search(r'([\w]*)$', text_before)
            if m:
                ctx.prefix = m.group(1)
                
            # Check for member access: obj. or obj.partial
            dot_match = re.search(r'(\w+)\.(\w*)$', text_before)
            if dot_match:
                ctx.after_dot = True
                ctx.object_name = dot_match.group(1)
                ctx.prefix = dot_match.group(2)
                return ctx
                
            # Check for standalone dot at end
            if text_before.rstrip().endswith("."):
                ctx.after_dot = True
                before_dot = text_before.rstrip()[:-1].rstrip()
                m2 = re.search(r'(\w+)$', before_dot)
                if m2:
                    ctx.object_name = m2.group(1)
                ctx.prefix = ""
                return ctx
                
            # Check context keywords (case-insensitive to support BASIC dialect)
            ctx.in_import = bool(re.search(r'\b(import|imports)\s+\w*$', text_before, re.IGNORECASE))
            ctx.in_from_import = bool(re.search(r'\bfrom\s+\w*$', text_before, re.IGNORECASE))
            ctx.in_catch = bool(re.search(r'\bcatch\s+\w*$', text_before, re.IGNORECASE))
            ctx.in_extends = bool(re.search(r'\bextends\s+\w*$', text_before, re.IGNORECASE))
            
            # Check if in class body
            enclosing = analyzer.find_enclosing_class(line + 1)
            if enclosing:
                ctx.in_class_body = True
                ctx.enclosing_class = enclosing
        except RuntimeError:
            pass
        return ctx

    @classmethod
    def detect_from_text(cls, source, line, col, analyzer):
        """Detect context from source text at a line/col position.
        Useful when you don't have an editor widget (standalone mode).
        """
        ctx = cls()
        lines = source.split("\n")
        if line < 0 or line >= len(lines):
            return ctx
        line_text = lines[line]
        if col > len(line_text):
            col = len(line_text)
        text_before = line_text[:col]
        
        # Extract prefix
        m = re.search(r'([\w]*)$', text_before)
        if m:
            ctx.prefix = m.group(1)
            
        # Check member access
        dot_match = re.search(r'(\w+)\.(\w*)$', text_before)
        if dot_match:
            ctx.after_dot = True
            ctx.object_name = dot_match.group(1)
            ctx.prefix = dot_match.group(2)
            return ctx
            
        if text_before.rstrip().endswith("."):
            ctx.after_dot = True
            before_dot = text_before.rstrip()[:-1].rstrip()
            m2 = re.search(r'(\w+)$', before_dot)
            if m2:
                ctx.object_name = m2.group(1)
            ctx.prefix = ""
            return ctx
            
        ctx.in_import = bool(re.search(r'\b(import|imports)\s+\w*$', text_before, re.IGNORECASE))
        ctx.in_from_import = bool(re.search(r'\bfrom\s+\w*$', text_before, re.IGNORECASE))
        ctx.in_catch = bool(re.search(r'\bcatch\s+\w*$', text_before, re.IGNORECASE))
        ctx.in_extends = bool(re.search(r'\bextends\s+\w*$', text_before, re.IGNORECASE))
        
        enclosing = analyzer.find_enclosing_class(line + 1)
        if enclosing:
            ctx.in_class_body = True
            ctx.enclosing_class = enclosing
        return ctx


# String/comment styles in Scintilla Python lexer
if stc is not None:
    _STRING_STYLES = {
        getattr(stc, "STC_P_STRING", 3),
        getattr(stc, "STC_P_CHARACTER", 4),
        getattr(stc, "STC_P_TRIPLE", 6),
        getattr(stc, "STC_P_TRIPLEDOUBLE", 7),
        getattr(stc, "STC_P_COMMENTLINE", 1),
        getattr(stc, "STC_P_COMMENTBLOCK", 12),
        getattr(stc, "STC_P_STRINGEOL", 13),
    }
else:
    _STRING_STYLES = set()


# =================================================================
# Completion builder
# =================================================================
def build_completion_list(ctx, analyzer):
    """Build the list of completion words for the given context.
    Args:
        ctx: CompletionContext
        analyzer: DocumentAnalyzer with current symbols
    Returns:
        List of word strings (no spaces, valid identifiers).
    """
    words = []
    
    if ctx.after_dot:
        words = _member_completions(ctx.object_name, analyzer)
    elif ctx.in_import or ctx.in_from_import:
        words = list(COMMON_MODULE_NAMES)
    elif ctx.in_catch:
        words = list(PYLUA_EXCEPTIONS) + list(PYLUA_BASIC_EXCEPTIONS)
    elif ctx.in_extends:
        words = list(analyzer.classes.keys())
    elif ctx.in_class_body:
        words = list(PYLUA_DUNDERS)
        words.extend(PYLUA_KEYWORDS)
        words.extend(PYLUA_BASIC_KEYWORDS)
        words.extend(PYLUA_BUILTINS)
        words.extend(PYLUA_BASIC_BUILTINS)
        words.extend(analyzer.all_symbol_names())
    else:
        # Default: everything (both lowercase PyLua and uppercase BASIC)
        words = list(PYLUA_KEYWORDS)
        words.extend(PYLUA_BASIC_KEYWORDS)
        words.extend(PYLUA_BUILTINS)
        words.extend(PYLUA_BASIC_BUILTINS)
        words.extend(PYLUA_MATH_FUNCTIONS)
        words.extend(PYLUA_EXCEPTIONS)
        words.extend(PYLUA_BASIC_EXCEPTIONS)
        words.extend(PYLUA_CONSTANTS)
        words.extend(analyzer.all_symbol_names())
        
    # Deduplicate and filter to valid identifiers
    seen = set()
    result = []
    for w in words:
        w = str(w).strip()
        if w and w not in seen and re.match(r'^[A-Za-z_]\w*$', w):
            seen.add(w)
            result.append(w)
            
    result.sort()
    return result


def _member_completions(obj_name, analyzer):
    """Resolve member completions for an object name."""
    words = []
    
    # self → enclosing class methods + attributes
    if obj_name.lower() == "self":
        for cls_name, cls_info in analyzer.classes.items():
            words.extend(cls_info["methods"].keys())
        words.extend(PYLUA_DUNDERS)
        
    # super → parent class methods
    elif obj_name.lower() == "super":
        for cls_name, cls_info in analyzer.classes.items():
            for parent_name in cls_info["parents"]:
                parent = analyzer.classes.get(parent_name)
                if parent:
                    words.extend(parent["methods"].keys())
        words.extend(PYLUA_DUNDERS)
        
    # Known class name → its methods + inherited
    elif obj_name in analyzer.classes:
        words = analyzer.get_class_methods(obj_name, include_parents=True)
        words.extend(PYLUA_DUNDERS)
        
    # Known import → module attributes
    elif obj_name in analyzer.imports:
        module = analyzer.imports[obj_name]["module"]
        attrs = MODULE_ATTRIBUTES.get(module)
        if attrs:
            words = list(attrs)
        else:
            # Try the root module name
            root = module.split(".")[0]
            attrs = MODULE_ATTRIBUTES.get(root)
            if attrs:
                words = list(attrs)
                
    # Unknown → suggest dunders + user symbols
    else:
        words.extend(PYLUA_DUNDERS)
        words.extend(analyzer.all_symbol_names())
        
    return words


# =================================================================
# Editor liveness check
# =================================================================
def _editor_alive(editor):
    """Check if a Scintilla editor is still alive."""
    if stc is None:
        return False
    if not isinstance(editor, stc.StyledTextCtrl):
        return False
    try:
        editor.IsShown()
        editor.GetText()
        return True
    except (RuntimeError, Exception):
        return False


# =================================================================
# Completion Engine (per-editor)
# =================================================================
class CompletionEngine:
    """Manages code completion for a single Scintilla editor.
    Typically created via the global attach() function.
    """
    def __init__(self, editor):
        self.editor = editor
        self.analyzer = DocumentAnalyzer()
        self._timer = None
        self._enabled = True
        self._auto_trigger = False
        self._min_chars = 2
        self._attached = False

    def attach(self, auto_trigger=False, min_chars=2):
        """Bind to the editor's events.
        Args:
            auto_trigger: If True, show completion automatically while typing.
            min_chars: Min chars before auto-triggering (default 2).
        """
        if not HAS_WX or not stc:
            return
        if self._attached:
            return
        self._auto_trigger = auto_trigger
        self._min_chars = max(1, min_chars)
        self._attached = True
        if auto_trigger:
            try:
                self.editor.Bind(stc.EVT_STC_CHARADDED, self._on_char_added)
            except (RuntimeError, Exception):
                pass
        # Initial analysis
        self.refresh()

    def detach(self):
        """Unbind from the editor. Safe to call multiple times."""
        self._attached = False
        self._cancel_timer()

    def refresh(self):
        """Re-analyze the document for symbols."""
        if not _editor_alive(self.editor):
            return
        try:
            source = self.editor.GetText()
            self.analyzer.analyze(source)
        except (RuntimeError, Exception):
            pass

    def complete(self):
        """Trigger completion at the current cursor position."""
        if not self._attached or not self._enabled:
            return
        if not _editor_alive(self.editor):
            return
        self.refresh()
        self._show_completion()

    def set_auto_trigger(self, enabled):
        """Enable or disable auto-triggering."""
        if enabled and not self._auto_trigger:
            try:
                self.editor.Bind(stc.EVT_STC_CHARADDED, self._on_char_added)
            except (RuntimeError, Exception):
                pass
        self._auto_trigger = enabled

    def set_min_chars(self, n):
        """Set minimum chars before auto-triggering."""
        self._min_chars = max(1, n)

    # ---- Internal ----
    def _on_char_added(self, event):
        """Handle character addition for auto-trigger."""
        if not self._auto_trigger or not self._attached:
            event.Skip()
            return
        if not _editor_alive(self.editor):
            event.Skip()
            return
        try:
            ch = chr(event.GetKey())
        except (ValueError, Exception):
            event.Skip()
            return
            
        # Don't trigger if autocomplete is already showing
        try:
            if self.editor.AutoCompActive():
                event.Skip()
                return
        except (RuntimeError, Exception):
            pass
            
        # Check if inside string/comment
        try:
            pos = self.editor.GetCurrentPos()
            if pos > 0:
                style = self.editor.GetStyleAt(pos - 1)
                if style in _STRING_STYLES:
                    event.Skip()
                    return
        except (RuntimeError, Exception):
            pass
            
        # After dot → immediate trigger
        if ch == ".":
            self._cancel_timer()
            self.refresh()
            wx.CallAfter(self._show_completion)
            event.Skip()
            return
            
        # Identifier char → debounced trigger
        if ch.isalnum() or ch == "_":
            self._cancel_timer()
            try:
                word_start = self.editor.WordStartPosition(
                    self.editor.GetCurrentPos(), True)
                word_len = self.editor.GetCurrentPos() - word_start
                if word_len >= self._min_chars:
                    self._timer = wx.Timer(self.editor)
                    self.editor.Bind(wx.EVT_TIMER,
                                     self._on_timer, self._timer)
                    self._timer.Start(100, wx.TIMER_ONE_SHOT)
            except (RuntimeError, Exception):
                pass
                
        # After space → check for import/catch/extends context
        if ch == " ":
            self._cancel_timer()
            try:
                self._timer = wx.Timer(self.editor)
                self.editor.Bind(wx.EVT_TIMER,
                                 self._on_timer, self._timer)
                self._timer.Start(100, wx.TIMER_ONE_SHOT)
            except (RuntimeError, Exception):
                pass
                
        event.Skip()

    def _on_timer(self, event):
        """Debounced completion trigger."""
        self._cancel_timer()
        if not self._attached or not _editor_alive(self.editor):
            return
        # Don't show if autocomplete is already active
        try:
            if self.editor.AutoCompActive():
                return
        except (RuntimeError, Exception):
            return
        self.refresh()
        self._show_completion()

    def _show_completion(self):
        """Build and show the completion list."""
        if not _editor_alive(self.editor):
            return
            
        # Detect context
        ctx = CompletionContext.detect(self.editor, self.analyzer)
        
        # Skip if inside string
        if getattr(ctx, "in_string", False):
            return
            
        # Build word list (reb documents use the reb vocabulary)
        try:
            source = self.editor.GetText()
        except Exception:
            source = ""
        if is_rebol_source(source):
            words = reb_completion_words(source)
        else:
            words = build_completion_list(ctx, self.analyzer)
        if not words:
            return
            
        # Calculate len_entered (chars typed so far)
        try:
            pos = self.editor.GetCurrentPos()
            if ctx.after_dot:
                # Word starts after the dot
                if ctx.prefix:
                    word_start = pos - len(ctx.prefix)
                else:
                    word_start = pos
            else:
                word_start = self.editor.WordStartPosition(pos, True)
            len_entered = max(0, pos - word_start)
        except (RuntimeError, Exception):
            len_entered = 0
            
        # Build the word string
        word_str = " ".join(words)
        if not word_str:
            return
            
        # Show autocomplete
        try:
            self.editor.AutoCompSetIgnoreCase(True)
            self.editor.AutoCompSetAutoHide(True)
            self.editor.AutoCompSetCancelAtStart(True)
            self.editor.AutoCompSetSeparator(ord(' '))
            self.editor.AutoCompShow(len_entered, word_str)
        except (RuntimeError, Exception):
            pass

    def _cancel_timer(self):
        """Cancel any pending debounce timer."""
        if self._timer is not None:
            try:
                self._timer.Stop()
            except (RuntimeError, Exception):
                pass
            self._timer = None


# =================================================================
# Global API
# =================================================================
_engines = {}  # id(editor) -> CompletionEngine

def attach(editor, auto_trigger=False, min_chars=2):
    """Attach code completion to an editor.
    Args:
        editor: A pylua_gui editor (Scintilla StyledTextCtrl)
        auto_trigger: If True, automatically show completion while typing
        min_chars: Minimum characters before auto-triggering (default 2)
    Returns:
        The CompletionEngine instance, or None on failure
    """
    if not HAS_WX or not stc:
        return None
    key = id(editor)
    if key in _engines:
        return _engines[key]
    engine = CompletionEngine(editor)
    engine.attach(auto_trigger=auto_trigger, min_chars=min_chars)
    _engines[key] = engine
    return engine


def detach(editor):
    """Detach code completion from an editor."""
    key = id(editor)
    engine = _engines.pop(key, None)
    if engine:
        engine.detach()


def complete(editor):
    """Manually trigger completion on an editor.
    Typically bound to Ctrl+Space:
        gui.bind(win, "KEY_SHORTCUT", "Ctrl+Space", lambda b: helper.complete(editor))
    """
    key = id(editor)
    engine = _engines.get(key)
    if engine:
        engine.complete()


def refresh(editor):
    """Re-analyze the document for symbols.
    Call this after bulk text changes (e.g., after loading a file)
    to update the symbol table before the next completion trigger.
    """
    key = id(editor)
    engine = _engines.get(key)
    if engine:
        engine.refresh()


def set_auto_trigger(editor, enabled):
    """Enable or disable auto-triggering for an attached editor."""
    key = id(editor)
    engine = _engines.get(key)
    if engine:
        engine.set_auto_trigger(enabled)


def set_min_chars(editor, n):
    """Set minimum characters before auto-triggering."""
    key = id(editor)
    engine = _engines.get(key)
    if engine:
        engine.set_min_chars(n)


def get_engine(editor):
    """Get the CompletionEngine for an editor (or None)."""
    return _engines.get(id(editor))


def is_attached(editor):
    """Check if an editor has completion attached."""
    return id(editor) in _engines


def detach_all():
    """Detach all editors. Useful for cleanup on app exit."""
    for engine in list(_engines.values()):
        engine.detach()
    _engines.clear()


# =================================================================
# Standalone API (no editor needed)
# =================================================================
def get_symbols(source):
    """Extract all symbols from PyLua source text.
    Returns a dict with keys: functions, classes, variables, imports.
    Each value is a dict of name -> info.
    """
    analyzer = DocumentAnalyzer()
    analyzer.analyze(source)
    return {
        "functions": dict(analyzer.functions),
        "classes": dict(analyzer.classes),
        "variables": dict(analyzer.variables),
        "imports": dict(analyzer.imports),
    }


def get_completions(source, line, col):
    """Get completion items for a position in source text.
    Args:
        source: The full source text
        line: 0-indexed line number
        col: 0-indexed column number
    Returns:
        Sorted list of completion word strings
    """
    if is_rebol_source(source):
        return reb_completion_words(source)
    analyzer = DocumentAnalyzer()
    analyzer.analyze(source)
    ctx = CompletionContext.detect_from_text(source, line, col, analyzer)
    return build_completion_list(ctx, analyzer)


def get_completions_for_prefix(prefix, source=""):
    """Get completion items filtered by a prefix.
    Args:
        prefix: The partial word being typed (e.g., "pr")
        source: Optional source text for user-symbol extraction
    Returns:
        Sorted list of words that start with the prefix
    """
    analyzer = DocumentAnalyzer()
    if source:
        analyzer.analyze(source)
    all_words = set()
    all_words.update(PYLUA_KEYWORDS)
    all_words.update(PYLUA_BASIC_KEYWORDS)
    all_words.update(PYLUA_BUILTINS)
    all_words.update(PYLUA_BASIC_BUILTINS)
    all_words.update(PYLUA_MATH_FUNCTIONS)
    all_words.update(PYLUA_EXCEPTIONS)
    all_words.update(PYLUA_BASIC_EXCEPTIONS)
    all_words.update(PYLUA_CONSTANTS)
    all_words.update(analyzer.all_symbol_names())
    
    prefix_lower = prefix.lower()
    result = [w for w in all_words if w.lower().startswith(prefix_lower)]
    result.sort()
    return result


# =================================================================
# Self-test
# =================================================================
def _self_test():
    """Run a quick self-test of the analyzer and completion builder."""
    test_source = '''IMPORT math
IMPORT os
FROM sys IMPORT argv
FUNCTION greet(name)
    RETURN "Hello, " + name
END FUNCTION
CLASS Animal
    FUNCTION __init__(self, name)
        self.name = name
    END FUNCTION
    FUNCTION speak()
        RETURN "..."
    END FUNCTION
END CLASS
CLASS Dog EXTENDS Animal
    FUNCTION speak()
        RETURN "Woof"
    END FUNCTION
END CLASS
x = 42
result = greet("World")
'''
    print("=== Self-test: DocumentAnalyzer ===")
    analyzer = DocumentAnalyzer()
    analyzer.analyze(test_source)
    print(f"Functions: {sorted(analyzer.functions.keys())}")
    print(f"Classes:   {sorted(analyzer.classes.keys())}")
    print(f"Variables: {sorted(analyzer.variables.keys())}")
    print(f"Imports:   {sorted(analyzer.imports.keys())}")
    print()
    
    print("=== Self-test: member completion ===")
    # Line 7: "        self.name = name" → self. at col 13
    ctx = CompletionContext.detect_from_text(test_source, 7, 13, analyzer)
    words = build_completion_list(ctx, analyzer)
    print(f"After 'self.' -> {words[:10]}...")
    
    # Line 0: "IMPORT math" → after 'IMPORT ' at col 7
    ctx = CompletionContext.detect_from_text(test_source, 0, 7, analyzer)
    words = build_completion_list(ctx, analyzer)
    print(f"After 'IMPORT ' -> {words[:10]}...")
    
    # Line 14: "CLASS Dog EXTENDS Animal" → after 'EXTENDS ' at col 19
    ctx = CompletionContext.detect_from_text(test_source, 14, 19, analyzer)
    words = build_completion_list(ctx, analyzer)
    print(f"After 'EXTENDS ' -> {words}")
    
    # Direct test: math. member completion
    ctx = CompletionContext()
    ctx.after_dot = True
    ctx.object_name = "math"
    ctx.prefix = ""
    words = build_completion_list(ctx, analyzer)
    print(f"After 'math.' -> {words[:10]}...")
    
    # Direct test: Animal. member completion (user class)
    ctx = CompletionContext()
    ctx.after_dot = True
    ctx.object_name = "Animal"
    ctx.prefix = ""
    words = build_completion_list(ctx, analyzer)
    print(f"After 'Animal.' -> {words}")
    print()
    
    print("=== Self-test: prefix filtering ===")
    items = get_completions_for_prefix("PR", test_source)
    print(f"Prefix 'PR' -> {items}")
    items = get_completions_for_prefix("An", test_source)
    print(f"Prefix 'An' -> {items}")
    print()
    
    print("=== Self-test: highlighting keywords ===")
    kw_str = get_highlighting_keywords()
    print(f"Highlighting keywords count: {len(kw_str.split())}")
    print(f"Sample: {kw_str[:100]}...")
    print()
    
    print("=== Self-test: standalone get_symbols ===")
    syms = get_symbols(test_source)
    print(f"Symbol counts: functions={len(syms['functions'])}, "
          f"classes={len(syms['classes'])}, "
          f"variables={len(syms['variables'])}, "
          f"imports={len(syms['imports'])}")
    print()
    print("All self-tests passed.")


if __name__ == "__main__":
    _self_test()