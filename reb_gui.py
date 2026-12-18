"""
reb_gui.py - Standalone DPI-aware wxPython GUI module for reb
Import in reb: reb_gui is bound automatically (or: import reb_gui as gui)

Layout contract
---------------
  * layout_vertical(parent=None)    -> wx.BoxSizer(VERTICAL)
  * layout_horizontal(parent=None)  -> wx.BoxSizer(HORIZONTAL)
  * layout_grid(parent=None, r, c)  -> wx.GridSizer
  * layout_set_top(parent, sizer)   -> explicit top sizer installation.
  * layout_add(sizer, child, padding=5, expand=True, proportion=0)

Parent contract (Option A)
---------------------------
  * SIZER factories (layout_vertical, layout_horizontal, layout_grid,
    layout_row, layout_column) accept parent=None — they only need a
    real window when you want the sizer auto-installed as top sizer.
  * WIDGET constructors (label, button, entry, scrollpanel, …) require
    a real wx.Window parent. Passing None produces a wx assertion, which
    is the correct, diagnosable behaviour.
  * Use ui_row() / layout_labeled_row(parent=real_window, …) for
    convenience rows that build children with a real parent.

Enterprise additions (fully backwards compatible)
--------------------------------------------------
  * Logging + global exception hook
  * Thread-safe call_after() / call_later() for worker threads
  * Widget registry with weakrefs
  * Robust file_tree_populate (no C++ SetItemData crashes)
  * Menu/toolbar callbacks resolve owner frame at invoke time
  * Editor change callback filters out style events
  * Radio groups scoped per top-level window
  * Extended APIs across every widget family

Scroll additions (v38)
-----------------------
  * scrollpanel()          -> wx.lib.scrolledpanel.ScrolledPanel wrapper
                              (falls back to wx.ScrolledWindow if the
                              wx.lib.scrolledpanel module is unavailable)
  * scrollpanel_layout()   -> install a sizer + auto-fit virtual size
  * scrollpanel_fit()      -> recompute virtual size after bulk adds
  * scrollpanel_scroll_to / _to_widget / _top / _bottom
  * scroll_page(parent)    -> browser-like fixed-header + scroll body
  * ui_row(parent, …)      -> safe labeled row (real parent required)

Editor (v37 — diagnostics-driven fixes)
---------------------------------------
  * STC_LEX_PYTHON lexer (no custom CONTAINER callbacks → no reentrancy)
  * editor_set_fgcolor / editor_set_bgcolor run synchronously,
    liveness-guarded, and return True/False.
  * STRICT color parsing: invalid strings are rejected instead of
    being silently coerced to black by wx.Colour().
  * layout_add catches cross-parent sizer assertion and logs a
    warning instead of raising.
  * statusbar_get_widths uses GetStatusWidth(i) — the correct API.
  * editor_add_words / editor_set_keywords / editor_get_keywords
    track user words in e._sc_extra_words (Scintilla has no getter).
"""

import wx
import os
import sys
import re
import logging
import threading
import traceback
import weakref
from collections import defaultdict

try:
    import wx.stc as stc
except Exception:
    stc = None

try:
    import wx.html2 as _wx_html2
    _HAS_WEBVIEW = True
except Exception:
    _wx_html2 = None
    _HAS_WEBVIEW = False

try:
    import wx.lib.scrolledpanel as _scrolledpanel
    _HAS_SCROLLEDPANEL = True
except Exception:
    _scrolledpanel = None
    _HAS_SCROLLEDPANEL = False


# ===========================================================================
# ENTERPRISE: LOGGING
# ===========================================================================
_log = logging.getLogger("reb_gui")
if not _log.handlers:
    _h = logging.StreamHandler(sys.stderr)
    _h.setFormatter(logging.Formatter("[reb_gui %(levelname)s] %(message)s"))
    _log.addHandler(_h)
    _log.setLevel(logging.WARNING)


def set_log_level(level):
    """Set logging level. Accepts string names or int logging levels."""
    old = _log.level
    if isinstance(level, str):
        _log.setLevel(getattr(logging, level.upper(), logging.WARNING))
    else:
        _log.setLevel(int(level))
    return old


def log_debug(msg, *a): _log.debug(msg, *a)
def log_info(msg, *a): _log.info(msg, *a)
def log_warning(msg, *a): _log.warning(msg, *a)
def log_error(msg, *a): _log.error(msg, *a)


# ===========================================================================
# ENTERPRISE: GLOBAL EXCEPTION HOOK
# ===========================================================================
def _install_excepthook():
    prev = sys.excepthook

    def hook(exc_type, exc_val, exc_tb):
        _log.error("Uncaught exception:\n%s",
                   "".join(traceback.format_exception(exc_type, exc_val, exc_tb)))
        try:
            prev(exc_type, exc_val, exc_tb)
        except Exception:
            pass

    sys.excepthook = hook


_install_excepthook()


# ===========================================================================
# ENTERPRISE: THREAD-SAFE UI DISPATCH
# ===========================================================================
_ui_lock = threading.RLock()


def call_after(fn, *args, **kwargs):
    """Thread-safe: run fn(*args, **kwargs) on the GUI thread."""
    if not callable(fn):
        return

    def _invoke():
        try:
            fn(*args, **kwargs)
        except Exception:
            _log.exception("call_after callback raised")

    if _wx_app is None:
        _invoke()
        return
    try:
        wx.CallAfter(_invoke)
    except Exception:
        _invoke()


def call_later(delay_ms, fn):
    """Schedule fn() to run after delay_ms on the GUI thread."""
    if not callable(fn):
        return None
    try:
        return wx.CallLater(max(1, _safe_int(delay_ms, 100)), fn)
    except Exception:
        return None


def call_later_cancel(timer):
    try:
        if timer is not None:
            timer.Stop()
    except Exception:
        pass


def run_on_idle(fn):
    if callable(fn):
        try:
            wx.CallAfter(fn)
        except Exception:
            pass


def gui_yield():
    try:
        wx.Yield()
    except Exception:
        pass


# ===========================================================================
# DPI awareness
# ===========================================================================
def _enable_dpi_awareness():
    if sys.platform.startswith("win"):
        try:
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                try:
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass
        except Exception:
            pass


_enable_dpi_awareness()


# ===========================================================================
# Module state
# ===========================================================================
_wx_app = None
_main_window = None
_radio_groups = {}
_menu_radio_groups = {}
_dpi_scale = 1.0
_LAYOUT_TOP_SIZERS = {}
_app_state = {"name": "PyLua App", "version": "0.0.0", "dark": False}


# ===========================================================================
# ENTERPRISE: WIDGET REGISTRY
# ===========================================================================

# Widgets registered under these kinds are automatically placed into their
# parent's current sizer when created, so a widget that the script never
# passes to layout_add still appears in the layout instead of stacking at
# the default position on top of its siblings.
_AUTO_LAYOUT_KINDS = {
    "label", "button", "entry", "checkbox", "radio", "dropdown",
    "textarea", "spinbox", "slider", "progress", "image", "canvas",
    "panel", "groupbox", "tabs", "table", "tree", "scrollarea",
    "scrollpanel", "splitter", "webview", "editor", "file_tree",
}


def _auto_place(widget):
    try:
        if not (isinstance(widget, wx.Window) and _is_alive(widget)):
            return
        if widget.GetContainingSizer() is not None:
            return
        parent = widget.GetParent()
        if not (isinstance(parent, wx.Window) and _is_alive(parent)):
            return
        sizer = parent.GetSizer()
        if not (isinstance(sizer, wx.Sizer) and _is_alive(sizer)):
            return
        sizer.Add(widget, 0, wx.ALL | wx.EXPAND, _scale(5))
        parent.Layout()
    except Exception:
        pass


def _adopt_orphans(parent, sizer):
    try:
        for child in parent.GetChildren():
            if child is None or not _is_alive(child):
                continue
            if child.GetContainingSizer() is not None:
                continue
            if isinstance(child, (wx.MenuBar, wx.StatusBar, wx.ToolBar)):
                continue
            sizer.Add(child, 0, wx.ALL | wx.EXPAND, _scale(5))
        parent.Layout()
    except Exception:
        pass


class _WidgetRegistry:
    def __init__(self):
        self._by_kind = defaultdict(weakref.WeakSet)
        self._lock = threading.RLock()

    def register(self, kind, widget):
        try:
            with self._lock:
                self._by_kind[str(kind)].add(widget)
        except TypeError:
            pass
        if str(kind) in _AUTO_LAYOUT_KINDS:
            _auto_place(widget)

    def count(self, kind=None):
        with self._lock:
            if kind is None:
                return sum(len(s) for s in self._by_kind.values())
            return len(self._by_kind.get(str(kind), ()))

    def kinds(self):
        with self._lock:
            return sorted(self._by_kind.keys())

    def clear(self):
        with self._lock:
            self._by_kind.clear()


_registry = _WidgetRegistry()


def widget_count(kind=None):
    return _registry.count(kind)


def widget_kinds():
    return _registry.kinds()


# ===========================================================================
# DPI helpers
# ===========================================================================
def _get_dpi_scale():
    global _dpi_scale
    if _wx_app is not None:
        try:
            _dpi_scale = wx.GetDPIScaleFactor()
        except Exception:
            _dpi_scale = 1.0
    return _dpi_scale


def _scale(value):
    if value is None:
        return None
    try:
        return int(round(float(value) * _get_dpi_scale()))
    except (TypeError, ValueError):
        return value


# ===========================================================================
# Colour helper (STRICT parsing — invalid strings return None)
# ===========================================================================
_WX_NAMED_COLORS = {
    "black", "white", "red", "green", "blue", "yellow", "cyan",
    "magenta", "gray", "grey", "light gray", "light grey",
    "dark gray", "dark grey", "orange", "pink", "purple", "brown",
    "navy", "teal", "olive", "maroon", "silver", "lime", "aqua",
    "fuchsia", "transparent",
}


def _to_wx_color(color_str):
    """
    Strictly parse a color string. Returns wx.Colour or None.

    Accepted forms:
      * "#rrggbb" or "rrggbb"        (6 hex digits)
      * "#rgb"    or "rgb"           (3 hex digits, expanded)
      * named wx colors ("red", "blue", ...)

    Anything else returns None so callers can reject it cleanly.
    """
    if color_str is None:
        return None
    if isinstance(color_str, wx.Colour):
        return color_str
    if isinstance(color_str, int):
        # int is ambiguous; require explicit hex string
        return None

    s = str(color_str).strip()
    if not s:
        return None

    body = s[1:] if s.startswith("#") else s
    bl = body.lower()

    # Named color
    if bl in _WX_NAMED_COLORS:
        try:
            return wx.Colour(s)
        except Exception:
            return None

    # Hex form
    try:
        if len(body) == 6:
            if not all(c in "0123456789abcdefABCDEF" for c in body):
                return None
            return wx.Colour(int(body[0:2], 16),
                             int(body[2:4], 16),
                             int(body[4:6], 16))
        if len(body) == 3:
            if not all(c in "0123456789abcdefABCDEF" for c in body):
                return None
            r = int(body[0] * 2, 16)
            g = int(body[1] * 2, 16)
            b = int(body[2] * 2, 16)
            return wx.Colour(r, g, b)
    except (ValueError, TypeError):
        return None

    return None


def _safe_int(val, default=0):
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


# ===========================================================================
# Liveness
# ===========================================================================
def _is_alive(w):
    if w is None:
        return False
    try:
        if isinstance(w, wx.Window):
            w.IsShown()
            return True
        if isinstance(w, wx.Sizer):
            w.GetItemCount()
            return True
        if isinstance(w, wx.MenuBar):
            w.GetMenuCount()
            return True
        if isinstance(w, wx.Menu):
            w.GetMenuItemCount()
            return True
        if isinstance(w, wx.MenuItem):
            w.GetId()
            return True
        if isinstance(w, wx.ToolBar):
            w.GetToolsCount()
            return True
        if isinstance(w, wx.Notebook):
            w.GetPageCount()
            return True
        if isinstance(w, wx.StatusBar):
            w.GetFieldsCount()
            return True
        if isinstance(w, (wx.Bitmap, wx.Image)):
            w.IsOk()
            return True
        if hasattr(w, 'GetId'):
            w.GetId()
            return True
        return True
    except (RuntimeError, AttributeError, TypeError, ValueError):
        return False


def _safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (RuntimeError, AttributeError, TypeError, ValueError) as e:
        _log.debug("safe call failed: %s", e)
        return None


def _safe_parent():
    global _main_window
    if _main_window is None:
        return None
    if _is_alive(_main_window):
        return _main_window
    _main_window = None
    return None


def _ensure_app():
    global _wx_app, _dpi_scale
    if _wx_app is None:
        _wx_app = wx.App(False)
        try:
            _dpi_scale = wx.GetDPIScaleFactor()
        except Exception:
            _dpi_scale = 1.0
    return _wx_app


def _safe_callback(cb, *args):
    """Invoke cb(*args) with full exception isolation + logging."""
    if not callable(cb):
        return
    try:
        cb(*args)
    except Exception:
        _log.exception("callback raised")


# ===========================================================================
# Generic geometry setters
# ===========================================================================
def _set_position(w, x, y):
    if isinstance(w, wx.Window) and _is_alive(w):
        _safe(w.SetPosition, wx.Point(_scale(x), _scale(y)))


def _set_size(w, width, height):
    if not (isinstance(w, wx.Window) and _is_alive(w)):
        return
    ww, hh = _scale(width), _scale(height)
    _safe(w.SetSize, wx.Size(ww, hh))
    _safe(w.SetMinSize, wx.Size(ww, hh))


def _apply_system_background(w):
    """Use the classic Windows grey dialog background (SYS_COLOUR_BTNFACE)"""
    """so app surfaces match native form windows instead of plain white."""
    try:
        if isinstance(w, wx.Window) and _is_alive(w):
            _safe(w.SetBackgroundColour,
                  wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNFACE))
    except Exception:
        pass


def _set_bg(w, color_str):
    c = _to_wx_color(color_str)
    if isinstance(w, wx.Window) and c and _is_alive(w):
        _safe(w.SetBackgroundColour, c)
        _safe(w.Refresh)


def _set_fg(w, color_str):
    c = _to_wx_color(color_str)
    if isinstance(w, wx.Window) and c and _is_alive(w):
        _safe(w.SetForegroundColour, c)
        _safe(w.Refresh)


def _set_font(w, name, size, family=wx.FONTFAMILY_DEFAULT):
    if isinstance(w, wx.Window) and _is_alive(w):
        try:
            f = wx.Font(_scale(_safe_int(size, 10)), family,
                        wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL,
                        faceName=str(name))
            w.SetFont(f)
            w.Refresh()
        except RuntimeError:
            pass


def _set_tooltip(w, text):
    if isinstance(w, wx.Window) and _is_alive(w):
        _safe(w.SetToolTip, wx.ToolTip(str(text)))


def _show(w):
    if isinstance(w, wx.Window) and _is_alive(w):
        _safe(w.Show)


def _hide(w):
    if isinstance(w, wx.Window) and _is_alive(w):
        _safe(w.Hide)


def _enable(w, flag=True):
    if isinstance(w, wx.Window) and _is_alive(w):
        _safe(w.Enable, bool(flag))


def _destroy(w):
    if isinstance(w, wx.Window):
        try:
            w.Hide()
            w.Destroy()
        except RuntimeError:
            pass


def _is_visible(w):
    try:
        return isinstance(w, wx.Window) and _is_alive(w) and w.IsShown()
    except RuntimeError:
        return False


def _is_enabled(w):
    try:
        return isinstance(w, wx.Window) and _is_alive(w) and w.IsEnabled()
    except RuntimeError:
        return False


# ==================================================================
# 1. LAYOUT
# ==================================================================
def _parent_has_top_sizer(parent):
    if not (isinstance(parent, wx.Window) and _is_alive(parent)):
        return False
    try:
        existing = parent.GetSizer()
        return existing is not None and _is_alive(existing)
    except RuntimeError:
        return False


def dialog_fit(dlg, sizer, min_w=300, min_h=200, max_w=800, max_h=900):
    if not (_is_alive(dlg) and isinstance(dlg, wx.Window)):
        return
    if not (_is_alive(sizer) and isinstance(sizer, wx.Sizer)):
        return
    try:
        dlg.SetSizerAndFit(sizer)
        best = dlg.GetSize()
        if best.width <= 0 or best.height <= 0:
            best = sizer.GetMinSize()
            dlg.SetClientSize(best)
            best = dlg.GetSize()

        w = best.width
        h = best.height
        if w < _scale(min_w): w = _scale(min_w)
        if h < _scale(min_h): h = _scale(min_h)
        if w > _scale(max_w): w = _scale(max_w)
        if h > _scale(max_h): h = _scale(max_h)
        dlg.SetSize(wx.Size(w, h))
        dlg.SetMinSize(wx.Size(w, h))
    except RuntimeError:
        return


def layout_vertical(parent=None):
    s = wx.BoxSizer(wx.VERTICAL)
    if isinstance(parent, wx.Window) and _is_alive(parent):
        if not _parent_has_top_sizer(parent):
            try:
                parent.SetSizer(s)
                _LAYOUT_TOP_SIZERS[id(parent)] = s
                _adopt_orphans(parent, s)
                parent.Layout()
            except RuntimeError:
                pass
    return s


def layout_horizontal(parent=None):
    s = wx.BoxSizer(wx.HORIZONTAL)
    if isinstance(parent, wx.Window) and _is_alive(parent):
        if not _parent_has_top_sizer(parent):
            try:
                parent.SetSizer(s)
                _LAYOUT_TOP_SIZERS[id(parent)] = s
                _adopt_orphans(parent, s)
                parent.Layout()
            except RuntimeError:
                pass
    return s


def layout_grid(parent=None, rows=1, cols=1):
    s = wx.GridSizer(_safe_int(rows, 1), _safe_int(cols, 1),
                     _scale(5), _scale(5))
    if isinstance(parent, wx.Window) and _is_alive(parent):
        if not _parent_has_top_sizer(parent):
            try:
                parent.SetSizer(s)
                _LAYOUT_TOP_SIZERS[id(parent)] = s
                _adopt_orphans(parent, s)
                parent.Layout()
            except RuntimeError:
                pass
    return s


def layout_set_top(parent, sizer):
    if not (isinstance(parent, wx.Window) and _is_alive(parent)):
        return
    if not (isinstance(sizer, wx.Sizer) and _is_alive(sizer)):
        return
    try:
        parent.SetSizer(sizer)
        _LAYOUT_TOP_SIZERS[id(parent)] = sizer
        _adopt_orphans(parent, sizer)
        parent.Layout()
    except RuntimeError:
        pass


def layout_add(sizer, widget, padding=5, expand=True, proportion=0):
    """
    Add `widget` (Window or sub-Sizer) to `sizer`.

    Catches cross-parent sizer assertion (wxWidgets rejects adding a
    widget to a sizer whose containing window is not that widget's
    parent). Instead of raising, we log and skip — the module's
    defensive contract is to never crash the caller.
    """
    if not _is_alive(sizer) or not isinstance(sizer, wx.Sizer):
        return

    is_sub_sizer = isinstance(widget, wx.Sizer)
    if is_sub_sizer:
        if not _is_alive(widget):
            return
    else:
        if not (isinstance(widget, wx.Window) and _is_alive(widget)):
            return

    if not is_sub_sizer:
        try:
            old = widget.GetContainingSizer()
            if old is not None:
                old.Detach(widget)
        except RuntimeError:
            pass

    pad = _scale(_safe_int(padding, 5))
    flags = wx.ALL
    if expand:
        flags |= wx.EXPAND

    try:
        sizer.Add(widget, _safe_int(proportion, 0), flags, pad)
    except RuntimeError as e:
        # Typical cause: cross-parent add, or dead peer. Log & skip.
        _log.warning("layout_add: sizer.Add rejected: %s", e)
        return
    except Exception as e:
        _log.warning("layout_add: sizer.Add failed: %s", e)
        return

    try:
        if is_sub_sizer:
            win = sizer.GetContainingWindow()
        else:
            win = widget.GetParent()
        if win is not None and _is_alive(win):
            win.Layout()
    except RuntimeError:
        pass


def layout_remove(sizer, child):
    if not _is_alive(sizer) or not isinstance(sizer, wx.Sizer):
        return
    try:
        sizer.Detach(child)
    except (RuntimeError, TypeError):
        return
    try:
        win = sizer.GetContainingWindow()
        if win is not None and _is_alive(win):
            win.Layout()
    except RuntimeError:
        pass


def layout_clear(sizer):
    if not _is_alive(sizer) or not isinstance(sizer, wx.Sizer):
        return
    try:
        sizer.Clear(True)
    except RuntimeError:
        return
    try:
        win = sizer.GetContainingWindow()
        if win is not None and _is_alive(win):
            win.Layout()
    except RuntimeError:
        pass


# ==================================================================
# 1b. LAYOUT (extended)
# ==================================================================
def layout_count(sizer):
    try:
        return sizer.GetItemCount() if isinstance(sizer, wx.Sizer) and _is_alive(sizer) else 0
    except RuntimeError:
        return 0


def layout_insert(sizer, index, widget, padding=5, expand=True, proportion=0):
    if not (_is_alive(sizer) and isinstance(sizer, wx.Sizer)):
        return
    is_sub_sizer = isinstance(widget, wx.Sizer)
    if is_sub_sizer:
        if not _is_alive(widget):
            return
    else:
        if not (isinstance(widget, wx.Window) and _is_alive(widget)):
            return
    pad = _scale(_safe_int(padding, 5))
    flags = wx.ALL | (wx.EXPAND if expand else 0)
    try:
        sizer.Insert(_safe_int(index, 0), widget, _safe_int(proportion, 0), flags, pad)
        win = sizer.GetContainingWindow()
        if win is not None and _is_alive(win):
            win.Layout()
    except RuntimeError as e:
        _log.warning("layout_insert rejected: %s", e)


def layout_replace(sizer, index, widget, padding=5, expand=True, proportion=0):
    if not (_is_alive(sizer) and isinstance(sizer, wx.Sizer)):
        return
    i = _safe_int(index, -1)
    if i < 0 or i >= sizer.GetItemCount():
        return
    try:
        old = sizer.GetItem(i)
        if old is not None:
            sizer.Detach(i)
    except RuntimeError:
        pass
    layout_insert(sizer, i, widget, padding, expand, proportion)


def layout_swap(sizer, i, j):
    if not (_is_alive(sizer) and isinstance(sizer, wx.Sizer)):
        return
    i, j = _safe_int(i), _safe_int(j)
    n = sizer.GetItemCount()
    if not (0 <= i < n and 0 <= j < n and i != j):
        return
    try:
        a = sizer.GetItem(i)
        b = sizer.GetItem(j)
        a_w = a.GetWindow() or a.GetSizer()
        b_w = b.GetWindow() or b.GetSizer()
        a_p, a_f, a_b = a.GetProportion(), a.GetFlag(), a.GetBorder()
        b_p, b_f, b_b = b.GetProportion(), b.GetFlag(), b.GetBorder()
        sizer.Detach(i)
        sizer.Detach(j if j < i else j - 1)
        lo, hi = min(i, j), max(i, j)
        sizer.Insert(lo, b_w, b_p, b_f, b_b)
        sizer.Insert(hi, a_w, a_p, a_f, a_b)
        win = sizer.GetContainingWindow()
        if win is not None and _is_alive(win):
            win.Layout()
    except RuntimeError:
        pass


def layout_get(sizer, index):
    try:
        if isinstance(sizer, wx.Sizer) and _is_alive(sizer):
            i = _safe_int(index, -1)
            if 0 <= i < sizer.GetItemCount():
                item = sizer.GetItem(i)
                return item.GetWindow() or item.GetSizer()
    except RuntimeError:
        pass
    return None


def layout_index_of(sizer, child):
    try:
        if isinstance(sizer, wx.Sizer) and _is_alive(sizer):
            for i in range(sizer.GetItemCount()):
                it = sizer.GetItem(i)
                if it.GetWindow() is child or it.GetSizer() is child:
                    return i
    except RuntimeError:
        pass
    return -1


def layout_spacer(sizer, size, proportion=0):
    if _is_alive(sizer) and isinstance(sizer, wx.Sizer):
        _safe(sizer.AddSpacer, _scale(_safe_int(size, 0)))


def layout_stretch_spacer(sizer, proportion=1):
    if _is_alive(sizer) and isinstance(sizer, wx.Sizer):
        _safe(sizer.AddStretchSpacer, _safe_int(proportion, 1))


def layout_apply(parent):
    if _is_alive(parent) and isinstance(parent, wx.Window):
        _safe(parent.Layout)
        _safe(parent.Refresh)


# ==================================================================
# 1c. SIZER SHORTCUTS
# ==================================================================
def layout_row(parent=None, *widgets, padding=5, expand=False):
    s = layout_horizontal(parent)
    for w in widgets:
        layout_add(s, w, padding=padding, expand=expand)
    return s


def layout_column(parent=None, *widgets, padding=5, expand=True):
    s = layout_vertical(parent)
    for w in widgets:
        layout_add(s, w, padding=padding, expand=expand)
    return s


def layout_labeled_row(parent, label_text, widget, label_width=100, padding=5):
    """
    Labeled row convenience.

    `parent` MUST be a real wx.Window — the label is constructed with it
    and a None parent would produce a wx assertion. If you have only a
    sizer, use ui_row(parent_window, label_text, widget) instead.
    """
    if not (isinstance(parent, wx.Window) and _is_alive(parent)):
        _log.warning(
            "layout_labeled_row: parent is not a live wx.Window; "
            "use ui_row(real_parent, ...) instead"
        )
        # Still build the row, but without a real label widget.
        row = layout_horizontal()
        layout_add(row, widget, padding=padding, expand=True, proportion=1)
        return row

    row = layout_horizontal()
    lbl = label(parent, label_text)
    try:
        lbl.SetMinSize(wx.Size(_scale(label_width), -1))
    except RuntimeError:
        pass
    layout_add(row, lbl, padding=padding, expand=False, proportion=0)
    layout_add(row, widget, padding=padding, expand=True, proportion=1)
    return row


def ui_row(parent, label_text, widget, label_width=100, padding=5):
    """
    Safe labeled row builder (Option A).

    `parent` MUST be a real wx.Window. `widget` must also have been
    constructed with a real parent (usually the same `parent`).

    Returns a horizontal sizer ready for layout_add().
    """
    if not (isinstance(parent, wx.Window) and _is_alive(parent)):
        _log.warning("ui_row: parent must be a live wx.Window")
        row = layout_horizontal()
        layout_add(row, widget, padding=padding, expand=True, proportion=1)
        return row

    row = layout_horizontal()
    lbl = label(parent, label_text)
    try:
        lbl.SetMinSize(wx.Size(_scale(label_width), -1))
    except RuntimeError:
        pass
    layout_add(row, lbl, padding=padding, expand=False, proportion=0)
    layout_add(row, widget, padding=padding, expand=True, proportion=1)
    return row


# ==================================================================
# 2. WINDOW
# ==================================================================
def window(title="PyLua GUI", width=800, height=600):
    _ensure_app()
    global _main_window
    frame = wx.Frame(None, title=str(title),
                     size=(_scale(width), _scale(height)),
                     style=wx.DEFAULT_FRAME_STYLE)
    _main_window = frame
    _registry.register("window", frame)
    _apply_system_background(frame)
    frame.Show()
    return frame


def window_title(win, title):
    if _is_alive(win) and isinstance(win, wx.Frame):
        _safe(win.SetTitle, str(title))


def window_size(win, width, height):
    _set_size(win, width, height)


def window_min_size(win, width, height):
    if _is_alive(win) and isinstance(win, wx.Frame):
        _safe(win.SetMinSize, wx.Size(_scale(width), _scale(height)))


def window_position(win, x, y):
    _set_position(win, x, y)


def window_bgcolor(win, color):
    _set_bg(win, color)


def window_resizable(win, flag):
    if not _is_alive(win) or not isinstance(win, wx.Frame):
        return
    flag = bool(flag)
    try:
        style = win.GetWindowStyleFlag()
        if flag:
            style |= (wx.RESIZE_BORDER | wx.MAXIMIZE_BOX)
        else:
            style &= ~(wx.RESIZE_BORDER | wx.MAXIMIZE_BOX)
        win.SetWindowStyleFlag(style)
    except RuntimeError:
        pass


def window_show(win):
    _show(win)


def window_hide(win):
    _hide(win)


def window_minimize(win):
    if _is_alive(win) and isinstance(win, wx.Frame):
        _safe(win.Iconize)


def window_maximize(win):
    if _is_alive(win) and isinstance(win, wx.Frame):
        _safe(win.Maximize)


def window_restore(win):
    if _is_alive(win) and isinstance(win, wx.Frame):
        _safe(win.Restore)


def window_close(win):
    if _is_alive(win) and isinstance(win, wx.Window):
        try:
            top = win.GetTopLevelParent()
            if top:
                top.Close()
        except RuntimeError:
            pass


def window_is_open(win):
    try:
        return _is_alive(win) and isinstance(win, wx.Window) and not win.IsBeingDeleted()
    except RuntimeError:
        return False


def window_is_visible(win):
    return _is_visible(win)


def window_center(win):
    if _is_alive(win) and isinstance(win, wx.Window):
        _safe(win.Center)


def window_fullscreen(win, flag):
    if _is_alive(win) and isinstance(win, wx.Frame):
        _safe(win.ShowFullScreen, bool(flag))


def window_always_on_top(win, flag):
    if not _is_alive(win) or not isinstance(win, wx.Frame):
        return
    flag = bool(flag)
    try:
        style = win.GetWindowStyleFlag()
        if flag:
            style |= wx.STAY_ON_TOP
        else:
            style &= ~wx.STAY_ON_TOP
        win.SetWindowStyleFlag(style)
    except RuntimeError:
        pass


def window_on_close(win, callback):
    if not _is_alive(win) or not isinstance(win, wx.Frame) or not callable(callback):
        return

    def handler(evt, _w=win, _cb=callback):
        _safe_callback(_cb, _w)
        evt.Skip()

    _safe(win.Bind, wx.EVT_CLOSE, handler)


# ==================================================================
# 2b. WINDOW (extended)
# ==================================================================
def window_icon(win, filepath):
    if not (_is_alive(win) and isinstance(win, wx.Frame)):
        return
    fp = str(filepath)
    if not os.path.exists(fp):
        return
    try:
        bmp = wx.Bitmap(fp, wx.BITMAP_TYPE_ANY)
        if bmp.IsOk():
            icon = wx.Icon()
            icon.CopyFromBitmap(bmp)
            win.SetIcon(icon)
    except Exception:
        pass


def window_set_icon(win, icon):
    if _is_alive(win) and isinstance(win, wx.Frame) and isinstance(icon, wx.Icon):
        _safe(win.SetIcon, icon)


def window_client_size(win, width, height):
    if _is_alive(win) and isinstance(win, wx.Window):
        _safe(win.SetClientSize, wx.Size(_scale(width), _scale(height)))


def window_get_size(win):
    try:
        if _is_alive(win) and isinstance(win, wx.Window):
            s = win.GetSize()
            return (s.width, s.height)
    except RuntimeError:
        pass
    return (-1, -1)


def window_get_position(win):
    try:
        if _is_alive(win) and isinstance(win, wx.Window):
            p = win.GetPosition()
            return (p.x, p.y)
    except RuntimeError:
        pass
    return (-1, -1)


def window_is_maximized(win):
    try:
        return bool(win.IsMaximized()) if _is_alive(win) and isinstance(win, wx.Frame) else False
    except RuntimeError:
        return False


def window_is_minimized(win):
    try:
        return bool(win.IsIconized()) if _is_alive(win) and isinstance(win, wx.Frame) else False
    except RuntimeError:
        return False


def window_is_fullscreen(win):
    try:
        return bool(win.IsFullScreen()) if _is_alive(win) and isinstance(win, wx.Frame) else False
    except RuntimeError:
        return False


def window_is_always_on_top(win):
    try:
        return bool(win.GetWindowStyleFlag() & wx.STAY_ON_TOP) if _is_alive(win) and isinstance(win, wx.Frame) else False
    except RuntimeError:
        return False


def window_is_resizable(win):
    try:
        return bool(win.GetWindowStyleFlag() & wx.RESIZE_BORDER) if _is_alive(win) and isinstance(win, wx.Frame) else False
    except RuntimeError:
        return False


def window_fit(win):
    if _is_alive(win) and isinstance(win, wx.Frame):
        _safe(win.Fit)


def window_raise(win):
    if _is_alive(win) and isinstance(win, wx.Window):
        _safe(win.Raise)


def window_lower(win):
    if _is_alive(win) and isinstance(win, wx.Window):
        _safe(win.Lower)


def window_focus(win):
    if _is_alive(win) and isinstance(win, wx.Window):
        _safe(win.SetFocus)
        _safe(win.Raise)


def window_request_user_attention(win):
    if _is_alive(win) and isinstance(win, wx.Window):
        _safe(win.RequestUserAttention)


def window_on_activate(win, callback):
    if _is_alive(win) and callable(callback):
        def h(evt, _w=win, _cb=callback):
            if _is_alive(_w):
                _safe_callback(_cb, _w, evt.GetActive())
            # without Skip() the default handler never runs and
            # normal activation processing breaks
            evt.Skip()
        _safe(win.Bind, wx.EVT_ACTIVATE, h)


def window_on_resize(win, callback):
    if _is_alive(win) and callable(callback):
        def h(evt, _w=win, _cb=callback):
            if _is_alive(_w):
                _safe_callback(_cb, _w, evt.GetSize().width, evt.GetSize().height)
            # Skip() lets the default EVT_SIZE handler run, which is
            # what re-layouts the sizers/splitters on resize; without
            # it a bound on-resize callback freezes the whole layout
            evt.Skip()
        _safe(win.Bind, wx.EVT_SIZE, h)


def window_on_move(win, callback):
    if _is_alive(win) and callable(callback):
        def h(evt, _w=win, _cb=callback):
            if _is_alive(_w):
                _safe_callback(_cb, _w, evt.GetPosition().x, evt.GetPosition().y)
            evt.Skip()
        _safe(win.Bind, wx.EVT_MOVE, h)


def window_on_key(win, callback):
    if _is_alive(win) and callable(callback):
        def h(evt, _w=win, _cb=callback):
            if _is_alive(_w):
                _safe_callback(_cb, _w, evt.GetKeyCode(),
                               evt.ControlDown(), evt.ShiftDown(), evt.AltDown())
            evt.Skip()
        _safe(win.Bind, wx.EVT_KEY_DOWN, h)


def window_on_close_veto(win, callback):
    if not (_is_alive(win) and isinstance(win, wx.Frame) and callable(callback)):
        return

    def handler(evt, _w=win, _cb=callback):
        try:
            allow = _cb(_w)
        except Exception:
            allow = True
        if allow is False:
            evt.Veto()
        else:
            evt.Skip()

    _safe(win.Bind, wx.EVT_CLOSE, handler)


def mainloop():
    app = _ensure_app()
    app.SetExitOnFrameDelete(True)
    app.MainLoop()


def quit():
    global _wx_app
    if _wx_app:
        try:
            _wx_app.ExitMainLoop()
        except Exception:
            pass


# ==================================================================
# 3. LABEL
# ==================================================================
def label(parent, text):
    w = wx.StaticText(parent, label=str(text))
    _registry.register("label", w)
    return w


def label_text(lbl, text):
    if _is_alive(lbl) and isinstance(lbl, wx.StaticText):
        _safe(lbl.SetLabel, str(text))


def label_position(lbl, x, y):
    _set_position(lbl, x, y)


def label_size(lbl, w, h):
    _set_size(lbl, w, h)


def label_bgcolor(lbl, color):
    _set_bg(lbl, color)


def label_fgcolor(lbl, color):
    _set_fg(lbl, color)


def label_font(lbl, name, size):
    _set_font(lbl, name, size)


def label_bold(lbl, flag):
    if not _is_alive(lbl) or not isinstance(lbl, wx.Window):
        return
    flag = bool(flag)
    try:
        f = lbl.GetFont()
        f.SetWeight(wx.FONTWEIGHT_BOLD if flag else wx.FONTWEIGHT_NORMAL)
        lbl.SetFont(f)
        lbl.Refresh()
    except RuntimeError:
        pass


def label_italic(lbl, flag):
    if not _is_alive(lbl) or not isinstance(lbl, wx.Window):
        return
    flag = bool(flag)
    try:
        f = lbl.GetFont()
        f.SetStyle(wx.FONTSTYLE_ITALIC if flag else wx.FONTSTYLE_NORMAL)
        lbl.SetFont(f)
        lbl.Refresh()
    except RuntimeError:
        pass


def label_align(lbl, align):
    if not _is_alive(lbl) or not isinstance(lbl, wx.StaticText):
        return
    align = str(align).lower()
    try:
        style = lbl.GetWindowStyleFlag() & ~(
            wx.ALIGN_LEFT | wx.ALIGN_CENTRE_HORIZONTAL | wx.ALIGN_RIGHT)
        if align == "center":
            style |= wx.ALIGN_CENTRE_HORIZONTAL
        elif align == "right":
            style |= wx.ALIGN_RIGHT
        else:
            style |= wx.ALIGN_LEFT
        lbl.SetWindowStyleFlag(style)
        lbl.Refresh()
    except RuntimeError:
        pass


def label_wrap(lbl, flag):
    if not _is_alive(lbl) or not isinstance(lbl, wx.StaticText):
        return
    try:
        lbl.Wrap(lbl.GetSize().width if bool(flag) else -1)
    except RuntimeError:
        pass


def label_tooltip(lbl, text):
    _set_tooltip(lbl, text)


def label_show(lbl):
    _show(lbl)


def label_hide(lbl):
    _hide(lbl)


def label_enable(lbl):
    _enable(lbl, True)


def label_disable(lbl):
    _enable(lbl, False)


def label_destroy(lbl):
    _destroy(lbl)


def label_is_visible(lbl):
    return _is_visible(lbl)


def label_is_enabled(lbl):
    return _is_enabled(lbl)


def label_on_click(lbl, callback):
    if _is_alive(lbl) and callable(callback):
        _safe(lbl.Bind, wx.EVT_LEFT_UP,
              lambda evt, _w=lbl, _cb=callback: _safe_callback(_cb, _w) if _is_alive(_w) else None)


def label_on_double_click(lbl, callback):
    if _is_alive(lbl) and callable(callback):
        _safe(lbl.Bind, wx.EVT_LEFT_DCLICK,
              lambda evt, _w=lbl, _cb=callback: _safe_callback(_cb, _w) if _is_alive(_w) else None)


def label_on_focus(lbl, callback):
    if _is_alive(lbl) and callable(callback):
        _safe(lbl.Bind, wx.EVT_SET_FOCUS,
              lambda evt, _w=lbl, _cb=callback: _safe_callback(_cb, _w) if _is_alive(_w) else None)


# ==================================================================
# 4. BUTTON
# ==================================================================
def button(parent, text, callback=None):
    btn = wx.Button(parent, label=str(text))
    _registry.register("button", btn)
    if callback and callable(callback):
        _safe(btn.Bind, wx.EVT_BUTTON,
              lambda evt, _b=btn, _cb=callback: _safe_callback(_cb, _b) if _is_alive(_b) else None)
    return btn


def button_text(btn, text):
    if _is_alive(btn) and isinstance(btn, wx.Button):
        _safe(btn.SetLabel, str(text))


def button_callback(btn, callback):
    if _is_alive(btn) and isinstance(btn, wx.Button) and callable(callback):
        _safe(btn.Bind, wx.EVT_BUTTON,
              lambda evt, _w=btn, _cb=callback: _safe_callback(_cb, _w) if _is_alive(_w) else None)


def button_position(btn, x, y):
    _set_position(btn, x, y)


def button_size(btn, w, h):
    _set_size(btn, w, h)


def button_bgcolor(btn, color):
    _set_bg(btn, color)


def button_fgcolor(btn, color):
    _set_fg(btn, color)


def button_font(btn, name, size):
    _set_font(btn, name, size)


def button_align(btn, align):
    if not _is_alive(btn) or not isinstance(btn, wx.Button):
        return
    align = str(align).lower()
    try:
        style = btn.GetWindowStyleFlag() & ~(
            wx.ALIGN_LEFT | wx.ALIGN_CENTRE_HORIZONTAL | wx.ALIGN_RIGHT)
        if align == "center":
            style |= wx.ALIGN_CENTRE_HORIZONTAL
        elif align == "right":
            style |= wx.ALIGN_RIGHT
        else:
            style |= wx.ALIGN_LEFT
        btn.SetWindowStyleFlag(style)
        btn.Refresh()
    except RuntimeError:
        pass


def button_tooltip(btn, text):
    _set_tooltip(btn, text)


def button_show(btn):
    _show(btn)


def button_hide(btn):
    _hide(btn)


def button_enable(btn):
    _enable(btn, True)


def button_disable(btn):
    _enable(btn, False)


def button_click(btn):
    if _is_alive(btn) and isinstance(btn, wx.Button):
        try:
            evt = wx.CommandEvent(wx.wxEVT_BUTTON, btn.GetId())
            evt.SetEventObject(btn)
            wx.PostEvent(btn, evt)
        except RuntimeError:
            pass


def button_destroy(btn):
    _destroy(btn)


def button_is_visible(btn):
    return _is_visible(btn)


def button_is_enabled(btn):
    return _is_enabled(btn)


def button_on_click(btn, callback):
    if _is_alive(btn) and isinstance(btn, wx.Button) and callable(callback):
        _safe(btn.Bind, wx.EVT_BUTTON,
              lambda evt, _w=btn, _cb=callback: _safe_callback(_cb, _w) if _is_alive(_w) else None)


# ==================================================================
# 5. ENTRY
# ==================================================================
def entry(parent, name="", default_val=""):
    w = wx.TextCtrl(parent, value=str(default_val), name=str(name),
                    style=wx.TE_PROCESS_ENTER)
    _registry.register("entry", w)
    return w


def entry_get(ent):
    try:
        return ent.GetValue() if isinstance(ent, wx.TextCtrl) and _is_alive(ent) else ""
    except RuntimeError:
        return ""


def entry_set(ent, val):
    if _is_alive(ent) and isinstance(ent, wx.TextCtrl):
        _safe(ent.SetValue, str(val))


def entry_clear(ent):
    if _is_alive(ent) and isinstance(ent, wx.TextCtrl):
        _safe(ent.Clear)


def entry_position(ent, x, y):
    _set_position(ent, x, y)


def entry_size(ent, w, h):
    _set_size(ent, w, h)


def entry_bgcolor(ent, color):
    _set_bg(ent, color)


def entry_fgcolor(ent, color):
    _set_fg(ent, color)


def entry_font(ent, name, size):
    _set_font(ent, name, size)


def entry_align(ent, align):
    if not _is_alive(ent) or not isinstance(ent, wx.TextCtrl):
        return
    align = str(align).lower()
    try:
        style = ent.GetWindowStyleFlag() & ~(wx.TE_LEFT | wx.TE_CENTRE | wx.TE_RIGHT)
        if align == "center":
            style |= wx.TE_CENTRE
        elif align == "right":
            style |= wx.TE_RIGHT
        else:
            style |= wx.TE_LEFT
        ent.SetWindowStyleFlag(style)
    except RuntimeError:
        pass


def entry_placeholder(ent, hint):
    if _is_alive(ent) and isinstance(ent, wx.TextCtrl):
        _safe(ent.SetHint, str(hint))


def entry_maxlength(ent, length):
    if _is_alive(ent) and isinstance(ent, wx.TextCtrl):
        _safe(ent.SetMaxLength, _safe_int(length))


def entry_readonly(ent, flag):
    if _is_alive(ent) and isinstance(ent, wx.TextCtrl):
        _safe(ent.SetEditable, not bool(flag))


def entry_password(ent, flag):
    if not _is_alive(ent) or not isinstance(ent, wx.TextCtrl):
        return
    flag = bool(flag)
    try:
        style = ent.GetWindowStyleFlag()
        style = (style | wx.TE_PASSWORD) if flag else (style & ~wx.TE_PASSWORD)
        ent.SetWindowStyleFlag(style)
        ent.Refresh()
    except RuntimeError:
        pass


def entry_select_all(ent):
    if _is_alive(ent) and isinstance(ent, wx.TextCtrl):
        _safe(ent.SetSelection, -1, -1)


def entry_focus(ent):
    if _is_alive(ent) and isinstance(ent, wx.Window):
        _safe(ent.SetFocus)


def entry_show(ent):
    _show(ent)


def entry_hide(ent):
    _hide(ent)


def entry_enable(ent):
    _enable(ent, True)


def entry_disable(ent):
    _enable(ent, False)


def entry_destroy(ent):
    _destroy(ent)


def entry_is_visible(ent):
    return _is_visible(ent)


def entry_is_enabled(ent):
    return _is_enabled(ent)


def entry_on_change(ent, callback):
    if _is_alive(ent) and isinstance(ent, wx.TextCtrl) and callable(callback):
        _safe(ent.Bind, wx.EVT_TEXT,
              lambda evt, _w=ent, _cb=callback: _safe_callback(_cb, _w, _w.GetValue())
              if _is_alive(_w) else None)


def entry_on_enter(ent, callback):
    if _is_alive(ent) and isinstance(ent, wx.TextCtrl) and callable(callback):
        _safe(ent.Bind, wx.EVT_TEXT_ENTER,
              lambda evt, _w=ent, _cb=callback: _safe_callback(_cb, _w, _w.GetValue())
              if _is_alive(_w) else None)


def entry_on_focus(ent, callback):
    if _is_alive(ent) and isinstance(ent, wx.Window) and callable(callback):
        _safe(ent.Bind, wx.EVT_SET_FOCUS,
              lambda evt, _w=ent, _cb=callback: _safe_callback(_cb, _w)
              if _is_alive(_w) else None)


# ==================================================================
# 6. CHECKBOX
# ==================================================================
def checkbox(parent, text, default_val=False):
    cb = wx.CheckBox(parent, label=str(text))
    cb.SetValue(bool(default_val))
    _registry.register("checkbox", cb)
    return cb


def checkbox_get(cb):
    try:
        return cb.GetValue() if isinstance(cb, wx.CheckBox) and _is_alive(cb) else False
    except RuntimeError:
        return False


def checkbox_set(cb, val):
    if _is_alive(cb) and isinstance(cb, wx.CheckBox):
        if isinstance(val, str):
            cb.SetValue(val.upper() in ("TRUE", "1", "YES", "ON"))
        else:
            cb.SetValue(bool(val))


def checkbox_toggle(cb):
    if _is_alive(cb) and isinstance(cb, wx.CheckBox):
        cb.SetValue(not cb.GetValue())


def checkbox_text(cb, text):
    if _is_alive(cb) and isinstance(cb, wx.CheckBox):
        _safe(cb.SetLabel, str(text))


def checkbox_position(cb, x, y):
    _set_position(cb, x, y)


def checkbox_size(cb, w, h):
    _set_size(cb, w, h)


def checkbox_bgcolor(cb, color):
    _set_bg(cb, color)


def checkbox_fgcolor(cb, color):
    _set_fg(cb, color)


def checkbox_font(cb, name, size):
    _set_font(cb, name, size)


def checkbox_tooltip(cb, text):
    _set_tooltip(cb, text)


def checkbox_show(cb):
    _show(cb)


def checkbox_hide(cb):
    _hide(cb)


def checkbox_enable(cb):
    _enable(cb, True)


def checkbox_disable(cb):
    _enable(cb, False)


def checkbox_destroy(cb):
    _destroy(cb)


def checkbox_is_visible(cb):
    return _is_visible(cb)


def checkbox_is_enabled(cb):
    return _is_enabled(cb)


def checkbox_on_click(cb, callback):
    if _is_alive(cb) and isinstance(cb, wx.CheckBox) and callable(callback):
        _safe(cb.Bind, wx.EVT_CHECKBOX,
              lambda evt, _c=cb, _cb=callback: _safe_callback(_cb, _c, _c.GetValue())
              if _is_alive(_c) else None)


# ==================================================================
# 7. RADIO BUTTON
# ==================================================================
def _radio_group_key(group, widget):
    try:
        top = widget.GetTopLevelParent()
        top_id = id(top) if top else 0
    except Exception:
        top_id = 0
    return "%s::%s" % (top_id, str(group))


def radio(parent, group, text, value):
    global _radio_groups
    rb = wx.RadioButton(parent, label=str(text))
    key = _radio_group_key(group, rb)
    grp = _radio_groups.setdefault(key, {"buttons": [], "value": None})
    if not grp["buttons"]:
        try:
            rb.SetWindowStyleFlag(rb.GetWindowStyleFlag() | wx.RB_GROUP)
        except RuntimeError:
            pass

    rb._reb_group = str(group)
    rb._reb_group_key = key
    rb._reb_value = str(value)
    _v = str(value)
    _k = key

    def on_rb(evt, _k=_k, _v=_v):
        if _k in _radio_groups:
            _radio_groups[_k]["value"] = _v

    _safe(rb.Bind, wx.EVT_RADIOBUTTON, on_rb)
    grp["buttons"].append(rb)
    if len(grp["buttons"]) == 1:
        grp["value"] = str(value)
        rb.SetValue(True)
    _registry.register("radio", rb)
    return rb


def radio_get(group):
    g = str(group)
    suffix = "::" + g
    for key, grp in _radio_groups.items():
        if key == g or key.endswith(suffix):
            return grp["value"]
    return None


def radio_set(rb, val):
    if _is_alive(rb) and isinstance(rb, wx.RadioButton):
        key = getattr(rb, '_reb_group_key', None)
        if key and key in _radio_groups:
            target = str(val)
            for btn in _radio_groups[key]["buttons"]:
                if getattr(btn, '_reb_value', None) == target and _is_alive(btn):
                    btn.SetValue(True)
                    _radio_groups[key]["value"] = target
                    break


def radio_select(rb):
    if _is_alive(rb) and isinstance(rb, wx.RadioButton):
        rb.SetValue(True)
        key = getattr(rb, '_reb_group_key', None)
        value = getattr(rb, '_reb_value', None)
        if key and value and key in _radio_groups:
            _radio_groups[key]["value"] = value


def radio_text(rb, text):
    if _is_alive(rb) and isinstance(rb, wx.RadioButton):
        _safe(rb.SetLabel, str(text))


def radio_position(rb, x, y):
    _set_position(rb, x, y)


def radio_size(rb, w, h):
    _set_size(rb, w, h)


def radio_bgcolor(rb, color):
    _set_bg(rb, color)


def radio_fgcolor(rb, color):
    _set_fg(rb, color)


def radio_font(rb, name, size):
    _set_font(rb, name, size)


def radio_tooltip(rb, text):
    _set_tooltip(rb, text)


def radio_show(rb):
    _show(rb)


def radio_hide(rb):
    _hide(rb)


def radio_enable(rb):
    _enable(rb, True)


def radio_disable(rb):
    _enable(rb, False)


def radio_destroy(rb):
    _destroy(rb)


def radio_is_visible(rb):
    return _is_visible(rb)


def radio_is_enabled(rb):
    return _is_enabled(rb)


def radio_on_click(rb, callback):
    if not (_is_alive(rb) and isinstance(rb, wx.RadioButton) and callable(callback)):
        return
    key = getattr(rb, '_reb_group_key', None)
    value = getattr(rb, '_reb_value', None)

    def handler(evt, _r=rb, _k=key, _v=value, _cb=callback):
        if _k and _v and _k in _radio_groups:
            _radio_groups[_k]["value"] = _v
        if _is_alive(_r):
            _safe_callback(_cb, _r)

    _safe(rb.Bind, wx.EVT_RADIOBUTTON, handler)


# ==================================================================
# 8. DROPDOWN
# ==================================================================
def dropdown(parent, name="", items=None):
    choices = [str(x) for x in items] if isinstance(items, list) else []
    cb = wx.ComboBox(parent, choices=choices, style=wx.CB_READONLY, name=str(name))
    if choices:
        cb.SetSelection(0)
    _registry.register("dropdown", cb)
    return cb


def dropdown_get(dd):
    try:
        return dd.GetValue() if isinstance(dd, wx.ComboBox) and _is_alive(dd) else ""
    except RuntimeError:
        return ""


def dropdown_set(dd, val):
    if _is_alive(dd) and isinstance(dd, wx.ComboBox):
        _safe(dd.SetValue, str(val))


def dropdown_items(dd, items):
    if _is_alive(dd) and isinstance(dd, wx.ComboBox) and isinstance(items, list):
        dd.Clear()
        for item in items:
            dd.Append(str(item))
        if dd.GetCount() > 0:
            dd.SetSelection(0)


def dropdown_add(dd, item):
    if _is_alive(dd) and isinstance(dd, wx.ComboBox):
        _safe(dd.Append, str(item))


def dropdown_remove(dd, item):
    if _is_alive(dd) and isinstance(dd, wx.ComboBox):
        try:
            idx = dd.FindString(str(item))
            if idx != wx.NOT_FOUND:
                dd.Delete(idx)
        except RuntimeError:
            pass


def dropdown_clear(dd):
    if _is_alive(dd) and isinstance(dd, wx.ComboBox):
        _safe(dd.Clear)


def dropdown_selected_index(dd):
    try:
        return dd.GetSelection() if isinstance(dd, wx.ComboBox) and _is_alive(dd) else -1
    except RuntimeError:
        return -1


def dropdown_select_index(dd, idx):
    i = _safe_int(idx, -1)
    if _is_alive(dd) and isinstance(dd, wx.ComboBox) and 0 <= i < dd.GetCount():
        dd.SetSelection(i)


def dropdown_position(dd, x, y):
    _set_position(dd, x, y)


def dropdown_size(dd, w, h):
    _set_size(dd, w, h)


def dropdown_bgcolor(dd, color):
    _set_bg(dd, color)


def dropdown_fgcolor(dd, color):
    _set_fg(dd, color)


def dropdown_font(dd, name, size):
    _set_font(dd, name, size)


def dropdown_tooltip(dd, text):
    _set_tooltip(dd, text)


def dropdown_show(dd):
    _show(dd)


def dropdown_hide(dd):
    _hide(dd)


def dropdown_enable(dd):
    _enable(dd, True)


def dropdown_disable(dd):
    _enable(dd, False)


def dropdown_destroy(dd):
    _destroy(dd)


def dropdown_is_visible(dd):
    return _is_visible(dd)


def dropdown_is_enabled(dd):
    return _is_enabled(dd)


def dropdown_on_select(dd, callback):
    if _is_alive(dd) and isinstance(dd, wx.ComboBox) and callable(callback):
        def handler(evt, _c=dd, _cb=callback):
            if _is_alive(_c):
                _safe_callback(_cb, _c, _c.GetSelection(), _c.GetValue())
        _safe(dd.Bind, wx.EVT_COMBOBOX, handler)


# ==================================================================
# 9. TEXTAREA
# ==================================================================
def textarea(parent, name="", default_val=""):
    w = wx.TextCtrl(parent, value=str(default_val), name=str(name),
                    style=wx.TE_MULTILINE | wx.TE_NOHIDESEL | wx.HSCROLL)
    _registry.register("textarea", w)
    return w


def textarea_get(ta):
    try:
        return ta.GetValue() if isinstance(ta, wx.TextCtrl) and _is_alive(ta) else ""
    except RuntimeError:
        return ""


def textarea_set(ta, val):
    if _is_alive(ta) and isinstance(ta, wx.TextCtrl):
        _safe(ta.SetValue, str(val))


def textarea_append(ta, val):
    if _is_alive(ta) and isinstance(ta, wx.TextCtrl):
        _safe(ta.AppendText, str(val))


def textarea_clear(ta):
    if _is_alive(ta) and isinstance(ta, wx.TextCtrl):
        _safe(ta.Clear)


def textarea_select_all(ta):
    if _is_alive(ta) and isinstance(ta, wx.TextCtrl):
        _safe(ta.SetSelection, -1, -1)


def textarea_position(ta, x, y):
    _set_position(ta, x, y)


def textarea_size(ta, w, h):
    _set_size(ta, w, h)


def textarea_bgcolor(ta, color):
    _set_bg(ta, color)


def textarea_fgcolor(ta, color):
    _set_fg(ta, color)


def textarea_font(ta, name, size):
    _set_font(ta, name, size, family=wx.FONTFAMILY_MODERN)


def textarea_readonly(ta, flag):
    if _is_alive(ta) and isinstance(ta, wx.TextCtrl):
        _safe(ta.SetEditable, not bool(flag))


def textarea_wrap(ta, flag):
    if not _is_alive(ta) or not isinstance(ta, wx.TextCtrl):
        return
    flag = bool(flag)
    try:
        style = ta.GetWindowStyleFlag()
        style = (style | wx.TE_WORDWRAP) if flag else (style & ~wx.TE_WORDWRAP)
        ta.SetWindowStyleFlag(style)
    except RuntimeError:
        pass


def textarea_focus(ta):
    if _is_alive(ta) and isinstance(ta, wx.Window):
        _safe(ta.SetFocus)


def textarea_show(ta):
    _show(ta)


def textarea_hide(ta):
    _hide(ta)


def textarea_enable(ta):
    _enable(ta, True)


def textarea_disable(ta):
    _enable(ta, False)


def textarea_destroy(ta):
    _destroy(ta)


def textarea_is_visible(ta):
    return _is_visible(ta)


def textarea_is_enabled(ta):
    return _is_enabled(ta)


def textarea_on_change(ta, callback):
    if _is_alive(ta) and isinstance(ta, wx.TextCtrl) and callable(callback):
        _safe(ta.Bind, wx.EVT_TEXT,
              lambda evt, _w=ta, _cb=callback: _safe_callback(_cb, _w, _w.GetValue())
              if _is_alive(_w) else None)


def textarea_on_focus(ta, callback):
    if _is_alive(ta) and isinstance(ta, wx.Window) and callable(callback):
        _safe(ta.Bind, wx.EVT_SET_FOCUS,
              lambda evt, _w=ta, _cb=callback: _safe_callback(_cb, _w)
              if _is_alive(_w) else None)


# ==================================================================
# 10. SPINBOX
# ==================================================================
def spinbox(parent, name="", min_val=0, max_val=100, step=1, default_val=None):
    mn = _safe_int(min_val, 0)
    mx = _safe_int(max_val, 100)
    st = _safe_int(step, 1)
    dv = _safe_int(default_val, mn) if default_val is not None else mn
    spin = wx.SpinCtrl(parent, min=mn, max=mx, initial=dv, name=str(name))
    _safe(spin.SetIncrement, st)
    _registry.register("spinbox", spin)
    return spin


def spinbox_get(sp):
    try:
        return sp.GetValue() if isinstance(sp, wx.SpinCtrl) and _is_alive(sp) else 0
    except RuntimeError:
        return 0


def spinbox_set(sp, val):
    if _is_alive(sp) and isinstance(sp, wx.SpinCtrl):
        _safe(sp.SetValue, _safe_int(val))


def spinbox_min(sp, val):
    if _is_alive(sp) and isinstance(sp, wx.SpinCtrl):
        _safe(sp.SetRange, _safe_int(val), sp.GetMax())


def spinbox_max(sp, val):
    if _is_alive(sp) and isinstance(sp, wx.SpinCtrl):
        _safe(sp.SetRange, sp.GetMin(), _safe_int(val))


def spinbox_step(sp, val):
    if _is_alive(sp) and isinstance(sp, wx.SpinCtrl):
        _safe(sp.SetIncrement, _safe_int(val, 1))


def spinbox_position(sp, x, y):
    _set_position(sp, x, y)


def spinbox_size(sp, w, h):
    _set_size(sp, w, h)


def spinbox_bgcolor(sp, color):
    _set_bg(sp, color)


def spinbox_fgcolor(sp, color):
    _set_fg(sp, color)


def spinbox_font(sp, name, size):
    _set_font(sp, name, size)


def spinbox_tooltip(sp, text):
    _set_tooltip(sp, text)


def spinbox_show(sp):
    _show(sp)


def spinbox_hide(sp):
    _hide(sp)


def spinbox_enable(sp):
    _enable(sp, True)


def spinbox_disable(sp):
    _enable(sp, False)


def spinbox_destroy(sp):
    _destroy(sp)


def spinbox_is_visible(sp):
    return _is_visible(sp)


def spinbox_is_enabled(sp):
    return _is_enabled(sp)


def spinbox_on_change(sp, callback):
    if _is_alive(sp) and isinstance(sp, wx.SpinCtrl) and callable(callback):
        _safe(sp.Bind, wx.EVT_SPINCTRL,
              lambda evt, _s=sp, _cb=callback: _safe_callback(_cb, _s, _s.GetValue())
              if _is_alive(_s) else None)


# ==================================================================
# 11. SLIDER
# ==================================================================
def slider(parent, name="", min_val=0, max_val=100, default_val=None):
    mn = _safe_int(min_val, 0)
    mx = _safe_int(max_val, 100)
    dv = _safe_int(default_val, mn) if default_val is not None else mn
    w = wx.Slider(parent, value=dv, minValue=mn, maxValue=mx, name=str(name))
    _registry.register("slider", w)
    return w


def slider_get(sl):
    try:
        return sl.GetValue() if isinstance(sl, wx.Slider) and _is_alive(sl) else 0
    except RuntimeError:
        return 0


def slider_set(sl, val):
    if _is_alive(sl) and isinstance(sl, wx.Slider):
        _safe(sl.SetValue, _safe_int(val))


def slider_min(sl, val):
    if _is_alive(sl) and isinstance(sl, wx.Slider):
        _safe(sl.SetRange, _safe_int(val), sl.GetMax())


def slider_max(sl, val):
    if _is_alive(sl) and isinstance(sl, wx.Slider):
        _safe(sl.SetRange, sl.GetMin(), _safe_int(val))


def slider_step(sl, val):
    if _is_alive(sl) and isinstance(sl, wx.Slider):
        _safe(sl.SetTickFreq, _safe_int(val, 1))


def slider_orientation(sl, direction):
    if not _is_alive(sl) or not isinstance(sl, wx.Slider):
        return
    direction = str(direction).lower()
    try:
        style = sl.GetWindowStyleFlag() & ~(wx.SL_HORIZONTAL | wx.SL_VERTICAL)
        style |= wx.SL_VERTICAL if direction == "vertical" else wx.SL_HORIZONTAL
        sl.SetWindowStyleFlag(style)
    except RuntimeError:
        pass


def slider_position(sl, x, y):
    _set_position(sl, x, y)


def slider_size(sl, w, h):
    _set_size(sl, w, h)


def slider_bgcolor(sl, color):
    _set_bg(sl, color)


def slider_fgcolor(sl, color):
    _set_fg(sl, color)


def slider_tooltip(sl, text):
    _set_tooltip(sl, text)


def slider_show(sl):
    _show(sl)


def slider_hide(sl):
    _hide(sl)


def slider_enable(sl):
    _enable(sl, True)


def slider_disable(sl):
    _enable(sl, False)


def slider_destroy(sl):
    _destroy(sl)


def slider_is_visible(sl):
    return _is_visible(sl)


def slider_is_enabled(sl):
    return _is_enabled(sl)


def slider_on_change(sl, callback):
    if _is_alive(sl) and isinstance(sl, wx.Slider) and callable(callback):
        _safe(sl.Bind, wx.EVT_SLIDER,
              lambda evt, _s=sl, _cb=callback: _safe_callback(_cb, _s, _s.GetValue())
              if _is_alive(_s) else None)


# ==================================================================
# 12. PROGRESS BAR
# ==================================================================
def progress(parent, value=0, max_val=100):
    gauge = wx.Gauge(parent, range=_safe_int(max_val, 100), style=wx.GA_HORIZONTAL)
    gauge.SetValue(_safe_int(value, 0))
    _registry.register("progress", gauge)
    return gauge


def progress_get(pg):
    try:
        return pg.GetValue() if isinstance(pg, wx.Gauge) and _is_alive(pg) else 0
    except RuntimeError:
        return 0


def progress_set(pg, val):
    if _is_alive(pg) and isinstance(pg, wx.Gauge):
        _safe(pg.SetValue, _safe_int(val))


def progress_max(pg, val):
    if _is_alive(pg) and isinstance(pg, wx.Gauge):
        _safe(pg.SetRange, _safe_int(val, 100))


def progress_indeterminate(pg, flag):
    if not _is_alive(pg) or not isinstance(pg, wx.Gauge):
        return
    if bool(flag):
        _safe(pg.Pulse)
    else:
        _safe(pg.SetValue, 0)


def progress_orientation(pg, direction):
    if not _is_alive(pg) or not isinstance(pg, wx.Gauge):
        return
    direction = str(direction).lower()
    try:
        style = pg.GetWindowStyleFlag() & ~(wx.GA_HORIZONTAL | wx.GA_VERTICAL)
        style |= wx.GA_VERTICAL if direction == "vertical" else wx.GA_HORIZONTAL
        pg.SetWindowStyleFlag(style)
    except RuntimeError:
        pass


def progress_position(pg, x, y):
    _set_position(pg, x, y)


def progress_size(pg, w, h):
    _set_size(pg, w, h)


def progress_bgcolor(pg, color):
    _set_bg(pg, color)


def progress_fgcolor(pg, color):
    _set_fg(pg, color)


def progress_show(pg):
    _show(pg)


def progress_hide(pg):
    _hide(pg)


def progress_destroy(pg):
    _destroy(pg)


def progress_is_visible(pg):
    return _is_visible(pg)


# ==================================================================
# 12b. PROGRESS BAR (extended)
# ==================================================================
def progress_pulse(pg):
    if _is_alive(pg) and isinstance(pg, wx.Gauge):
        _safe(pg.Pulse)


def progress_start_pulse(pg, interval_ms=100):
    if not (_is_alive(pg) and isinstance(pg, wx.Gauge)):
        return None
    timer = wx.Timer(pg)

    def on_tick(evt, _g=pg):
        if _is_alive(_g):
            try:
                _g.Pulse()
            except RuntimeError:
                pass

    pg.Bind(wx.EVT_TIMER, on_tick, timer)
    timer.Start(max(50, _safe_int(interval_ms, 100)))
    pg._reb_pulse_timer = timer
    return timer


def progress_stop_pulse(pg):
    t = getattr(pg, '_reb_pulse_timer', None) if _is_alive(pg) else None
    if t is not None:
        try:
            t.Stop()
        except RuntimeError:
            pass


def progress_range(pg):
    try:
        return (0, pg.GetRange()) if _is_alive(pg) and isinstance(pg, wx.Gauge) else (0, 0)
    except RuntimeError:
        return (0, 0)


def progress_is_indeterminate(pg):
    return bool(getattr(pg, '_reb_pulse_timer', None)) if _is_alive(pg) else False


def progress_enable(pg):
    _enable(pg, True)


def progress_disable(pg):
    _enable(pg, False)


def progress_is_enabled(pg):
    return _is_enabled(pg)


# ==================================================================
# 13. IMAGE
# ==================================================================
def _load_bitmap_into(bmp, filepath):
    if not filepath or not os.path.exists(filepath):
        return False
    try:
        img = wx.Image(filepath, wx.BITMAP_TYPE_ANY)
        if img.IsOk():
            bmp.SetBitmap(wx.Bitmap(img))
            return True
    except Exception:
        pass
    return False


def image(parent, filepath=""):
    bmp = wx.StaticBitmap(parent)
    _load_bitmap_into(bmp, str(filepath))
    _registry.register("image", bmp)
    return bmp


def image_load(img, filepath):
    if _is_alive(img) and isinstance(img, wx.StaticBitmap):
        _load_bitmap_into(img, str(filepath))


def image_clear(img):
    if _is_alive(img) and isinstance(img, wx.StaticBitmap):
        _safe(img.SetBitmap, wx.NullBitmap)


def image_position(img, x, y):
    _set_position(img, x, y)


def image_size(img, width, height):
    if not (_is_alive(img) and isinstance(img, wx.StaticBitmap)):
        return
    wi, he = _scale(width), _scale(height)
    try:
        bmp = img.GetBitmap()
        if bmp.IsOk():
            im = bmp.ConvertToImage().Scale(wi, he, wx.IMAGE_QUALITY_HIGH)
            img.SetBitmap(wx.Bitmap(im))
            img.SetMinSize(wx.Size(wi, he))
            return
    except RuntimeError:
        pass
    _set_size(img, wi, he)


def image_width(img, width):
    if not (_is_alive(img) and isinstance(img, wx.StaticBitmap)):
        return
    wi = _scale(width)
    try:
        bmp = img.GetBitmap()
        if bmp.IsOk():
            im = bmp.ConvertToImage().Scale(wi, bmp.GetHeight(), wx.IMAGE_QUALITY_HIGH)
            img.SetBitmap(wx.Bitmap(im))
    except RuntimeError:
        pass


def image_height(img, height):
    if not (_is_alive(img) and isinstance(img, wx.StaticBitmap)):
        return
    he = _scale(height)
    try:
        bmp = img.GetBitmap()
        if bmp.IsOk():
            im = bmp.ConvertToImage().Scale(bmp.GetWidth(), he, wx.IMAGE_QUALITY_HIGH)
            img.SetBitmap(wx.Bitmap(im))
    except RuntimeError:
        pass


def image_fit(img, mode):
    if not (_is_alive(img) and isinstance(img, wx.StaticBitmap)):
        return
    mode = str(mode).lower()
    try:
        bmp = img.GetBitmap()
        if bmp.IsOk() and img.GetParent() and _is_alive(img.GetParent()):
            pw, ph = img.GetParent().GetSize()
            if bmp.GetWidth() == 0 or bmp.GetHeight() == 0:
                return
            if mode == "contain":
                ratio = min(pw / bmp.GetWidth(), ph / bmp.GetHeight())
            else:
                ratio = max(pw / bmp.GetWidth(), ph / bmp.GetHeight())
            nw = max(1, int(bmp.GetWidth() * ratio))
            nh = max(1, int(bmp.GetHeight() * ratio))
            im = bmp.ConvertToImage().Scale(nw, nh, wx.IMAGE_QUALITY_HIGH)
            img.SetBitmap(wx.Bitmap(im))
    except RuntimeError:
        pass


def image_tooltip(img, text):
    _set_tooltip(img, text)


def image_show(img):
    _show(img)


def image_hide(img):
    _hide(img)


def image_destroy(img):
    _destroy(img)


def image_is_visible(img):
    return _is_visible(img)


def image_on_click(img, callback):
    if _is_alive(img) and callable(callback):
        _safe(img.Bind, wx.EVT_LEFT_UP,
              lambda evt, _w=img, _cb=callback: _safe_callback(_cb, _w)
              if _is_alive(_w) else None)


# ==================================================================
# 13b. IMAGE (extended)
# ==================================================================
def image_rotate(img, degrees):
    if not (_is_alive(img) and isinstance(img, wx.StaticBitmap)):
        return
    try:
        bmp = img.GetBitmap()
        if bmp.IsOk():
            im = bmp.ConvertToImage()
            im = im.Rotate(float(degrees), wx.Point(0, 0), True)
            img.SetBitmap(wx.Bitmap(im))
    except Exception:
        pass


def image_flip_horizontal(img):
    if not (_is_alive(img) and isinstance(img, wx.StaticBitmap)):
        return
    try:
        bmp = img.GetBitmap()
        if bmp.IsOk():
            im = bmp.ConvertToImage().Mirror(True)
            img.SetBitmap(wx.Bitmap(im))
    except Exception:
        pass


def image_flip_vertical(img):
    if not (_is_alive(img) and isinstance(img, wx.StaticBitmap)):
        return
    try:
        bmp = img.GetBitmap()
        if bmp.IsOk():
            im = bmp.ConvertToImage().Mirror(False)
            img.SetBitmap(wx.Bitmap(im))
    except Exception:
        pass


def image_save(img, filepath, image_type=wx.BITMAP_TYPE_PNG):
    if not (_is_alive(img) and isinstance(img, wx.StaticBitmap)):
        return False
    try:
        bmp = img.GetBitmap()
        if bmp.IsOk():
            im = bmp.ConvertToImage()
            return bool(im.SaveFile(str(filepath), image_type))
    except Exception:
        pass
    return False


def image_set_opacity(img, alpha):
    if _is_alive(img) and isinstance(img, wx.Window):
        try:
            img.SetTransparent(_safe_int(alpha, 255))
        except (RuntimeError, AttributeError):
            pass


def image_scale_to_width(img, width):
    image_width(img, width)


def image_scale_to_height(img, height):
    image_height(img, height)


# ==================================================================
# 14. CANVAS
# ==================================================================
class _PyLuaCanvas(wx.Panel):
    def __init__(self, parent, w, h):
        super().__init__(parent, size=(w, h))
        self._reb_commands = []
        self._reb_bg = wx.Colour(255, 255, 255)
        self._reb_font = None
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.Bind(wx.EVT_PAINT, self._on_paint)

    def _on_paint(self, evt):
        try:
            dc = wx.AutoBufferedPaintDC(self)
            dc.SetBackground(wx.Brush(self._reb_bg))
            dc.Clear()
            for cmd in self._reb_commands:
                try:
                    cmd(dc)
                except Exception:
                    _log.exception("canvas draw command failed")
        except RuntimeError:
            pass


def canvas(parent, width=200, height=200):
    w = _PyLuaCanvas(parent, _scale(width), _scale(height))
    _registry.register("canvas", w)
    return w


def canvas_clear(cv):
    if hasattr(cv, '_reb_commands') and _is_alive(cv):
        cv._reb_commands = []
        cv.Refresh()


def canvas_line(cv, x1, y1, x2, y2, color="#000000"):
    if not (hasattr(cv, '_reb_commands') and _is_alive(cv)):
        return
    _x1, _y1 = _scale(x1), _scale(y1)
    _x2, _y2 = _scale(x2), _scale(y2)
    _c = _to_wx_color(color) or wx.Colour(0, 0, 0)

    def draw(dc, x1=_x1, y1=_y1, x2=_x2, y2=_y2, c=_c):
        dc.SetPen(wx.Pen(c, 1))
        dc.DrawLine(x1, y1, x2, y2)

    cv._reb_commands.append(draw)
    cv.Refresh()


def canvas_rect(cv, x, y, w, h, color="#000000"):
    if not (hasattr(cv, '_reb_commands') and _is_alive(cv)):
        return
    _x, _y = _scale(x), _scale(y)
    _w, _h = _scale(w), _scale(h)
    _c = _to_wx_color(color) or wx.Colour(0, 0, 0)

    def draw(dc, x=_x, y=_y, w=_w, h=_h, c=_c):
        dc.SetPen(wx.Pen(c, 1))
        dc.SetBrush(wx.Brush(c))
        dc.DrawRectangle(x, y, w, h)

    cv._reb_commands.append(draw)
    cv.Refresh()


def canvas_circle(cv, x, y, r, color="#000000"):
    if not (hasattr(cv, '_reb_commands') and _is_alive(cv)):
        return
    _x, _y, _r = _scale(x), _scale(y), _scale(r)
    _c = _to_wx_color(color) or wx.Colour(0, 0, 0)

    def draw(dc, x=_x, y=_y, r=_r, c=_c):
        dc.SetPen(wx.Pen(c, 1))
        dc.SetBrush(wx.Brush(c))
        dc.DrawCircle(x, y, r)

    cv._reb_commands.append(draw)
    cv.Refresh()


def canvas_text(cv, x, y, text, color="#000000"):
    if not (hasattr(cv, '_reb_commands') and _is_alive(cv)):
        return
    _x, _y = _scale(x), _scale(y)
    _t = str(text)
    _c = _to_wx_color(color) or wx.Colour(0, 0, 0)

    def draw(dc, x=_x, y=_y, t=_t, c=_c):
        if getattr(dc, 'SetFont', None) and getattr(cv, '_reb_font', None):
            try:
                dc.SetFont(cv._reb_font)
            except Exception:
                pass
        dc.SetTextForeground(c)
        dc.DrawText(t, x, y)

    cv._reb_commands.append(draw)
    cv.Refresh()


def canvas_image(cv, x, y, filepath):
    if hasattr(cv, '_reb_commands') and _is_alive(cv) and filepath and os.path.exists(str(filepath)):
        try:
            bmp = wx.Bitmap(str(filepath), wx.BITMAP_TYPE_ANY)
            if bmp.IsOk():
                _x, _y = _scale(x), _scale(y)

                def draw(dc, x=_x, y=_y, b=bmp):
                    dc.DrawBitmap(b, x, y, True)

                cv._reb_commands.append(draw)
                cv.Refresh()
        except Exception:
            pass


def canvas_position(cv, x, y):
    _set_position(cv, x, y)


def canvas_size(cv, w, h):
    _set_size(cv, w, h)


def canvas_bgcolor(cv, color):
    c = _to_wx_color(color)
    if hasattr(cv, '_reb_bg') and c and _is_alive(cv):
        cv._reb_bg = c
        cv.Refresh()


def canvas_show(cv):
    _show(cv)


def canvas_hide(cv):
    _hide(cv)


def canvas_destroy(cv):
    _destroy(cv)


def canvas_is_visible(cv):
    return _is_visible(cv)


def canvas_on_click(cv, callback):
    if _is_alive(cv) and callable(callback):
        def handler(evt, _w=cv, _cb=callback):
            if _is_alive(_w):
                pos = evt.GetPosition()
                _safe_callback(_cb, _w, pos.x, pos.y)
        _safe(cv.Bind, wx.EVT_LEFT_UP, handler)


def canvas_on_move(cv, callback):
    if _is_alive(cv) and callable(callback):
        def handler(evt, _w=cv, _cb=callback):
            if _is_alive(_w):
                pos = evt.GetPosition()
                _safe_callback(_cb, _w, pos.x, pos.y)
        _safe(cv.Bind, wx.EVT_MOTION, handler)


# ==================================================================
# 14b. CANVAS (extended)
# ==================================================================
def canvas_line_width(cv, x1, y1, x2, y2, color="#000000", width=1):
    if not (hasattr(cv, '_reb_commands') and _is_alive(cv)):
        return
    _x1, _y1 = _scale(x1), _scale(y1)
    _x2, _y2 = _scale(x2), _scale(y2)
    _c = _to_wx_color(color) or wx.Colour(0, 0, 0)
    _w = max(1, _scale(width))

    def draw(dc, x1=_x1, y1=_y1, x2=_x2, y2=_y2, c=_c, w=_w):
        dc.SetPen(wx.Pen(c, w))
        dc.DrawLine(x1, y1, x2, y2)

    cv._reb_commands.append(draw)
    cv.Refresh()


def canvas_rect_outline(cv, x, y, w, h, color="#000000", line_width=1):
    if not (hasattr(cv, '_reb_commands') and _is_alive(cv)):
        return
    _x, _y = _scale(x), _scale(y)
    _w, _h = _scale(w), _scale(h)
    _c = _to_wx_color(color) or wx.Colour(0, 0, 0)
    _lw = max(1, _scale(line_width))

    def draw(dc, x=_x, y=_y, w=_w, h=_h, c=_c, lw=_lw):
        dc.SetPen(wx.Pen(c, lw))
        dc.SetBrush(wx.TRANSPARENT_BRUSH)
        dc.DrawRectangle(x, y, w, h)

    cv._reb_commands.append(draw)
    cv.Refresh()


def canvas_circle_outline(cv, x, y, r, color="#000000", line_width=1):
    if not (hasattr(cv, '_reb_commands') and _is_alive(cv)):
        return
    _x, _y, _r = _scale(x), _scale(y), _scale(r)
    _c = _to_wx_color(color) or wx.Colour(0, 0, 0)
    _lw = max(1, _scale(line_width))

    def draw(dc, x=_x, y=_y, r=_r, c=_c, lw=_lw):
        dc.SetPen(wx.Pen(c, lw))
        dc.SetBrush(wx.TRANSPARENT_BRUSH)
        dc.DrawCircle(x, y, r)

    cv._reb_commands.append(draw)
    cv.Refresh()


def canvas_polygon(cv, points, color="#000000", fill=True):
    if not (hasattr(cv, '_reb_commands') and _is_alive(cv)):
        return
    pts = [(int(_scale(x)), int(_scale(y))) for (x, y) in points]
    _c = _to_wx_color(color) or wx.Colour(0, 0, 0)

    def draw(dc, pts=pts, c=_c, fill=fill):
        dc.SetPen(wx.Pen(c, 1))
        dc.SetBrush(wx.Brush(c) if fill else wx.TRANSPARENT_BRUSH)
        dc.DrawPolygon(pts)

    cv._reb_commands.append(draw)
    cv.Refresh()


def canvas_font(cv, name, size):
    if hasattr(cv, '_reb_commands') and _is_alive(cv):
        try:
            font = wx.Font(_scale(size), wx.FONTFAMILY_DEFAULT,
                           wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL,
                           faceName=str(name))
            cv._reb_font = font
        except Exception:
            pass


def canvas_clear_rect(cv, x, y, w, h, color="#ffffff"):
    canvas_rect(cv, x, y, w, h, color)


def canvas_on_right_click(cv, callback):
    if _is_alive(cv) and callable(callback):
        def h(evt, _w=cv, _cb=callback):
            if _is_alive(_w):
                pos = evt.GetPosition()
                _safe_callback(_cb, _w, pos.x, pos.y)
        _safe(cv.Bind, wx.EVT_RIGHT_UP, h)


def canvas_on_double_click(cv, callback):
    if _is_alive(cv) and callable(callback):
        def h(evt, _w=cv, _cb=callback):
            if _is_alive(_w):
                pos = evt.GetPosition()
                _safe_callback(_cb, _w, pos.x, pos.y)
        _safe(cv.Bind, wx.EVT_LEFT_DCLICK, h)


# ==================================================================
# 15. PANEL
# ==================================================================
def panel(parent):
    w = wx.Panel(parent)
    _registry.register("panel", w)
    _apply_system_background(w)
    return w


def panel_position(pnl, x, y):
    _set_position(pnl, x, y)


def panel_size(pnl, w, h):
    _set_size(pnl, w, h)


def panel_bgcolor(pnl, color):
    _set_bg(pnl, color)


def panel_show(pnl):
    _show(pnl)


def panel_hide(pnl):
    _hide(pnl)


def panel_enable(pnl):
    _enable(pnl, True)


def panel_disable(pnl):
    _enable(pnl, False)


def panel_destroy(pnl):
    _destroy(pnl)


def panel_is_visible(pnl):
    return _is_visible(pnl)


def panel_is_enabled(pnl):
    return _is_enabled(pnl)


def panel_clear(pnl):
    if _is_alive(pnl) and isinstance(pnl, wx.Panel):
        for child in list(pnl.GetChildren()):
            try:
                child.Destroy()
            except RuntimeError:
                pass
        pnl.Layout()


# ==================================================================
# 16. FRAME (child) & GROUPBOX
# ==================================================================
def frame(parent, title=""):
    f = wx.Frame(parent, title=str(title), size=(_scale(400), _scale(300)))
    f._reb_panel = wx.Panel(f)
    f.Show()
    return f


def frame_title(fr, title):
    if _is_alive(fr) and isinstance(fr, wx.Frame):
        _safe(fr.SetTitle, str(title))


def frame_position(fr, x, y):
    _set_position(fr, x, y)


def frame_size(fr, w, h):
    _set_size(fr, w, h)


def frame_bgcolor(fr, color):
    _set_bg(fr, color)


def frame_show(fr):
    _show(fr)


def frame_hide(fr):
    _hide(fr)


def frame_destroy(fr):
    _destroy(fr)


def frame_is_visible(fr):
    return _is_visible(fr)


def groupbox(parent, title=""):
    w = wx.StaticBox(parent, label=str(title))
    _registry.register("groupbox", w)
    return w


def groupbox_title(gb, title):
    if _is_alive(gb) and isinstance(gb, wx.StaticBox):
        _safe(gb.SetLabel, str(title))


def groupbox_position(gb, x, y):
    _set_position(gb, x, y)


def groupbox_size(gb, w, h):
    _set_size(gb, w, h)


def groupbox_bgcolor(gb, color):
    _set_bg(gb, color)


def groupbox_show(gb):
    _show(gb)


def groupbox_hide(gb):
    _hide(gb)


def groupbox_destroy(gb):
    _destroy(gb)


def groupbox_is_visible(gb):
    return _is_visible(gb)


# ==================================================================
# 17. TABS
# ==================================================================
def tabs(parent):
    w = wx.Notebook(parent)
    _registry.register("tabs", w)
    return w


def tabs_add(nb, title):
    if _is_alive(nb) and isinstance(nb, wx.Notebook):
        p = wx.Panel(nb)
        nb.AddPage(p, str(title))
        return p
    return None


def tabs_remove(nb, idx):
    i = _safe_int(idx, -1)
    if _is_alive(nb) and isinstance(nb, wx.Notebook) and 0 <= i < nb.GetPageCount():
        _safe(nb.DeletePage, i)


def tabs_select(nb, idx):
    i = _safe_int(idx, -1)
    if _is_alive(nb) and isinstance(nb, wx.Notebook) and 0 <= i < nb.GetPageCount():
        _safe(nb.SetSelection, i)


def tabs_selected(nb):
    try:
        return nb.GetSelection() if isinstance(nb, wx.Notebook) and _is_alive(nb) else -1
    except RuntimeError:
        return -1


def tabs_count(nb):
    try:
        return nb.GetPageCount() if isinstance(nb, wx.Notebook) and _is_alive(nb) else 0
    except RuntimeError:
        return 0


def tabs_position(nb, x, y):
    _set_position(nb, x, y)


def tabs_size(nb, w, h):
    _set_size(nb, w, h)


def tabs_show(nb):
    _show(nb)


def tabs_hide(nb):
    _hide(nb)


def tabs_destroy(nb):
    _destroy(nb)


def tabs_is_visible(nb):
    return _is_visible(nb)


def tabs_on_change(nb, callback):
    if _is_alive(nb) and isinstance(nb, wx.Notebook) and callable(callback):
        _safe(nb.Bind, wx.EVT_NOTEBOOK_PAGE_CHANGED,
              lambda evt, _n=nb, _cb=callback: _safe_callback(_cb, _n, evt.GetSelection())
              if _is_alive(_n) else None)


def tabs_set_title(nb, idx, title):
    if _is_alive(nb) and isinstance(nb, wx.Notebook) and 0 <= _safe_int(idx) < nb.GetPageCount():
        _safe(nb.SetPageText, _safe_int(idx), str(title))


# ==================================================================
# 17b. TABS (extended)
# ==================================================================
def tabs_page(nb, idx):
    try:
        if _is_alive(nb) and isinstance(nb, wx.Notebook):
            i = _safe_int(idx, -1)
            if 0 <= i < nb.GetPageCount():
                return nb.GetPage(i)
    except RuntimeError:
        pass
    return None


def tabs_page_title(nb, idx):
    try:
        if _is_alive(nb) and isinstance(nb, wx.Notebook):
            i = _safe_int(idx, -1)
            if 0 <= i < nb.GetPageCount():
                return nb.GetPageText(i)
    except RuntimeError:
        pass
    return ""


def tabs_find(nb, title):
    if _is_alive(nb) and isinstance(nb, wx.Notebook):
        try:
            for i in range(nb.GetPageCount()):
                if nb.GetPageText(i).replace("&", "") == str(title):
                    return i
        except RuntimeError:
            pass
    return -1


def tabs_select_title(nb, title):
    idx = tabs_find(nb, title)
    if idx >= 0:
        tabs_select(nb, idx)


def tabs_enable_page(nb, idx, flag=True):
    try:
        if _is_alive(nb) and isinstance(nb, wx.Notebook):
            i = _safe_int(idx, -1)
            if 0 <= i < nb.GetPageCount():
                nb.EnablePage(i, bool(flag))
    except (RuntimeError, AttributeError):
        pass


def tabs_remove_all(nb):
    if _is_alive(nb) and isinstance(nb, wx.Notebook):
        try:
            while nb.GetPageCount() > 0:
                nb.DeletePage(0)
        except RuntimeError:
            pass


def tabs_first(nb):
    if tabs_count(nb) > 0:
        tabs_select(nb, 0)


def tabs_last(nb):
    n = tabs_count(nb)
    if n > 0:
        tabs_select(nb, n - 1)


def tabs_next(nb):
    n = tabs_count(nb)
    if n <= 0:
        return
    i = (tabs_selected(nb) + 1) % n
    tabs_select(nb, i)


def tabs_prev(nb):
    n = tabs_count(nb)
    if n <= 0:
        return
    i = (tabs_selected(nb) - 1) % n
    tabs_select(nb, i)


def tabs_on_page_close(nb, callback):
    if _is_alive(nb) and isinstance(nb, wx.Notebook) and callable(callback):
        _safe(nb.Bind, wx.EVT_NOTEBOOK_PAGE_CHANGING,
              lambda evt, _n=nb, _cb=callback: _safe_callback(_cb, _n, evt.GetSelection())
              if _is_alive(_n) else None)


# ==================================================================
# 18. TABLE
# ==================================================================
def table(parent, columns=None):
    cols = [str(c) for c in columns] if isinstance(columns, list) else []
    lv = wx.ListCtrl(parent, style=wx.LC_REPORT | wx.BORDER_SUNKEN)
    for idx, col_name in enumerate(cols):
        lv.InsertColumn(idx, col_name, width=_scale(100))
    _registry.register("table", lv)
    return lv


def _row_to_list(row):
    return list(row) if isinstance(row, (list, tuple)) else [row]


def _append_row(lv, values):
    if not values:
        return
    idx = lv.InsertItem(lv.GetItemCount(), str(values[0]))
    ncols = lv.GetColumnCount()
    for c in range(1, min(len(values), ncols)):
        lv.SetItem(idx, c, str(values[c]))


def table_rows(tbl, rows):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and isinstance(rows, (list, tuple)):
        try:
            tbl.Freeze()
            tbl.DeleteAllItems()
            for row in rows:
                _append_row(tbl, _row_to_list(row))
        except RuntimeError:
            pass
        finally:
            try:
                tbl.Thaw()
            except RuntimeError:
                pass


def table_add_row(tbl, row):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl):
        _append_row(tbl, _row_to_list(row))


def table_remove_row(tbl, idx):
    i = _safe_int(idx, -1)
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and 0 <= i < tbl.GetItemCount():
        _safe(tbl.DeleteItem, i)


def table_update_row(tbl, idx, row):
    i = _safe_int(idx, -1)
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and 0 <= i < tbl.GetItemCount():
        values = _row_to_list(row)
        for c, val in enumerate(values):
            if c < tbl.GetColumnCount():
                tbl.SetItem(i, c, str(val))


def table_clear(tbl):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl):
        _safe(tbl.DeleteAllItems)


def table_get(tbl, row, col):
    r, c = _safe_int(row), _safe_int(col)
    try:
        if isinstance(tbl, wx.ListCtrl) and _is_alive(tbl):
            if 0 <= r < tbl.GetItemCount() and 0 <= c < tbl.GetColumnCount():
                return tbl.GetItem(r, c).GetText()
    except RuntimeError:
        pass
    return ""


def table_set(tbl, row, col, value):
    r, c = _safe_int(row), _safe_int(col)
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl):
        if 0 <= r < tbl.GetItemCount() and 0 <= c < tbl.GetColumnCount():
            tbl.SetItem(r, c, str(value))


def table_columns(tbl, columns):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and isinstance(columns, list):
        while tbl.GetColumnCount() > 0:
            tbl.DeleteColumn(0)
        for idx, col_name in enumerate(columns):
            tbl.InsertColumn(idx, str(col_name), width=_scale(100))


def table_column_width(tbl, col, width):
    c = _safe_int(col)
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and 0 <= c < tbl.GetColumnCount():
        _safe(tbl.SetColumnWidth, c, _scale(width))


def table_select(tbl, row):
    r = _safe_int(row)
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl):
        item = tbl.GetFirstSelected()
        while item != -1:
            tbl.SetItemState(item, 0, wx.LIST_STATE_SELECTED)
            item = tbl.GetNextSelected(item)
        if 0 <= r < tbl.GetItemCount():
            tbl.SetItemState(r, wx.LIST_STATE_SELECTED, wx.LIST_STATE_SELECTED)
            tbl.Focus(r)


def table_selected(tbl):
    try:
        if isinstance(tbl, wx.ListCtrl) and _is_alive(tbl):
            return tbl.GetFirstSelected()
    except RuntimeError:
        pass
    return -1


def table_sort(tbl, col, direction="asc"):
    if not (_is_alive(tbl) and isinstance(tbl, wx.ListCtrl)):
        return
    c = _safe_int(col)
    ncols = tbl.GetColumnCount()
    nrows = tbl.GetItemCount()
    rows = []
    for r in range(nrows):
        rows.append([tbl.GetItemText(r, cc) for cc in range(ncols)])
    reverse = str(direction).lower() in ("desc", "descending")
    rows.sort(key=lambda x: x[c] if c < len(x) else "", reverse=reverse)
    tbl.DeleteAllItems()
    for row_data in rows:
        _append_row(tbl, row_data)


def table_position(tbl, x, y):
    _set_position(tbl, x, y)


def table_size(tbl, w, h):
    _set_size(tbl, w, h)


def table_show(tbl):
    _show(tbl)


def table_hide(tbl):
    _hide(tbl)


def table_enable(tbl):
    _enable(tbl, True)


def table_disable(tbl):
    _enable(tbl, False)


def table_destroy(tbl):
    _destroy(tbl)


def table_is_visible(tbl):
    return _is_visible(tbl)


def table_is_enabled(tbl):
    return _is_enabled(tbl)


def table_on_select(tbl, callback):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and callable(callback):
        _safe(tbl.Bind, wx.EVT_LIST_ITEM_SELECTED,
              lambda evt, _lv=tbl, _cb=callback: _safe_callback(_cb, _lv, evt.GetIndex())
              if _is_alive(_lv) else None)
        # clear events: report -1 so consumers drop their stale row index
        _safe(tbl.Bind, wx.EVT_LIST_ITEM_DESELECTED,
              lambda evt, _lv=tbl, _cb=callback: _safe_callback(_cb, _lv, -1)
              if _is_alive(_lv) else None)


def table_on_double_click(tbl, callback):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and callable(callback):
        _safe(tbl.Bind, wx.EVT_LIST_ITEM_ACTIVATED,
              lambda evt, _lv=tbl, _cb=callback: _safe_callback(_cb, _lv, evt.GetIndex())
              if _is_alive(_lv) else None)


# ==================================================================
# 18b. TABLE (extended)
# ==================================================================
def table_row_count(tbl):
    try:
        return tbl.GetItemCount() if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) else 0
    except RuntimeError:
        return 0


def table_column_count(tbl):
    try:
        return tbl.GetColumnCount() if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) else 0
    except RuntimeError:
        return 0


def table_get_row(tbl, row):
    r = _safe_int(row, -1)
    try:
        if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and 0 <= r < tbl.GetItemCount():
            n = tbl.GetColumnCount()
            return [tbl.GetItemText(r, c) for c in range(n)]
    except RuntimeError:
        pass
    return []


def table_select_all(tbl):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl):
        try:
            for i in range(tbl.GetItemCount()):
                tbl.SetItemState(i, wx.LIST_STATE_SELECTED, wx.LIST_STATE_SELECTED)
        except RuntimeError:
            pass


def table_deselect_all(tbl):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl):
        try:
            for i in range(tbl.GetItemCount()):
                tbl.SetItemState(i, 0, wx.LIST_STATE_SELECTED)
        except RuntimeError:
            pass


def table_set_row_bg(tbl, row, color):
    c = _to_wx_color(color)
    r = _safe_int(row, -1)
    if c is None or not (_is_alive(tbl) and isinstance(tbl, wx.ListCtrl)):
        return
    if 0 <= r < tbl.GetItemCount():
        try:
            item = tbl.GetItem(r)
            item.SetBackgroundColour(c)
            tbl.SetItem(item)
        except Exception:
            pass


def table_set_row_fg(tbl, row, color):
    c = _to_wx_color(color)
    r = _safe_int(row, -1)
    if c is None or not (_is_alive(tbl) and isinstance(tbl, wx.ListCtrl)):
        return
    if 0 <= r < tbl.GetItemCount():
        try:
            item = tbl.GetItem(r)
            item.SetTextColour(c)
            tbl.SetItem(item)
        except Exception:
            pass


def table_ensure_visible(tbl, row):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl):
        r = _safe_int(row, -1)
        if 0 <= r < tbl.GetItemCount():
            _safe(tbl.EnsureVisible, r)


def table_autosize(tbl):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl):
        try:
            for c in range(tbl.GetColumnCount()):
                tbl.SetColumnWidth(c, wx.LIST_AUTOSIZE)
        except RuntimeError:
            pass


def table_on_column_click(tbl, callback):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and callable(callback):
        _safe(tbl.Bind, wx.EVT_LIST_COL_CLICK,
              lambda evt, _lv=tbl, _cb=callback: _safe_callback(_cb, _lv, evt.GetColumn())
              if _is_alive(_lv) else None)


def table_on_right_click(tbl, callback):
    if _is_alive(tbl) and isinstance(tbl, wx.ListCtrl) and callable(callback):
        def h(evt, _lv=tbl, _cb=callback):
            if _is_alive(_lv):
                pos = evt.GetPosition()
                idx, _flags = _lv.HitTest(pos)
                _safe_callback(_cb, _lv, idx, pos.x, pos.y)
        _safe(tbl.Bind, wx.EVT_LIST_ITEM_RIGHT_CLICK, h)


# ==================================================================
# 19. TREE VIEW
# ==================================================================
def tree(parent):
    t = wx.TreeCtrl(parent, style=wx.TR_DEFAULT_STYLE | wx.TR_HAS_BUTTONS)
    root = t.AddRoot("Root")
    t._reb_items = {"root": root}
    t._reb_counter = 0
    _registry.register("tree", t)
    return t


def _find_item_id(tree_ctrl, item):
    for iid, iitem in tree_ctrl._reb_items.items():
        try:
            if iitem == item:
                return iid
        except RuntimeError:
            continue
    return None


def tree_add(tree_ctrl, parent_id_or_text, text=None):
    if not (_is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl)):
        return None
    if text is not None:
        parent_id, txt = str(parent_id_or_text), str(text)
    else:
        parent_id, txt = "root", str(parent_id_or_text)
    parent_item = tree_ctrl._reb_items.get(parent_id)
    if parent_item is None or not parent_item.IsOk():
        parent_item = tree_ctrl.GetRootItem()
    new_item = tree_ctrl.AppendItem(parent_item, txt)
    tree_ctrl._reb_counter += 1
    item_id = "item_" + str(tree_ctrl._reb_counter)
    tree_ctrl._reb_items[item_id] = new_item
    return item_id


def tree_remove(tree_ctrl, item_id):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl._reb_items.get(str(item_id))
        if item and item.IsOk():
            tree_ctrl.Delete(item)
            tree_ctrl._reb_items.pop(str(item_id), None)


def tree_clear(tree_ctrl):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        tree_ctrl.DeleteAllItems()
        root = tree_ctrl.AddRoot("Root")
        tree_ctrl._reb_items = {"root": root}
        tree_ctrl._reb_counter = 0


def tree_text(tree_ctrl, item_id, text):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl._reb_items.get(str(item_id))
        if item and item.IsOk():
            tree_ctrl.SetItemText(item, str(text))


def tree_parent(tree_ctrl, item_id):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl._reb_items.get(str(item_id))
        if item and item.IsOk():
            parent = tree_ctrl.GetItemParent(item)
            return _find_item_id(tree_ctrl, parent)
    return None


def tree_children(tree_ctrl, item_id):
    result = []
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        parent = tree_ctrl._reb_items.get(str(item_id))
        if parent and parent.IsOk():
            child, cookie = tree_ctrl.GetFirstChild(parent)
            while child.IsOk():
                cid = _find_item_id(tree_ctrl, child)
                if cid:
                    result.append(cid)
                child, cookie = tree_ctrl.GetNextChild(parent, cookie)
    return result


def tree_expand(tree_ctrl, item_id):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl._reb_items.get(str(item_id))
        if item and item.IsOk():
            tree_ctrl.Expand(item)


def tree_collapse(tree_ctrl, item_id):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl._reb_items.get(str(item_id))
        if item and item.IsOk():
            tree_ctrl.Collapse(item)


def tree_selected(tree_ctrl):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl.GetSelection()
        if item.IsOk():
            return _find_item_id(tree_ctrl, item)
    return None


def tree_select(tree_ctrl, item_id):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl._reb_items.get(str(item_id))
        if item and item.IsOk():
            tree_ctrl.SelectItem(item)


def tree_position(tree_ctrl, x, y):
    _set_position(tree_ctrl, x, y)


def tree_size(tree_ctrl, w, h):
    _set_size(tree_ctrl, w, h)


def tree_show(tree_ctrl):
    _show(tree_ctrl)


def tree_hide(tree_ctrl):
    _hide(tree_ctrl)


def tree_enable(tree_ctrl):
    _enable(tree_ctrl, True)


def tree_disable(tree_ctrl):
    _enable(tree_ctrl, False)


def tree_destroy(tree_ctrl):
    _destroy(tree_ctrl)


def tree_is_visible(tree_ctrl):
    return _is_visible(tree_ctrl)


def tree_is_enabled(tree_ctrl):
    return _is_enabled(tree_ctrl)


def tree_on_select(tree_ctrl, callback):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl) and callable(callback):
        def handler(evt, _t=tree_ctrl, _cb=callback):
            if _is_alive(_t):
                item = _t.GetSelection()
                if item.IsOk():
                    iid = _find_item_id(_t, item)
                    if iid:
                        _safe_callback(_cb, _t, iid)
        _safe(tree_ctrl.Bind, wx.EVT_TREE_SEL_CHANGED, handler)


def tree_on_expand(tree_ctrl, callback):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl) and callable(callback):
        def handler(evt, _t=tree_ctrl, _cb=callback):
            if _is_alive(_t):
                item = evt.GetItem()
                iid = _find_item_id(_t, item)
                if iid:
                    _safe_callback(_cb, _t, iid)
        _safe(tree_ctrl.Bind, wx.EVT_TREE_ITEM_EXPANDED, handler)


# ==================================================================
# 19b. TREE (extended)
# ==================================================================
def tree_root(tree_ctrl):
    if _is_alive(tree_ctrl) and hasattr(tree_ctrl, '_reb_items'):
        return "root" if "root" in tree_ctrl._reb_items else None
    return None


def tree_count(tree_ctrl):
    try:
        return tree_ctrl.GetCount() if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl) else 0
    except RuntimeError:
        return 0


def tree_get_text(tree_ctrl, item_id):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl._reb_items.get(str(item_id))
        if item and item.IsOk():
            try:
                return tree_ctrl.GetItemText(item)
            except RuntimeError:
                pass
    return ""


def tree_set_data(tree_ctrl, item_id, data):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl._reb_items.get(str(item_id))
        if item and item.IsOk():
            if not hasattr(tree_ctrl, '_reb_data'):
                tree_ctrl._reb_data = {}
            tree_ctrl._reb_data[str(item_id)] = data


def tree_get_data(tree_ctrl, item_id):
    if _is_alive(tree_ctrl) and hasattr(tree_ctrl, '_reb_data'):
        return tree_ctrl._reb_data.get(str(item_id))
    return None


def tree_select_all(tree_ctrl):
    pass  # wx.TreeCtrl is single-selection; kept for API symmetry


def tree_ensure_visible(tree_ctrl, item_id):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        item = tree_ctrl._reb_items.get(str(item_id))
        if item and item.IsOk():
            _safe(tree_ctrl.EnsureVisible, item)


def tree_expand_all(tree_ctrl):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        _safe(tree_ctrl.ExpandAll)


def tree_collapse_all(tree_ctrl):
    if _is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl):
        _safe(tree_ctrl.CollapseAll)


def tree_on_right_click(tree_ctrl, callback):
    if not (_is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl) and callable(callback)):
        return

    def h(evt, _t=tree_ctrl, _cb=callback):
        if not _is_alive(_t):
            return
        item = evt.GetItem()
        iid = _find_item_id(_t, item) if item.IsOk() else None
        pos = evt.GetPoint()
        _safe_callback(_cb, _t, iid, pos.x, pos.y)

    _safe(tree_ctrl.Bind, wx.EVT_TREE_ITEM_RIGHT_CLICK, h)


def tree_on_double_click(tree_ctrl, callback):
    if not (_is_alive(tree_ctrl) and isinstance(tree_ctrl, wx.TreeCtrl) and callable(callback)):
        return

    def h(evt, _t=tree_ctrl, _cb=callback):
        if not _is_alive(_t):
            return
        item = evt.GetItem()
        iid = _find_item_id(_t, item) if item.IsOk() else None
        if iid:
            _safe_callback(_cb, _t, iid)

    _safe(tree_ctrl.Bind, wx.EVT_TREE_ITEM_ACTIVATED, h)


# ==================================================================
# 20. MENU & MENUBAR
# ==================================================================
def menubar(owner):
    if _is_alive(owner) and isinstance(owner, wx.Frame):
        mb = wx.MenuBar()
        owner.SetMenuBar(mb)
        _registry.register("menubar", mb)
        return mb
    return None


def menubar_add(mb, title):
    if _is_alive(mb) and isinstance(mb, wx.MenuBar):
        menu = wx.Menu()
        mb.Append(menu, str(title))
        return menu
    return None


def menubar_remove(mb, title):
    if _is_alive(mb) and isinstance(mb, wx.MenuBar):
        for idx in range(mb.GetMenuCount()):
            if mb.GetMenuLabel(idx) == str(title):
                mb.Remove(idx)
                return


def menubar_clear(mb):
    if _is_alive(mb) and isinstance(mb, wx.MenuBar):
        while mb.GetMenuCount() > 0:
            mb.Remove(0)


def menu():
    return wx.Menu()


def menu_add(mnu, text, callback=None):
    if not (_is_alive(mnu) and isinstance(mnu, wx.Menu)):
        return None
    item = mnu.Append(wx.ID_ANY, str(text))
    item_id = item.GetId()
    if callback and callable(callback):
        def handler(evt, _m=mnu, _cb=callback):
            _safe_callback(_cb, _m)
        for frame in wx.GetTopLevelWindows():
            try:
                if isinstance(frame, wx.Frame):
                    _safe(frame.Bind, wx.EVT_MENU, handler, id=item_id)
            except RuntimeError:
                pass
    return item


def menu_add_separator(mnu):
    if _is_alive(mnu) and isinstance(mnu, wx.Menu):
        mnu.AppendSeparator()


def menu_add_submenu(mnu, title):
    if _is_alive(mnu) and isinstance(mnu, wx.Menu):
        submenu = wx.Menu()
        mnu.AppendSubMenu(submenu, str(title))
        return submenu
    return None


def menu_add_checkbox(mnu, text, default_val=False, callback=None):
    if not (_is_alive(mnu) and isinstance(mnu, wx.Menu)):
        return None
    item = mnu.AppendCheckItem(wx.ID_ANY, str(text))
    item.Check(bool(default_val))
    item_id = item.GetId()
    if callback and callable(callback):
        def handler(evt, _m=mnu, _it=item, _cb=callback):
            _safe_callback(_cb, _m, _it.IsChecked())
        for frame in wx.GetTopLevelWindows():
            try:
                if isinstance(frame, wx.Frame):
                    _safe(frame.Bind, wx.EVT_MENU, handler, id=item_id)
            except RuntimeError:
                pass
    return item


def menu_add_radio(mnu, group, text, value, callback=None):
    global _menu_radio_groups
    if not (_is_alive(mnu) and isinstance(mnu, wx.Menu)):
        return None
    g = str(group)
    grp = _menu_radio_groups.setdefault(g, {"items": [], "value": None})
    item = mnu.AppendRadioItem(wx.ID_ANY, str(text))
    item_id = item.GetId()
    grp["items"].append((item, str(value)))
    v = str(value)
    if callback and callable(callback):
        def handler(evt, _m=mnu, _g=g, _v=v, _cb=callback):
            if _g in _menu_radio_groups:
                _menu_radio_groups[_g]["value"] = _v
            _safe_callback(_cb, _m, _v)
        for frame in wx.GetTopLevelWindows():
            try:
                if isinstance(frame, wx.Frame):
                    _safe(frame.Bind, wx.EVT_MENU, handler, id=item_id)
            except RuntimeError:
                pass
    if len(grp["items"]) == 1:
        item.Check(True)
        grp["value"] = str(value)
    return item


def menu_remove(mnu, idx):
    i = _safe_int(idx, -1)
    if _is_alive(mnu) and isinstance(mnu, wx.Menu) and 0 <= i < mnu.GetMenuItemCount():
        _safe(mnu.Remove, mnu.FindItemByPosition(i))


def menu_clear(mnu):
    if _is_alive(mnu) and isinstance(mnu, wx.Menu):
        while mnu.GetMenuItemCount() > 0:
            mnu.Remove(mnu.FindItemByPosition(0))


# ==================================================================
# 20b. MENU (extended)
# ==================================================================
def menu_item_enable(item, flag=True):
    if isinstance(item, wx.MenuItem) and _is_alive(item):
        _safe(item.Enable, bool(flag))


def menu_item_disable(item):
    menu_item_enable(item, False)


def menu_item_is_enabled(item):
    try:
        return bool(item.IsEnabled()) if isinstance(item, wx.MenuItem) and _is_alive(item) else False
    except RuntimeError:
        return False


def menu_item_check(item, flag=True):
    if isinstance(item, wx.MenuItem) and _is_alive(item):
        _safe(item.Check, bool(flag))


def menu_item_is_checked(item):
    try:
        return bool(item.IsChecked()) if isinstance(item, wx.MenuItem) and _is_alive(item) else False
    except RuntimeError:
        return False


def menu_item_text(item, text):
    if isinstance(item, wx.MenuItem) and _is_alive(item):
        _safe(item.SetItemLabel, str(text))


def menu_item_get_text(item):
    try:
        return item.GetItemLabel() if isinstance(item, wx.MenuItem) and _is_alive(item) else ""
    except RuntimeError:
        return ""


def menu_item_id(item):
    try:
        return item.GetId() if isinstance(item, wx.MenuItem) and _is_alive(item) else -1
    except RuntimeError:
        return -1


def menu_enable(mnu, flag=True):
    if _is_alive(mnu) and isinstance(mnu, wx.Menu):
        try:
            for item in mnu.GetMenuItems():
                _safe(item.Enable, bool(flag))
        except RuntimeError:
            pass


def menu_find(mnu, text):
    if _is_alive(mnu) and isinstance(mnu, wx.Menu):
        try:
            for item in mnu.GetMenuItems():
                if item.GetItemLabel().replace("&", "") == str(text):
                    return item
        except RuntimeError:
            pass
    return None


def menubar_enable(mb, flag=True):
    if _is_alive(mb) and isinstance(mb, wx.MenuBar):
        for i in range(mb.GetMenuCount()):
            mnu = mb.GetMenu(i)
            if mnu:
                menu_enable(mnu, flag)


def menubar_find(mb, title):
    if _is_alive(mb) and isinstance(mb, wx.MenuBar):
        try:
            for i in range(mb.GetMenuCount()):
                if mb.GetMenuLabel(i).replace("&", "") == str(title):
                    return mb.GetMenu(i)
        except RuntimeError:
            pass
    return None


# ==================================================================
# 21. TOOLBAR
# ==================================================================
def _make_tool_bitmap(label_text):
    size = _scale(32)
    bmp = wx.Bitmap(size, size)
    dc = wx.MemoryDC()
    dc.SelectObject(bmp)
    dc.SetBackground(wx.Brush(wx.Colour(240, 240, 240)))
    dc.Clear()
    dc.SetTextForeground(wx.Colour(0, 0, 0))
    dc.SetFont(wx.Font(_scale(8), wx.FONTFAMILY_DEFAULT,
                       wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
    dc.DrawLabel(str(label_text)[:3], wx.Rect(0, 0, size, size), wx.ALIGN_CENTER)
    dc.SelectObject(wx.NullBitmap)
    return bmp


def toolbar(owner):
    if _is_alive(owner) and isinstance(owner, wx.Frame):
        w = owner.CreateToolBar()
        _registry.register("toolbar", w)
        return w
    return None


def toolbar_add_button(tb, text, callback=None):
    if _is_alive(tb) and isinstance(tb, wx.ToolBar):
        bmp = _make_tool_bitmap(text)
        tool = tb.AddTool(wx.ID_ANY, str(text), bmp)
        tool_id = tool.GetId()
        if callback and callable(callback):
            def handler(evt, _tb=tb, _cb=callback):
                _safe_callback(_cb, _tb)
            _safe(tb.Bind, wx.EVT_TOOL, handler, id=tool_id)
        tb.Realize()
        return tool
    return None


def toolbar_add_separator(tb):
    if _is_alive(tb) and isinstance(tb, wx.ToolBar):
        tb.AddSeparator()
        tb.Realize()


def toolbar_add_toggle(tb, text, default_val=False, callback=None):
    if _is_alive(tb) and isinstance(tb, wx.ToolBar):
        bmp = _make_tool_bitmap(text)
        tool_obj = tb.AddCheckTool(wx.ID_ANY, str(text), bmp)
        tool_id = tool_obj.GetId()
        if default_val:
            tb.ToggleTool(tool_id, True)
        if callback and callable(callback):
            def handler(evt, _tb=tb, _cb=callback):
                try:
                    state = evt.IsChecked()
                except AttributeError:
                    state = False
                _safe_callback(_cb, _tb, state)
            for frame in wx.GetTopLevelWindows():
                try:
                    if isinstance(frame, wx.Frame):
                        _safe(frame.Bind, wx.EVT_TOOL, handler, id=tool_id)
                except RuntimeError:
                    pass
        tb.Realize()
        return tool_obj
    return None


def toolbar_remove(tb, idx):
    i = _safe_int(idx, -1)
    if _is_alive(tb) and isinstance(tb, wx.ToolBar) and 0 <= i < tb.GetToolsCount():
        _safe(tb.DeleteToolByPos, i)
        _safe(tb.Realize)


def toolbar_clear(tb):
    if _is_alive(tb) and isinstance(tb, wx.ToolBar):
        while tb.GetToolsCount() > 0:
            tb.DeleteToolByPos(0)
        tb.Realize()


def toolbar_show(tb):
    _show(tb)


def toolbar_hide(tb):
    _hide(tb)


def toolbar_destroy(tb):
    _destroy(tb)


def toolbar_is_visible(tb):
    return _is_visible(tb)


def toolbar_separator(parent):
    sep = wx.Panel(parent, size=(_scale(1), _scale(24)))
    sep.SetBackgroundColour(wx.Colour(90, 90, 90))
    return sep


# ==================================================================
# 21b. TOOLBAR (extended)
# ==================================================================
def toolbar_tool_enable(tb, tool, flag=True):
    if not (_is_alive(tb) and isinstance(tb, wx.ToolBar)):
        return
    tid = tool.GetId() if hasattr(tool, 'GetId') else _safe_int(tool, -1)
    if tid >= 0:
        _safe(tb.EnableTool, tid, bool(flag))


def toolbar_tool_disable(tb, tool):
    toolbar_tool_enable(tb, tool, False)


def toolbar_tool_is_enabled(tb, tool):
    try:
        if _is_alive(tb) and isinstance(tb, wx.ToolBar):
            tid = tool.GetId() if hasattr(tool, 'GetId') else _safe_int(tool, -1)
            if tid >= 0:
                return bool(tb.GetToolEnabled(tid))
    except (RuntimeError, AttributeError):
        pass
    return False


def toolbar_tool_check(tb, tool, flag=True):
    if not (_is_alive(tb) and isinstance(tb, wx.ToolBar)):
        return
    tid = tool.GetId() if hasattr(tool, 'GetId') else _safe_int(tool, -1)
    if tid >= 0:
        _safe(tb.ToggleTool, tid, bool(flag))


def toolbar_tool_is_checked(tb, tool):
    try:
        if _is_alive(tb) and isinstance(tb, wx.ToolBar):
            tid = tool.GetId() if hasattr(tool, 'GetId') else _safe_int(tool, -1)
            if tid >= 0:
                return bool(tb.GetToolState(tid))
    except (RuntimeError, AttributeError):
        pass
    return False


def toolbar_tool_text(tb, tool, text):
    if _is_alive(tb) and isinstance(tb, wx.ToolBar):
        tid = tool.GetId() if hasattr(tool, 'GetId') else _safe_int(tool, -1)
        if tid >= 0:
            _safe(tb.SetToolShortHelp, tid, str(text))


def toolbar_tool_tooltip(tb, tool, text):
    if _is_alive(tb) and isinstance(tb, wx.ToolBar):
        tid = tool.GetId() if hasattr(tool, 'GetId') else _safe_int(tool, -1)
        if tid >= 0:
            _safe(tb.SetToolLongHelp, tid, str(text))


def toolbar_tool_count(tb):
    try:
        return tb.GetToolsCount() if _is_alive(tb) and isinstance(tb, wx.ToolBar) else 0
    except RuntimeError:
        return 0


def toolbar_tool_by_index(tb, idx):
    try:
        if _is_alive(tb) and isinstance(tb, wx.ToolBar):
            i = _safe_int(idx, -1)
            if 0 <= i < tb.GetToolsCount():
                return tb.GetToolByPos(i)
    except RuntimeError:
        pass
    return None


def toolbar_toggle(tb, flag=True):
    if _is_alive(tb) and isinstance(tb, wx.ToolBar):
        _safe(tb.Show, bool(flag))


def toolbar_enable(tb, flag=True):
    if _is_alive(tb) and isinstance(tb, wx.ToolBar):
        _safe(tb.Enable, bool(flag))


# ==================================================================
# 22. SCROLLAREA  (bare wx.ScrolledWindow — caller manages virtual size)
# ==================================================================
def scrollarea(parent):
    sw = wx.ScrolledWindow(parent, style=wx.VSCROLL | wx.HSCROLL)
    sw.SetScrollRate(_scale(5), _scale(5))
    _registry.register("scrollarea", sw)
    return sw


def scrollarea_scroll_to(sw, x, y):
    if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
        _safe(sw.Scroll, _safe_int(x), _safe_int(y))


def scrollarea_scroll_top(sw):
    if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
        _safe(sw.Scroll, 0, 0)


def scrollarea_scroll_bottom(sw):
    if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
        try:
            vx, _ = sw.GetViewStart()
            _, vy_unit = sw.GetScrollPixelsPerUnit()
            virtual_h = sw.GetVirtualSize().height
            target = max(0, virtual_h - sw.GetClientSize().height) // max(vy_unit, 1)
            sw.Scroll(vx, target)
        except RuntimeError:
            pass


def scrollarea_horizontal(sw, flag):
    if not (_is_alive(sw) and isinstance(sw, wx.ScrolledWindow)):
        return
    flag = bool(flag)
    try:
        style = sw.GetWindowStyleFlag()
        style = (style | wx.HSCROLL) if flag else (style & ~wx.HSCROLL)
        sw.SetWindowStyleFlag(style)
    except RuntimeError:
        pass


def scrollarea_vertical(sw, flag):
    if not (_is_alive(sw) and isinstance(sw, wx.ScrolledWindow)):
        return
    flag = bool(flag)
    try:
        style = sw.GetWindowStyleFlag()
        style = (style | wx.VSCROLL) if flag else (style & ~wx.VSCROLL)
        sw.SetWindowStyleFlag(style)
    except RuntimeError:
        pass


def scrollarea_position(sw, x, y):
    _set_position(sw, x, y)


def scrollarea_size(sw, w, h):
    _set_size(sw, w, h)


def scrollarea_bgcolor(sw, color):
    _set_bg(sw, color)


def scrollarea_show(sw):
    _show(sw)


def scrollarea_hide(sw):
    _hide(sw)


def scrollarea_destroy(sw):
    _destroy(sw)


def scrollarea_set_virtual_size(sw, w, h):
    if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
        _safe(sw.SetVirtualSize, wx.Size(_scale(w), _scale(h)))


def scrollarea_fit_inside(sw):
    if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
        _safe(sw.FitInside)


# ==================================================================
# 22b. SCROLLAREA (extended)
# ==================================================================
def scrollarea_get_view_start(sw):
    try:
        if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
            vx, vy = sw.GetViewStart()
            return (vx, vy)
    except RuntimeError:
        pass
    return (0, 0)


def scrollarea_get_scroll_rate(sw):
    try:
        if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
            x, y = sw.GetScrollPixelsPerUnit()
            return (x, y)
    except RuntimeError:
        pass
    return (0, 0)


def scrollarea_set_scroll_rate(sw, x, y):
    if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
        _safe(sw.SetScrollRate, _scale(x), _scale(y))


def scrollarea_get_virtual_size(sw):
    try:
        if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
            s = sw.GetVirtualSize()
            return (s.width, s.height)
    except RuntimeError:
        pass
    return (0, 0)


def scrollarea_scroll_by(sw, dx, dy):
    if _is_alive(sw) and isinstance(sw, wx.ScrolledWindow):
        try:
            vx, vy = sw.GetViewStart()
            sw.Scroll(vx + _safe_int(dx), vy + _safe_int(dy))
        except RuntimeError:
            pass


# ==================================================================
# 22c. SCROLLABLE PANEL  (ScrolledPanel — auto-sizing container)
#
# Whereas scrollarea() is a bare wx.ScrolledWindow (caller manages
# virtual size), scrollpanel() wraps wx.lib.scrolledpanel.ScrolledPanel
# so the virtual size follows the sizer contents automatically. This
# is the right primitive for browser-like / form-like scrollable
# layouts, and the recommended default for new code.
# ==================================================================
def _scrollpanel_ok(sp):
    if _scrolledpanel is None:
        return False
    if not isinstance(sp, _scrolledpanel.ScrolledPanel):
        return False
    try:
        sp.IsShown()
        sp.GetParent()
        return True
    except RuntimeError:
        return False
    except Exception:
        return False


def scrollpanel(parent, scroll_x=True, scroll_y=True):
    """
    Create an auto-sizing scrollable panel.

    Children added via a sizer (see scrollpanel_layout) expand the
    panel's virtual size, and scrollbars appear automatically. This
    mirrors the browser-style 'long page inside a window' pattern
    using native wx widgets.

    Falls back to a plain wx.ScrolledWindow if
    wx.lib.scrolledpanel is unavailable.

    `parent` MUST be a real wx.Window.
    """
    if _scrolledpanel is not None:
        style = wx.TAB_TRAVERSAL
        if scroll_y:
            style |= wx.VSCROLL
        if scroll_x:
            style |= wx.HSCROLL
        sp = _scrolledpanel.ScrolledPanel(parent, style=style)
        sp.SetScrollRate(_scale(15), _scale(15))
        sp.SetupScrolling(scroll_x=bool(scroll_x),
                          scroll_y=bool(scroll_y),
                          scrollToTop=True)
        _registry.register("scrollpanel", sp)
        return sp

    # Fallback: bare ScrolledWindow (caller must FitInside manually)
    sw = wx.ScrolledWindow(parent, style=wx.VSCROLL | wx.HSCROLL)
    sw.SetScrollRate(_scale(5), _scale(5))
    _registry.register("scrollpanel", sw)
    return sw


def scrollpanel_layout(sp, sizer):
    """
    Install `sizer` as the scroll panel's top sizer AND wire it up so
    the virtual size tracks content. Safe to call repeatedly.
    """
    if not _scrollpanel_ok(sp):
        # Fallback path for plain ScrolledWindow
        if _is_alive(sp) and isinstance(sp, wx.ScrolledWindow) and _is_alive(sizer):
            try:
                sp.SetSizer(sizer)
                sp.FitInside()
                sp.Layout()
            except RuntimeError:
                pass
        return
    if not (_is_alive(sizer) and isinstance(sizer, wx.Sizer)):
        return
    try:
        sp.SetSizer(sizer)
        sp.SetAutoLayout(True)
        sp.SetupScrolling(scroll_x=True, scroll_y=True, scrollToTop=True)
        sp.Layout()
    except RuntimeError:
        pass


def scrollpanel_setup(sp, scroll_x=True, scroll_y=True, scroll_to_top=True):
    """Re-run SetupScrolling (call after bulk child additions)."""
    if _scrollpanel_ok(sp):
        try:
            sp.SetupScrolling(scroll_x=bool(scroll_x),
                              scroll_y=bool(scroll_y),
                              scrollToTop=bool(scroll_to_top))
        except RuntimeError:
            pass
    elif _is_alive(sp) and isinstance(sp, wx.ScrolledWindow):
        _safe(sp.FitInside)


def scrollpanel_fit(sp):
    """Recompute virtual size from sizer children."""
    if _scrollpanel_ok(sp):
        try:
            sp.FitInside()
        except RuntimeError:
            pass
    elif _is_alive(sp) and isinstance(sp, wx.ScrolledWindow):
        _safe(sp.FitInside)


def scrollpanel_auto_layout(sp, flag=True):
    if _scrollpanel_ok(sp):
        try:
            sp.SetAutoLayout(bool(flag))
        except RuntimeError:
            pass


def scrollpanel_scroll_to(sp, x, y):
    """Scroll so (x, y) in *pixel* coordinates is at the top-left."""
    if not _is_alive(sp):
        return
    try:
        if _scrollpanel_ok(sp):
            # ScrolledPanel.Scroll() takes pixel coordinates.
            sp.Scroll(int(x), int(y))
        elif isinstance(sp, wx.ScrolledWindow):
            ux, uy = sp.GetScrollPixelsPerUnit()
            sp.Scroll(_safe_int(x) // max(ux, 1),
                      _safe_int(y) // max(uy, 1))
    except RuntimeError:
        pass


def scrollpanel_scroll_to_widget(sp, child):
    """Scroll so `child` is visible (browser-style anchor jump)."""
    if not (_is_alive(sp) and _is_alive(child)):
        return
    try:
        pos = child.GetPosition()
        scrollpanel_scroll_to(sp, pos.x, pos.y)
    except RuntimeError:
        pass


def scrollpanel_scroll_top(sp):
    if _is_alive(sp):
        try:
            sp.Scroll(0, 0)
        except RuntimeError:
            pass


def scrollpanel_scroll_bottom(sp):
    if not _is_alive(sp):
        return
    try:
        vs = sp.GetVirtualSize()
        cs = sp.GetClientSize()
        scrollpanel_scroll_to(sp, 0, max(0, vs.height - cs.height))
    except RuntimeError:
        pass


def scrollpanel_set_scroll_rate(sp, x, y):
    if _is_alive(sp) and isinstance(sp, wx.ScrolledWindow):
        _safe(sp.SetScrollRate, _scale(x), _scale(y))


def scrollpanel_get_virtual_size(sp):
    try:
        if _is_alive(sp) and isinstance(sp, wx.ScrolledWindow):
            s = sp.GetVirtualSize()
            return (s.width, s.height)
    except RuntimeError:
        pass
    return (0, 0)


def scrollpanel_get_view_start(sp):
    try:
        if _is_alive(sp) and isinstance(sp, wx.ScrolledWindow):
            vx, vy = sp.GetViewStart()
            return (vx, vy)
    except RuntimeError:
        pass
    return (0, 0)


def scrollpanel_show(sp):
    _show(sp)


def scrollpanel_hide(sp):
    _hide(sp)


def scrollpanel_destroy(sp):
    _destroy(sp)


def scrollpanel_is_visible(sp):
    return _is_visible(sp)


def scrollpanel_bgcolor(sp, color):
    _set_bg(sp, color)


def scrollpanel_position(sp, x, y):
    _set_position(sp, x, y)


def scrollpanel_size(sp, w, h):
    _set_size(sp, w, h)


# ==================================================================
# 22d. SCROLLABLE PAGE  (browser-like composite)
#
# A frame-friendly vertical container:
#   root   = wx.Panel
#   ├─ header (fixed, optional)
#   └─ scrollpanel (fills remaining space)
#        └─ content sizer (VERTICAL) — add rows here
#
# Usage:
#   page = scroll_page(parent_panel)
#   layout_add(page["content"], my_label, padding=10)
#   scrollpanel_fit(page["scroll"])
# ==================================================================
def scroll_page(parent, header_widget=None):
    """
    Build a scrollable page inside `parent`.

    Returns a dict:
      { "root":     Panel,
        "scroll":   ScrolledPanel,
        "content":  BoxSizer(VERTICAL) for children }

    Add children to page["content"], then call
    scrollpanel_fit(page["scroll"]) if you added them after layout.
    """
    if not (_is_alive(parent) and isinstance(parent, wx.Window)):
        _log.warning("scroll_page: parent must be a live wx.Window")
        return None

    root = wx.Panel(parent)
    _registry.register("scroll_page", root)

    outer = wx.BoxSizer(wx.VERTICAL)
    if header_widget is not None and _is_alive(header_widget):
        outer.Add(header_widget, 0, wx.EXPAND | wx.ALL, _scale(5))

    sp = scrollpanel(root, scroll_x=False, scroll_y=True)
    content = wx.BoxSizer(wx.VERTICAL)
    scrollpanel_layout(sp, content)
    outer.Add(sp, 1, wx.EXPAND)

    root.SetSizer(outer)
    outer.Layout()

    return {"root": root, "scroll": sp, "content": content}


# ==================================================================
# 23. SPLITTER
# ==================================================================
def splitter(parent, orientation="horizontal"):
    orient = str(orientation).lower()
    style = wx.SP_3D
    style |= wx.SP_VERTICAL if orient == "vertical" else wx.SP_HORIZONTAL
    w = wx.SplitterWindow(parent, style=style)
    _registry.register("splitter", w)
    return w


def splitter_position(sp, pos):
    if _is_alive(sp) and isinstance(sp, wx.SplitterWindow):
        _safe(sp.SetSashPosition, _scale(pos))


def splitter_size(sp, w, h):
    _set_size(sp, w, h)


def splitter_min_size(sp, size):
    if _is_alive(sp) and isinstance(sp, wx.SplitterWindow):
        _safe(sp.SetMinimumPaneSize, _scale(size))


def splitter_show(sp):
    _show(sp)


def splitter_hide(sp):
    _hide(sp)


def splitter_destroy(sp):
    _destroy(sp)


def splitter_split_vertical(sp, left, right, sash_pos=200):
    if _is_alive(sp) and isinstance(sp, wx.SplitterWindow):
        _safe(sp.SplitVertically, left, right, _scale(sash_pos))


def splitter_split_horizontal(sp, top, bottom, sash_pos=200):
    if _is_alive(sp) and isinstance(sp, wx.SplitterWindow):
        _safe(sp.SplitHorizontally, top, bottom, _scale(sash_pos))


# ==================================================================
# 23b. SPLITTER (extended)
# ==================================================================
def splitter_get_position(sp):
    try:
        return sp.GetSashPosition() if _is_alive(sp) and isinstance(sp, wx.SplitterWindow) else 0
    except RuntimeError:
        return 0


def splitter_unsplit(sp):
    if _is_alive(sp) and isinstance(sp, wx.SplitterWindow):
        _safe(sp.Unsplit)


def splitter_is_split(sp):
    try:
        return bool(sp.IsSplit()) if _is_alive(sp) and isinstance(sp, wx.SplitterWindow) else False
    except RuntimeError:
        return False


def splitter_get_min_size(sp):
    try:
        return sp.GetMinimumPaneSize() if _is_alive(sp) and isinstance(sp, wx.SplitterWindow) else 0
    except RuntimeError:
        return 0


def splitter_sash_gravity(sp, gravity):
    if _is_alive(sp) and isinstance(sp, wx.SplitterWindow):
        try:
            sp.SetSashGravity(float(gravity))
        except (RuntimeError, ValueError):
            pass


def splitter_get_sash_gravity(sp):
    try:
        return float(sp.GetSashGravity()) if _is_alive(sp) and isinstance(sp, wx.SplitterWindow) else 0.0
    except (RuntimeError, ValueError):
        return 0.0


def splitter_on_sash_change(sp, callback):
    if _is_alive(sp) and isinstance(sp, wx.SplitterWindow) and callable(callback):
        _safe(sp.Bind, wx.EVT_SPLITTER_SASH_POS_CHANGED,
              lambda evt, _s=sp, _cb=callback: _safe_callback(_cb, _s, evt.GetSashPosition())
              if _is_alive(_s) else None)


# ==================================================================
# 24. STATUS BAR
# ==================================================================
def statusbar(win, num_fields=1):
    if _is_alive(win) and isinstance(win, wx.Frame):
        sb = win.CreateStatusBar(_safe_int(num_fields, 1))
        _registry.register("statusbar", sb)
        return sb
    return None


def statusbar_set_text(sb, text, idx=0):
    i = _safe_int(idx, 0)
    if _is_alive(sb) and isinstance(sb, wx.StatusBar) and 0 <= i < sb.GetFieldsCount():
        _safe(sb.SetStatusText, str(text), i)


def statusbar_get_text(sb, idx=0):
    i = _safe_int(idx, 0)
    try:
        if isinstance(sb, wx.StatusBar) and _is_alive(sb) and 0 <= i < sb.GetFieldsCount():
            return sb.GetStatusText(i)
    except RuntimeError:
        pass
    return ""


def statusbar_set_fields(sb, count):
    if _is_alive(sb) and isinstance(sb, wx.StatusBar):
        _safe(sb.SetFieldsCount, _safe_int(count, 1))


def statusbar_get_fields(sb):
    try:
        return sb.GetFieldsCount() if isinstance(sb, wx.StatusBar) and _is_alive(sb) else 0
    except RuntimeError:
        return 0


def statusbar_clear(sb):
    if _is_alive(sb) and isinstance(sb, wx.StatusBar):
        for idx in range(sb.GetFieldsCount()):
            sb.SetStatusText("", idx)


def statusbar_show(sb, flag=True):
    if _is_alive(sb) and isinstance(sb, wx.StatusBar):
        _safe(sb.Show, bool(flag))


def statusbar_is_visible(sb):
    return _is_visible(sb)


def statusbar_destroy(sb):
    _destroy(sb)


# ==================================================================
# 24b. STATUS BAR (extended)
# ==================================================================
def statusbar_set_widths(sb, widths):
    if _is_alive(sb) and isinstance(sb, wx.StatusBar) and isinstance(widths, (list, tuple)):
        _safe(sb.SetStatusWidths, list(widths))


def statusbar_get_widths(sb):
    """
    Return the widths of all status-bar fields, or [] on failure.

    wx.StatusBar has no GetStatusWidths() method — only GetStatusWidth(i).
    We iterate fields ourselves.
    """
    if not (_is_alive(sb) and isinstance(sb, wx.StatusBar)):
        return []
    try:
        n = sb.GetFieldsCount()
        return [sb.GetStatusWidth(i) for i in range(n)]
    except (RuntimeError, AttributeError):
        return []


def statusbar_set_style(sb, idx, style):
    if not (_is_alive(sb) and isinstance(sb, wx.StatusBar)):
        return
    s = wx.SB_FLAT if str(style).lower() == "flat" else wx.SB_SUNKEN
    try:
        sb.SetStatusStyles([_safe_int(idx, 0)], [s])
    except RuntimeError:
        pass


def statusbar_set_text_color(sb, color, idx=None):
    c = _to_wx_color(color)
    if c is None or not (_is_alive(sb) and isinstance(sb, wx.StatusBar)):
        return
    try:
        sb.SetForegroundColour(c)
    except RuntimeError:
        pass


def statusbar_on_click(sb, callback):
    if _is_alive(sb) and isinstance(sb, wx.StatusBar) and callable(callback):
        def h(evt, _s=sb, _cb=callback):
            try:
                idx = _s.GetFieldIndexForEvent(evt) if hasattr(_s, 'GetFieldIndexForEvent') else -1
            except Exception:
                idx = -1
            _safe_callback(_cb, _s, idx)
        _safe(sb.Bind, wx.EVT_LEFT_UP, h)


# ==================================================================
# 25. BIND
# ==================================================================
_KEY_MAP = {
    'F1': wx.WXK_F1, 'F2': wx.WXK_F2, 'F3': wx.WXK_F3, 'F4': wx.WXK_F4,
    'F5': wx.WXK_F5, 'F6': wx.WXK_F6, 'F7': wx.WXK_F7, 'F8': wx.WXK_F8,
    'F9': wx.WXK_F9, 'F10': wx.WXK_F10, 'F11': wx.WXK_F11, 'F12': wx.WXK_F12,
    'ENTER': wx.WXK_RETURN, 'ESC': wx.WXK_ESCAPE, 'TAB': wx.WXK_TAB,
    'SPACE': wx.WXK_SPACE, 'DELETE': wx.WXK_DELETE, 'BACKSPACE': wx.WXK_BACK,
}


def bind(win, event_type, shortcut_or_key, callback):
    if not _is_alive(win):
        return
    if str(event_type).upper() != "KEY_SHORTCUT" or not callable(callback):
        return
    parts = str(shortcut_or_key).split('+')
    key = parts[-1].strip().upper()
    modifiers = [p.strip().upper() for p in parts[:-1]]
    key_code = ord(key) if len(key) == 1 else _KEY_MAP.get(key, 0)
    if key_code == 0:
        return
    ctrl = 'CTRL' in modifiers or 'CONTROL' in modifiers
    shift = 'SHIFT' in modifiers
    alt = 'ALT' in modifiers

    target = win if isinstance(win, wx.Frame) else win.GetTopLevelParent()
    if not _is_alive(target):
        return
    if not hasattr(target, '_reb_shortcuts'):
        target._reb_shortcuts = []
    target._reb_shortcuts.append({
        'key': key_code, 'ctrl': ctrl, 'shift': shift,
        'alt': alt, 'cb': callback,
    })
    if not getattr(target, '_reb_shortcut_bound', False):
        def shortcut_handler(evt, _t=target):
            if not _is_alive(_t):
                evt.Skip()
                return
            for sc in _t._reb_shortcuts:
                if (evt.GetKeyCode() == sc['key'] and
                        evt.ControlDown() == sc['ctrl'] and
                        evt.ShiftDown() == sc['shift'] and
                        evt.AltDown() == sc['alt']):
                    _safe_callback(sc['cb'])
                    return
            evt.Skip()

        _safe(target.Bind, wx.EVT_CHAR_HOOK, shortcut_handler)
        target._reb_shortcut_bound = True


# ==================================================================
# 25b. BIND (extended)
# ==================================================================
_EVENT_MAP = {
    "click":          wx.EVT_LEFT_UP,
    "double_click":   wx.EVT_LEFT_DCLICK,
    "right_click":    wx.EVT_RIGHT_UP,
    "middle_click":   wx.EVT_MIDDLE_UP,
    "motion":         wx.EVT_MOTION,
    "mouse_wheel":    wx.EVT_MOUSEWHEEL,
    "enter_window":   wx.EVT_ENTER_WINDOW,
    "leave_window":   wx.EVT_LEAVE_WINDOW,
    "focus":          wx.EVT_SET_FOCUS,
    "kill_focus":     wx.EVT_KILL_FOCUS,
    "key_down":       wx.EVT_KEY_DOWN,
    "key_up":         wx.EVT_KEY_UP,
    "char":           wx.EVT_CHAR,
    "char_hook":      wx.EVT_CHAR_HOOK,
    "size":           wx.EVT_SIZE,
    "move":           wx.EVT_MOVE,
    "close":          wx.EVT_CLOSE,
    "idle":           wx.EVT_IDLE,
}


def bind_event(widget, event_name, callback):
    if not (_is_alive(widget) and callable(callback)):
        return
    evt = _EVENT_MAP.get(str(event_name).lower())
    if evt is None:
        _log.warning("bind_event: unknown event '%s'", event_name)
        return

    def handler(evt_obj, _w=widget, _cb=callback):
        if _is_alive(_w):
            _safe_callback(_cb, _w, evt_obj)
        try:
            evt_obj.Skip()
        except Exception:
            pass

    _safe(widget.Bind, evt, handler)


def unbind_event(widget, event_name):
    if not _is_alive(widget):
        return
    evt = _EVENT_MAP.get(str(event_name).lower())
    if evt is None:
        return
    try:
        widget.Unbind(evt)
    except (AttributeError, RuntimeError):
        pass


def bind_mouse_wheel(widget, callback):
    if _is_alive(widget) and callable(callback):
        def h(evt, _w=widget, _cb=callback):
            if _is_alive(_w):
                _safe_callback(_cb, _w, evt.GetWheelDelta(),
                               evt.GetX(), evt.GetY())
        _safe(widget.Bind, wx.EVT_MOUSEWHEEL, h)


def bind_right_click(widget, callback):
    if _is_alive(widget) and callable(callback):
        def h(evt, _w=widget, _cb=callback):
            if _is_alive(_w):
                _safe_callback(_cb, _w, evt.GetX(), evt.GetY())
        _safe(widget.Bind, wx.EVT_RIGHT_UP, h)


def bind_middle_click(widget, callback):
    if _is_alive(widget) and callable(callback):
        def h(evt, _w=widget, _cb=callback):
            if _is_alive(_w):
                _safe_callback(_cb, _w, evt.GetX(), evt.GetY())
        _safe(widget.Bind, wx.EVT_MIDDLE_UP, h)


def bind_motion(widget, callback):
    if _is_alive(widget) and callable(callback):
        def h(evt, _w=widget, _cb=callback):
            if _is_alive(_w):
                _safe_callback(_cb, _w, evt.GetX(), evt.GetY())
        _safe(widget.Bind, wx.EVT_MOTION, h)


def bind_enter(widget, callback):
    if _is_alive(widget) and callable(callback):
        _safe(widget.Bind, wx.EVT_ENTER_WINDOW,
              lambda evt, _w=widget, _cb=callback: _safe_callback(_cb, _w)
              if _is_alive(_w) else None)


def bind_leave(widget, callback):
    if _is_alive(widget) and callable(callback):
        _safe(widget.Bind, wx.EVT_LEAVE_WINDOW,
              lambda evt, _w=widget, _cb=callback: _safe_callback(_cb, _w)
              if _is_alive(_w) else None)


def bind_timer(widget, interval_ms, callback, one_shot=False):
    if not (_is_alive(widget) and callable(callback)):
        return None
    timer = wx.Timer(widget)

    def on_tick(evt, _w=widget, _cb=callback, _one=one_shot, _t=timer):
        if _one:
            try:
                _t.Stop()
            except RuntimeError:
                pass
        if _is_alive(_w):
            _safe_callback(_cb, _w)

    widget.Bind(wx.EVT_TIMER, on_tick, timer)
    timer.Start(max(1, _safe_int(interval_ms, 100)))
    return timer


# ==================================================================
# 26. DIALOGS
# ==================================================================
def _msgbox(text, title, style):
    parent = _safe_parent()
    try:
        wx.MessageBox(str(text), str(title), style, parent)
    except RuntimeError:
        wx.MessageBox(str(text), str(title), style)


def message(title="Message", text=""):
    _msgbox(text, title, wx.OK | wx.ICON_INFORMATION)


def info(title="Information", text=""):
    _msgbox(text, title, wx.OK | wx.ICON_INFORMATION)


def warning(title="Warning", text=""):
    _msgbox(text, title, wx.OK | wx.ICON_WARNING)


def error(title="Error", text=""):
    _msgbox(text, title, wx.OK | wx.ICON_ERROR)


def confirm(title="Confirm", text=""):
    parent = _safe_parent()
    try:
        return wx.MessageBox(str(text), str(title),
                             wx.YES_NO | wx.ICON_QUESTION, parent) == wx.YES
    except RuntimeError:
        return wx.MessageBox(str(text), str(title),
                             wx.YES_NO | wx.ICON_QUESTION) == wx.YES


def ask_yesno(title="Question", text=""):
    parent = _safe_parent()
    try:
        result = wx.MessageBox(str(text), str(title),
                               wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION, parent)
    except RuntimeError:
        result = wx.MessageBox(str(text), str(title),
                               wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION)
    if result == wx.YES:
        return "yes"
    if result == wx.NO:
        return "no"
    return "cancel"


def ask_input(title="Input", text=""):
    parent = _safe_parent()
    try:
        dlg = wx.TextEntryDialog(parent, str(text), str(title))
    except RuntimeError:
        dlg = wx.TextEntryDialog(None, str(text), str(title))
    result = dlg.GetValue() if dlg.ShowModal() == wx.ID_OK else ""
    dlg.Destroy()
    return result


def openfile(title="Open File", filter_str="All Files (*.*)|*.*"):
    parent = _safe_parent()
    try:
        dlg = wx.FileDialog(parent, str(title), wildcard=str(filter_str),
                            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
    except RuntimeError:
        dlg = wx.FileDialog(None, str(title), wildcard=str(filter_str),
                            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
    if dlg.ShowModal() == wx.ID_CANCEL:
        dlg.Destroy()
        return ""
    path = dlg.GetPath()
    dlg.Destroy()
    return path


def savefile(title="Save File", filter_str="All Files (*.*)|*.*"):
    parent = _safe_parent()
    try:
        dlg = wx.FileDialog(parent, str(title), wildcard=str(filter_str),
                            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
    except RuntimeError:
        dlg = wx.FileDialog(None, str(title), wildcard=str(filter_str),
                            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
    if dlg.ShowModal() == wx.ID_CANCEL:
        dlg.Destroy()
        return ""
    path = dlg.GetPath()
    dlg.Destroy()
    return path


def folder(title="Select Folder"):
    parent = _safe_parent()
    try:
        dlg = wx.DirDialog(parent, str(title),
                           style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST)
    except RuntimeError:
        dlg = wx.DirDialog(None, str(title),
                           style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST)
    if dlg.ShowModal() == wx.ID_CANCEL:
        dlg.Destroy()
        return ""
    path = dlg.GetPath()
    dlg.Destroy()
    return path


def notify(title="Notification", text=""):
    parent = _safe_parent()
    try:
        dlg = wx.MessageDialog(parent, str(text), str(title), wx.OK | wx.ICON_INFORMATION)
    except RuntimeError:
        dlg = wx.MessageDialog(None, str(text), str(title), wx.OK | wx.ICON_INFORMATION)
    dlg.ShowModal()
    dlg.Destroy()


def toast(text=""):
    parent = _safe_parent()
    try:
        t = wx.Frame(parent, title="", size=(_scale(300), _scale(80)),
                     style=wx.STAY_ON_TOP | wx.FRAME_NO_TASKBAR | wx.BORDER_NONE)
        t.SetBackgroundColour(wx.Colour(50, 50, 50))
        lbl = wx.StaticText(t, label=str(text), pos=(_scale(10), _scale(10)))
        lbl.SetForegroundColour(wx.WHITE)
        t.CenterOnParent()
        t.Show()
        wx.CallLater(2000, _destroy, t)
    except RuntimeError:
        pass


# ==================================================================
# 26b. DIALOGS (extended)
# ==================================================================
def openfiles(title="Open Files", filter_str="All Files (*.*)|*.*"):
    parent = _safe_parent()
    try:
        dlg = wx.FileDialog(parent, str(title), wildcard=str(filter_str),
                            style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST)
    except RuntimeError:
        dlg = wx.FileDialog(None, str(title), wildcard=str(filter_str),
                            style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST)
    if dlg.ShowModal() == wx.ID_CANCEL:
        dlg.Destroy()
        return []
    paths = list(dlg.GetPaths())
    dlg.Destroy()
    return paths


def message_custom(title, text, buttons):
    if not isinstance(buttons, (list, tuple)) or not buttons:
        return -1
    parent = _safe_parent()
    try:
        dlg = wx.MessageDialog(parent, str(text), str(title),
                               wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION)
    except RuntimeError:
        dlg = wx.MessageDialog(None, str(text), str(title),
                               wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION)
    result = dlg.ShowModal()
    dlg.Destroy()
    if result == wx.ID_YES:
        return 0
    if result == wx.ID_NO:
        return 1 if len(buttons) > 1 else 0
    if result == wx.ID_CANCEL:
        return 2 if len(buttons) > 2 else max(0, len(buttons) - 1)
    return -1


def ask_multiline(title="Input", text="", default=""):
    parent = _safe_parent()
    try:
        dlg = wx.TextEntryDialog(parent, str(text), str(title),
                                 value=str(default),
                                 style=wx.TE_MULTILINE | wx.OK | wx.CANCEL)
    except TypeError:
        dlg = wx.TextEntryDialog(parent, str(text), str(title), str(default))
    result = dlg.GetValue() if dlg.ShowModal() == wx.ID_OK else ""
    dlg.Destroy()
    return result


def ask_password(title="Password", text=""):
    parent = _safe_parent()
    try:
        dlg = wx.PasswordEntryDialog(parent, str(text), str(title))
        result = dlg.GetValue() if dlg.ShowModal() == wx.ID_OK else ""
        dlg.Destroy()
        return result
    except Exception:
        return ask_input(title, text)


def ask_choice(title="Choose", text="", choices=None):
    if not isinstance(choices, (list, tuple)) or not choices:
        return ""
    parent = _safe_parent()
    try:
        dlg = wx.SingleChoiceDialog(parent, str(text), str(title),
                                    [str(c) for c in choices])
        result = dlg.GetStringSelection() if dlg.ShowModal() == wx.ID_OK else ""
        dlg.Destroy()
        return result
    except Exception:
        return ""


def ask_number(title="Number", text="", default=0, min_val=None, max_val=None):
    parent = _safe_parent()
    try:
        dlg = wx.TextEntryDialog(parent, str(text), str(title), str(default))
        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            return None
        raw = dlg.GetValue()
        dlg.Destroy()
        n = int(raw)
        if min_val is not None and n < int(min_val):
            return None
        if max_val is not None and n > int(max_val):
            return None
        return n
    except (ValueError, RuntimeError):
        return None


def ask_color(title="Choose Colour", default="#ffffff"):
    """
    Colour picker dialog. Returns "#rrggbb" or "" on cancel.

    Uses the documented wx.ColourDialog(parent, data) form. The
    two-step pattern (create dialog, then GetColourData().SetColour)
    is unsafe on wxWidgets 3.2.x and can crash when the dialog
    is dismissed.
    """
    try:
        parent = _safe_parent()
    except Exception:
        parent = None

    # Build a wx.ColourData with the requested initial colour.
    init = _to_wx_color(default) or wx.Colour(255, 255, 255)

    try:
        data = wx.ColourData()
    except Exception:
        data = None

    if data is not None:
        try:
            data.SetChooseFull(True)
        except Exception:
            pass
        try:
            data.SetColour(init)
        except Exception:
            pass

    # Construct the dialog — either with data, or fall back to bare parent.
    dlg = None
    try:
        if data is not None:
            dlg = wx.ColourDialog(parent, data)
        else:
            dlg = wx.ColourDialog(parent)
    except Exception:
        return ""

    if dlg is None:
        return ""

    # Read the resulting colour AFTER ShowModal returns and BEFORE Destroy.
    result = ""
    try:
        modal_result = dlg.ShowModal()
    except Exception:
        modal_result = wx.ID_CANCEL

    if modal_result == wx.ID_OK:
        try:
            col = dlg.GetColourData().GetColour()
            result = "#%02x%02x%02x" % (col.Red(), col.Green(), col.Blue())
        except Exception:
            result = ""

    # Destroy AFTER we've extracted everything we need.
    try:
        dlg.Destroy()
    except Exception:
        pass

    return result


def ask_date(title="Choose Date"):
    parent = _safe_parent()
    try:
        dlg = wx.Dialog(parent, title=str(title))
        dp = wx.DatePickerCtrl(dlg)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(dp, 0, wx.ALL | wx.EXPAND, _scale(10))
        btns = dlg.CreateButtonSizer(wx.OK | wx.CANCEL)
        if btns:
            sizer.Add(btns, 0, wx.ALL | wx.EXPAND, _scale(5))
        dlg.SetSizerAndFit(sizer)
        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            return ""
        d = dp.GetValue()
        dlg.Destroy()
        return "%04d-%02d-%02d" % (d.GetYear(), d.GetMonth() + 1, d.GetDay())
    except Exception:
        return ""


# ==================================================================
# 27. WEBVIEW
# ==================================================================
def webview_available():
    return _HAS_WEBVIEW


def _call_after(fn):
    call_after(fn)


def webview(parent, url="", backend=None):
    if not _HAS_WEBVIEW:
        return None
    if not (isinstance(parent, wx.Window) and _is_alive(parent)):
        return None

    wv = None
    try:
        if backend is not None:
            b = str(backend).lower()
            const = None
            if b == 'edge':
                const = getattr(_wx_html2, 'WebViewBackendEdge', None)
            elif b == 'msie':
                const = getattr(_wx_html2, 'WebViewBackendIE', None)
            elif b == 'webkit':
                const = getattr(_wx_html2, 'WebViewBackendWebKit', None)
            if const is not None:
                wv = _wx_html2.WebView.New(parent, backend=const)
        if wv is None:
            wv = _wx_html2.WebView.New(parent)
    except Exception:
        return None

    if wv is None:
        return None

    _registry.register("webview", wv)
    if url:
        webview_load_url(wv, url)
    return wv


def webview_load_url(wv, url):
    if not (_is_alive(wv) and _HAS_WEBVIEW):
        return
    s = str(url)

    def _do(_wv=wv, _s=s):
        if not _is_alive(_wv):
            return
        try:
            _wv.LoadURL(_s)
        except Exception:
            _log.exception("webview load url failed")

    _call_after(_do)


def webview_load_html(wv, html, base_url=""):
    if not (_is_alive(wv) and _HAS_WEBVIEW):
        return
    s = str(html)
    b = str(base_url) if base_url else ""

    def _do(_wv=wv, _s=s, _b=b):
        if not _is_alive(_wv):
            return
        try:
            _wv.SetPage(_s, _b)
        except Exception:
            try:
                _wv.SetPage(_s, "")
            except Exception:
                pass

    _call_after(_do)


def webview_get_url(wv):
    try:
        return wv.GetCurrentURL() if _is_alive(wv) and _HAS_WEBVIEW else ""
    except RuntimeError:
        return ""


def webview_back(wv):
    if _is_alive(wv) and _HAS_WEBVIEW:
        def _do(_wv=wv):
            if _is_alive(_wv):
                try:
                    _wv.GoBack()
                except Exception:
                    pass
        _call_after(_do)


def webview_forward(wv):
    if _is_alive(wv) and _HAS_WEBVIEW:
        def _do(_wv=wv):
            if _is_alive(_wv):
                try:
                    _wv.GoForward()
                except Exception:
                    pass
        _call_after(_do)


def webview_reload(wv):
    if _is_alive(wv) and _HAS_WEBVIEW:
        def _do(_wv=wv):
            if _is_alive(_wv):
                try:
                    _wv.Reload()
                except Exception:
                    pass
        _call_after(_do)


def webview_stop(wv):
    if _is_alive(wv) and _HAS_WEBVIEW:
        def _do(_wv=wv):
            if _is_alive(_wv):
                try:
                    _wv.Stop()
                except Exception:
                    pass
        _call_after(_do)


def webview_can_go_back(wv):
    try:
        return bool(wv.CanGoBack()) if _is_alive(wv) and _HAS_WEBVIEW else False
    except RuntimeError:
        return False


def webview_can_go_forward(wv):
    try:
        return bool(wv.CanGoForward()) if _is_alive(wv) and _HAS_WEBVIEW else False
    except RuntimeError:
        return False


def webview_run_script(wv, script):
    if not (_is_alive(wv) and _HAS_WEBVIEW):
        return
    s = str(script)

    def _do(_wv=wv, _s=s):
        if not _is_alive(_wv):
            return
        try:
            _wv.RunScript(_s)
        except Exception:
            pass

    _call_after(_do)


def webview_run_script_async(wv, script, callback):
    if not (_is_alive(wv) and _HAS_WEBVIEW) or not callable(callback):
        return
    s = str(script)

    def _do(_wv=wv, _s=s, _cb=callback):
        if not _is_alive(_wv):
            _safe_callback(_cb, _wv, "")
            return
        res = ""
        try:
            r = _wv.RunScript(_s)
            if isinstance(r, str):
                res = r
        except Exception:
            res = ""
        _safe_callback(_cb, _wv, res)

    _call_after(_do)


def webview_set_zoom(wv, zoom):
    if _is_alive(wv) and _HAS_WEBVIEW:
        try:
            wv.SetZoom(float(zoom))
        except Exception:
            pass


def webview_get_zoom(wv):
    try:
        return float(wv.GetZoom()) if _is_alive(wv) and _HAS_WEBVIEW else 1.0
    except Exception:
        return 1.0


def webview_set_editable(wv, flag=True):
    if _is_alive(wv) and _HAS_WEBVIEW:
        _safe(wv.SetEditable, bool(flag))


def webview_is_editable(wv):
    try:
        return bool(wv.IsEditable()) if _is_alive(wv) and _HAS_WEBVIEW else False
    except RuntimeError:
        return False


def webview_position(wv, x, y):
    _set_position(wv, x, y)


def webview_size(wv, w, h):
    _set_size(wv, w, h)


def webview_show(wv):
    _show(wv)


def webview_hide(wv):
    _hide(wv)


def webview_destroy(wv):
    _destroy(wv)


def webview_is_visible(wv):
    return _is_visible(wv)


def webview_on_loaded(wv, callback):
    if not (_is_alive(wv) and _HAS_WEBVIEW and callable(callback)):
        return

    def handler(evt, _wv=wv, _cb=callback):
        if not _is_alive(_wv):
            return
        try:
            url = evt.GetURL()
        except Exception:
            url = ""
        _safe_callback(_cb, _wv, url)

    _safe(wv.Bind, _wx_html2.EVT_WEBVIEW_LOADED, handler)


def webview_on_title(wv, callback):
    if not (_is_alive(wv) and _HAS_WEBVIEW and callable(callback)):
        return

    def handler(evt, _wv=wv, _cb=callback):
        if not _is_alive(_wv):
            return
        try:
            title = evt.GetString()
        except Exception:
            title = ""
        try:
            _wv._reb_last_title = title
        except Exception:
            pass
        _safe_callback(_cb, _wv, title)

    _safe(wv.Bind, _wx_html2.EVT_WEBVIEW_TITLE_CHANGED, handler)


def webview_on_new_window(wv, callback):
    if not (_is_alive(wv) and _HAS_WEBVIEW and callable(callback)):
        return

    def handler(evt, _wv=wv, _cb=callback):
        if not _is_alive(_wv):
            return
        try:
            url = evt.GetURL()
            evt.Veto()
        except Exception:
            url = ""
        _safe_callback(_cb, _wv, url)

    _safe(wv.Bind, _wx_html2.EVT_WEBVIEW_NEWWINDOW, handler)


def webview_on_error(wv, callback):
    if not (_is_alive(wv) and _HAS_WEBVIEW and callable(callback)):
        return

    def handler(evt, _wv=wv, _cb=callback):
        if not _is_alive(_wv):
            return
        try:
            url = evt.GetURL()
            err = evt.GetString()
        except Exception:
            url, err = "", ""
        _safe_callback(_cb, _wv, url, err)

    _safe(wv.Bind, _wx_html2.EVT_WEBVIEW_ERROR, handler)


def webview_on_navigating(wv, callback):
    if not (_is_alive(wv) and _HAS_WEBVIEW and callable(callback)):
        return

    def handler(evt, _wv=wv, _cb=callback):
        if not _is_alive(_wv):
            return
        try:
            url = evt.GetURL()
        except Exception:
            url = ""
        try:
            allow = _cb(_wv, url)
        except Exception:
            allow = True
        if allow is False:
            evt.Veto()

    _safe(wv.Bind, _wx_html2.EVT_WEBVIEW_NAVIGATING, handler)


def webview_on_script_message(wv, callback):
    if not (_is_alive(wv) and _HAS_WEBVIEW and callable(callback)):
        return
    evt_type = getattr(_wx_html2, 'EVT_WEBVIEW_SCRIPT_MESSAGE_RECEIVED', None)
    if evt_type is None:
        return

    def handler(evt, _wv=wv, _cb=callback):
        if not _is_alive(_wv):
            return
        try:
            msg = evt.GetString()
        except Exception:
            msg = ""
        _safe_callback(_cb, _wv, msg)

    _safe(wv.Bind, evt_type, handler)


# ==================================================================
# 27b. WEBVIEW (extended)
# ==================================================================
def webview_print(wv):
    if _is_alive(wv) and _HAS_WEBVIEW:
        def _do(_wv=wv):
            if _is_alive(_wv):
                try:
                    _wv.Print()
                except Exception:
                    pass
        _call_after(_do)


def webview_find(wv, text, forward=True):
    if not (_is_alive(wv) and _HAS_WEBVIEW):
        return
    s = str(text).replace("'", "\\'")
    direction = "true" if forward else "false"
    script = "window.find('%s', false, %s, true);" % (s, direction)
    webview_run_script(wv, script)


def webview_clear_cache(wv):
    if _is_alive(wv) and _HAS_WEBVIEW:
        def _do(_wv=wv):
            if _is_alive(_wv):
                try:
                    _wv.ClearSelection()
                except Exception:
                    pass
        _call_after(_do)


def webview_get_title(wv):
    try:
        if _is_alive(wv) and _HAS_WEBVIEW:
            t = getattr(wv, '_reb_last_title', None)
            return t or ""
    except RuntimeError:
        pass
    return ""


def webview_get_status(wv):
    try:
        if _is_alive(wv) and _HAS_WEBVIEW:
            return getattr(wv, '_reb_last_status', "") or ""
    except RuntimeError:
        pass
    return ""


def webview_on_status(wv, callback):
    if not (_is_alive(wv) and _HAS_WEBVIEW and callable(callback)):
        return

    def h(evt, _wv=wv, _cb=callback):
        try:
            txt = evt.GetString()
        except Exception:
            txt = ""
        try:
            _wv._reb_last_status = txt
        except Exception:
            pass
        _safe_callback(_cb, _wv, txt)

    _safe(wv.Bind, _wx_html2.EVT_WEBVIEW_LOADED, h)


def webview_set_user_agent(wv, ua):
    if _is_alive(wv) and _HAS_WEBVIEW:
        try:
            wv.SetUserAgent(str(ua))
        except Exception:
            pass


# ==================================================================
# 28. DPI UTILITY
# ==================================================================
def dpi_scale():
    return _get_dpi_scale()


def scale(value):
    return _scale(value)


# ==================================================================
# 29. EDITOR (Scintilla — built-in Python lexer, liveness-guarded)
#
# Design notes:
#  * STC_LEX_PYTHON instead of STC_LEX_CONTAINER — no synchronous
#    STC_STYLENEEDED callbacks into Python. Eliminates reentrancy.
#  * Colors applied via per-index StyleSetForeground/StyleSetBackground.
#    NEVER StyleSetSpec, StyleClearAll, or SetEndStyled.
#  * Restyle via Colourise(0, -1) — safe, async-friendly, no callbacks.
#  * Every Scintilla access is guarded by _editor_is_alive().
#  * Color setters run SYNCHRONOUSLY and return True/False.
#  * User-supplied keywords are tracked in e._sc_extra_words because
#    Scintilla has no GetKeyWords method.
# ==================================================================
if stc is not None:
    _EDITOR_STYLE_COUNT = 33   # Python lexer defines styles 0..32

    _SC_P_DEFAULT      = getattr(stc, "STC_P_DEFAULT",      0)
    _SC_P_COMMENTLINE  = getattr(stc, "STC_P_COMMENTLINE",  1)
    _SC_P_NUMBER       = getattr(stc, "STC_P_NUMBER",       2)
    _SC_P_STRING       = getattr(stc, "STC_P_STRING",       3)
    _SC_P_CHARACTER    = getattr(stc, "STC_P_CHARACTER",    4)
    _SC_P_WORD         = getattr(stc, "STC_P_WORD",         5)
    _SC_P_TRIPLE       = getattr(stc, "STC_P_TRIPLE",       6)
    _SC_P_TRIPLEDOUBLE = getattr(stc, "STC_P_TRIPLEDOUBLE", 7)
    _SC_P_CLASSNAME    = getattr(stc, "STC_P_CLASSNAME",    8)
    _SC_P_DEFNAME      = getattr(stc, "STC_P_DEFNAME",      9)
    _SC_P_OPERATOR     = getattr(stc, "STC_P_OPERATOR",    10)
    _SC_P_IDENTIFIER   = getattr(stc, "STC_P_IDENTIFIER",  11)
    _SC_P_COMMENTBLOCK = getattr(stc, "STC_P_COMMENTBLOCK",12)
    _SC_P_STRINGEOL    = getattr(stc, "STC_P_STRINGEOL",   13)
    _SC_P_WORD2        = getattr(stc, "STC_P_WORD2",       14)
else:
    _EDITOR_STYLE_COUNT = 33
    _SC_P_DEFAULT = _SC_P_COMMENTLINE = _SC_P_NUMBER = _SC_P_STRING = 0
    _SC_P_CHARACTER = _SC_P_WORD = _SC_P_TRIPLE = _SC_P_TRIPLEDOUBLE = 0
    _SC_P_CLASSNAME = _SC_P_DEFNAME = _SC_P_OPERATOR = _SC_P_IDENTIFIER = 0
    _SC_P_COMMENTBLOCK = _SC_P_STRINGEOL = _SC_P_WORD2 = 0


def _editor_is_alive(e):
    """
    Return True iff the Scintilla object still has a live C++ peer.

    A Python wrapper for a destroyed widget still passes isinstance() but
    fails any C++ call with RuntimeError. Both calls below touch the C++
    vtable — if either raises, the peer is gone.
    """
    if stc is None:
        return False
    if not isinstance(e, stc.StyledTextCtrl):
        return False
    try:
        e.IsShown()
        e.GetParent()
        return True
    except RuntimeError:
        return False
    except Exception:
        return False


# PyLua keywords + Scintilla Python lexer keyword sets
_PYLUA_KEYWORDS = [
    "if", "then", "elseif", "else", "end",
    "while", "do", "for", "in", "break", "continue",
    "return", "def", "class", "extends", "super",
    "switch", "case", "default",
    "try", "catch", "finally", "raise",
    "import", "from", "as",
    "and", "or", "not", "is", "lambda",
]
_PYLUA_CONSTANTS = ["true", "false", "null"]
_PYLUA_EXTRA_KEYWORDS = ("then elseif end do def class extends super "
                         "switch case default try catch finally raise "
                         "import from as is lambda step include type new")

# BASIC dialect (uppercase) keywords — registered so the Scintilla Python
# lexer highlights them exactly like the lowercase PyLua originals.
_PYLUA_BASIC_KEYWORDS = [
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
]
_PYLUA_BASIC_CONSTANTS = ["TRUE", "FALSE", "NULL", "NOTHING"]

# Built-in functions (lowercase)
_PYLUA_BUILTINS = [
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

# Built-in functions (uppercase BASIC dialect)
_REB_HELPER = None
_REB_HELPER_TRIED = False


def _reb_words():
    """(keywords, builtins) from reb_idehelper, or (None, None)."""
    global _REB_HELPER, _REB_HELPER_TRIED
    if not _REB_HELPER_TRIED:
        _REB_HELPER_TRIED = True
        try:
            import reb_idehelper as _helper
            _REB_HELPER = _helper
        except Exception:
            _REB_HELPER = None
    if _REB_HELPER is None:
        return None, None
    # read through the module-level ref: the local '_helper' only
    # exists on the first call, so editors created later lost all
    # keyword highlighting (NameError swallowed by editor's
    # except-pass and SetKeyWords never ran)
    return _REB_HELPER.get_rebol_keywords(), _REB_HELPER.get_rebol_builtins()


def _editor_is_reb(e):
    return bool(getattr(e, "_sc_reb_mode", False))


def _editor_start_styling(e, start):
    # wxPython >= 4.2 removed the style-mask parameter from
    # StartStyling(); older builds require it. Remember per editor
    # which form works.
    if getattr(e, "_sc_ss_one_arg", False):
        e.StartStyling(start)
        return
    try:
        e.StartStyling(start, 0xFF)
    except TypeError:
        e._sc_ss_one_arg = True
        e.StartStyling(start)


def _editor_reb_style(e, evt):
    """Container-lexer styling for reb mode (SCN_STYLENEEDED)."""
    if getattr(e, "_sc_reb_style_dead", False):
        return
    try:
        end = evt.GetPosition()
        start = e.GetEndStyled()
        if start < 0:
            start = 0
        if start > end:
            start = end
        # EndStyled can sit mid-token; restart at the line boundary
        start = e.PositionFromLine(e.LineFromPosition(start))
        text = e.GetTextRange(start, end)
        if not text:
            return
        styles = _REB_HELPER.tokenize_reb(text)
        _editor_start_styling(e, start)
        i = 0
        n = len(styles)
        while i < n:
            s = styles[i]
            j = i + 1
            while j < n and styles[j] == s:
                j += 1
            e.SetStyling(j - i, int(s))
            i = j
    except RuntimeError:
        raise
    except Exception:
        # degrade once, quietly: retrying per keystroke only spams
        # the console; the Python lexer keyword sets are still loaded
        _log.exception(
            "reb styling failed; this editor falls back to the Python lexer")
        e._sc_reb_style_dead = True
        try:
            e.SetLexer(stc.STC_LEX_PYTHON)
            e.Colourise(0, -1)
        except Exception:
            pass


def _rebuild_keyword_sets(e):
    """Rebuild Scintilla keyword sets 0 and 1 (optionally + reb words)."""
    if not _editor_is_alive(e):
        return
    reb_kw, reb_bi = (_reb_words() if _editor_is_reb(e) else (None, None))
    kw0 = (" ".join(_PYLUA_KEYWORDS) + " " + _PYLUA_EXTRA_KEYWORDS
           + " " + " ".join(_PYLUA_BASIC_KEYWORDS)).strip()
    if reb_kw:
        kw0 = (kw0 + " " + reb_kw).strip()
    base = (" ".join(_PYLUA_CONSTANTS) + " "
            + " ".join(_PYLUA_BASIC_CONSTANTS) + " "
            + " ".join(_PYLUA_BUILTINS) + " "
            + " ".join(_PYLUA_BASIC_BUILTINS))
    if reb_bi:
        base = (base + " " + reb_bi).strip()
    extra = getattr(e, "_sc_extra_words", None)
    if extra:
        base = (base + " " + " ".join(sorted(extra))).strip()
    try:
        e.SetKeyWords(0, kw0)
        e.SetKeyWords(1, base)
        e.Colourise(0, -1)
    except RuntimeError:
        pass


_PYLUA_BASIC_BUILTINS = [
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
]


def _sc_theme(theme):
    """Return the palette dict for a theme name."""
    t = str(theme).lower()
    if t == "dark":
        return {
            "bg": "#1e1e1e", "fg": "#d4d4d4",
            "keyword": "#569cd6", "constant": "#c586c0",
            "string": "#ce9178", "comment": "#6a9955",
            "number": "#b5cea8", "operator": "#d4d4d4",
            "defname": "#dcdcaa", "classname": "#4ec9b0",
            "line_fg": "#858585", "line_bg": "#1e1e1e",
            "caret": "#ffffff", "sel_bg": "#264f78", "sel_fg": "#ffffff",
            "margin_bg": "#1e1e1e",
        }
    if t == "monokai":
        return {
            "bg": "#272822", "fg": "#f8f8f2",
            "keyword": "#f92672", "constant": "#ae81ff",
            "string": "#e6db74", "comment": "#75715e",
            "number": "#ae81ff", "operator": "#f92672",
            "defname": "#a6e22e", "classname": "#66d9ef",
            "line_fg": "#90908a", "line_bg": "#272822",
            "caret": "#f8f8f2", "sel_bg": "#49483e", "sel_fg": "#f8f8f2",
            "margin_bg": "#272822",
        }
    if t == "qbasic":
        return {
            "bg": "#0000aa", "fg": "#ffffff",
            "keyword": "#ffff00", "constant": "#ff00ff",
            "string": "#00ffff", "comment": "#00ff00",
            "number": "#ff00ff", "operator": "#ffffff",
            "defname": "#ffffff", "classname": "#00ffff",
            "line_fg": "#ffffff", "line_bg": "#000078",
            "caret": "#ffffff", "sel_bg": "#0000ff", "sel_fg": "#ffffff",
            "margin_bg": "#000078",
        }
    return {
        "bg": "#ffffff", "fg": "#000000",
        "keyword": "#0000ff", "constant": "#af00db",
        "string": "#a31515", "comment": "#008000",
        "number": "#098658", "operator": "#000000",
        "defname": "#795e26", "classname": "#267f99",
        "line_fg": "#2b91af", "line_bg": "#f0f0f0",
        "caret": "#000000", "sel_bg": "#cce5ff", "sel_fg": "#000000",
        "margin_bg": "#f0f0f0",
    }


def _editor_apply_palette(e, pal):
    """
    Apply colours via per-index StyleSetForeground / StyleSetBackground.
    Never calls StyleSetSpec, StyleClearAll, or SetEndStyled.
    """
    if not _editor_is_alive(e):
        return
    fg = _to_wx_color(pal["fg"])
    bg = _to_wx_color(pal["bg"])

    try:
        e.StyleSetForeground(stc.STC_STYLE_DEFAULT, fg)
        e.StyleSetBackground(stc.STC_STYLE_DEFAULT, bg)
        e.StyleSetForeground(stc.STC_STYLE_LINENUMBER, _to_wx_color(pal["line_fg"]))
        e.StyleSetBackground(stc.STC_STYLE_LINENUMBER, _to_wx_color(pal["line_bg"]))
        for s in range(_EDITOR_STYLE_COUNT):
            try:
                e.StyleSetForeground(s, fg)
                e.StyleSetBackground(s, bg)
            except RuntimeError:
                return
            except Exception:
                pass

        # Syntax-specific overlays
        e.StyleSetForeground(_SC_P_WORD,        _to_wx_color(pal["keyword"]))
        e.StyleSetBold(_SC_P_WORD, True)
        e.StyleSetForeground(_SC_P_WORD2,       _to_wx_color(pal["constant"]))
        e.StyleSetForeground(_SC_P_DEFNAME,     _to_wx_color(pal["defname"]))
        e.StyleSetBold(_SC_P_DEFNAME, True)
        e.StyleSetForeground(_SC_P_CLASSNAME,   _to_wx_color(pal["classname"]))
        e.StyleSetForeground(_SC_P_IDENTIFIER,  fg)
        e.StyleSetForeground(_SC_P_OPERATOR,    _to_wx_color(pal["operator"]))
        e.StyleSetBold(_SC_P_OPERATOR, True)
        e.StyleSetForeground(_SC_P_COMMENTLINE, _to_wx_color(pal["comment"]))
        e.StyleSetItalic(_SC_P_COMMENTLINE, True)
        e.StyleSetForeground(_SC_P_COMMENTBLOCK,_to_wx_color(pal["comment"]))
        e.StyleSetItalic(_SC_P_COMMENTBLOCK, True)
        e.StyleSetForeground(_SC_P_NUMBER,      _to_wx_color(pal["number"]))
        e.StyleSetForeground(_SC_P_STRING,      _to_wx_color(pal["string"]))
        e.StyleSetForeground(_SC_P_CHARACTER,   _to_wx_color(pal["string"]))
        e.StyleSetForeground(_SC_P_TRIPLE,      _to_wx_color(pal["string"]))
        e.StyleSetForeground(_SC_P_TRIPLEDOUBLE,_to_wx_color(pal["string"]))
        e.StyleSetForeground(_SC_P_STRINGEOL,   _to_wx_color(pal["string"]))
    except RuntimeError:
        return
    except Exception:
        _log.exception("editor palette apply failed")


def _editor_apply_theme_palette(e):
    """
    Compose theme + per-editor overrides, apply colours, then trigger the
    built-in lexer to restyle via Colourise(0, -1).
    """
    if not _editor_is_alive(e):
        return
    pal = _sc_theme(getattr(e, "_sc_theme", "light"))
    overrides = getattr(e, "_sc_palette", None) or {}
    if overrides.get("fg"):
        pal["fg"] = overrides["fg"]
    if overrides.get("bg"):
        pal["bg"] = overrides["bg"]
        pal["line_bg"] = overrides["bg"]
        pal["margin_bg"] = overrides["bg"]

    _editor_apply_palette(e, pal)

    try:
        e.SetBackgroundColour(_to_wx_color(pal["bg"]))
        e.SetForegroundColour(_to_wx_color(pal["fg"]))
        e.SetCaretForeground(_to_wx_color(pal["caret"]))
        e.SetSelBackground(True, _to_wx_color(pal["sel_bg"]))
        e.SetSelForeground(True, _to_wx_color(pal["sel_fg"]))
        marg = _to_wx_color(pal.get("margin_bg", pal["bg"]))
        e.SetMarginBackground(0, marg)
        e.SetMarginBackground(1, marg)
        e.SetMarginBackground(2, marg)
    except RuntimeError:
        return
    except Exception:
        pass

    try:
        e.Colourise(0, -1)
    except RuntimeError:
        return
    except Exception:
        _log.exception("editor colourise failed")


def _editor_apply_font_inline(e, face, size):
    """Apply font via per-index StyleSetFont. No StyleClearAll."""
    if not _editor_is_alive(e):
        return
    try:
        font = wx.Font(_scale(_safe_int(size, 12)), wx.FONTFAMILY_MODERN,
                       wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL,
                       faceName=str(face))
        e.StyleSetFont(stc.STC_STYLE_DEFAULT, font)
        e.StyleSetFont(stc.STC_STYLE_LINENUMBER, font)
        for s in range(_EDITOR_STYLE_COUNT):
            try:
                e.StyleSetFont(s, font)
            except RuntimeError:
                return
            except Exception:
                pass
        e.StyleSetBold(_SC_P_WORD, True)
        e.StyleSetBold(_SC_P_DEFNAME, True)
        e.StyleSetBold(_SC_P_OPERATOR, True)
        e.StyleSetItalic(_SC_P_COMMENTLINE, True)
        e.StyleSetItalic(_SC_P_COMMENTBLOCK, True)
        e.Colourise(0, -1)
    except RuntimeError:
        return
    except Exception:
        _log.exception("editor font apply failed")


def editor(parent, text="", theme="light", language="pylua",
           face="Courier New", size=12):
    if stc is None:
        return textarea(parent, "editor", text)

    e = stc.StyledTextCtrl(parent, style=wx.BORDER_NONE)

    # Built-in Python lexer (no custom callbacks, no reentrancy)
    e.SetLexer(stc.STC_LEX_PYTHON)
    kw0 = (" ".join(_PYLUA_KEYWORDS) + " " + _PYLUA_EXTRA_KEYWORDS
           + " " + " ".join(_PYLUA_BASIC_KEYWORDS)).strip()
    kw1 = (" ".join(_PYLUA_CONSTANTS) + " "
           + " ".join(_PYLUA_BASIC_CONSTANTS) + " "
           + " ".join(_PYLUA_BUILTINS) + " "
           + " ".join(_PYLUA_BASIC_BUILTINS)).strip()
    try:
        if str(language).lower() in ("reb", "rebol", "red"):
            e._sc_reb_mode = True
            reb_kw, reb_bi = _reb_words()
            if reb_kw:
                kw0 = (kw0 + " " + reb_kw).strip()
            if reb_bi:
                kw1 = (kw1 + " " + reb_bi).strip()
        e.SetKeyWords(0, kw0)
        e.SetKeyWords(1, kw1)
    except Exception:
        pass

    if getattr(e, "_sc_reb_mode", False) \
            and stc is not None \
            and _REB_HELPER is not None \
            and hasattr(_REB_HELPER, "tokenize_reb"):
        # real reb syntax: the Python lexer knows nothing about 
        # ';' comments, '{...}' brace strings or 1280x820 pairs, so
        # reb mode is styled by our own tokenizer via the container
        # lexer (style bytes reuse the themed STC_P_* indices)
        # Bind() needs the EVT_STC_* PyEventBinder; the wxEVT_STC_*
        # name is a raw event-type int on some wx builds and its
        # Bind raised AssertionError (the editor call then failed)
        style_evt = getattr(stc, "EVT_STC_STYLENEEDED", None)
        if style_evt is not None:
            try:
                e.SetLexer(stc.STC_LEX_CONTAINER)
                e.Bind(style_evt,
                       lambda evt, _e=e: _editor_reb_style(_e, evt))
            except Exception:
                # no container styling possible: fall back to the
                # Python lexer, whose keyword sets were already loaded
                e.SetLexer(stc.STC_LEX_PYTHON)
                _log.exception("reb container lexer unavailable")

    # Track extra keywords ourselves — Scintilla has no GetKeyWords.
    e._sc_extra_words = set()

    e.SetCodePage(stc.STC_CP_UTF8)
    e.SetEOLMode(stc.STC_EOL_LF)
    e.SetWrapMode(stc.STC_WRAP_NONE)
    e.SetTabWidth(4)
    e.SetIndent(4)
    e.SetUseTabs(False)
    e.SetTabIndents(True)
    e.SetBackSpaceUnIndents(True)

    # Margin 0 — line numbers
    e.SetMarginType(0, stc.STC_MARGIN_NUMBER)
    e.SetMarginWidth(0, e.TextWidth(stc.STC_STYLE_LINENUMBER, "99999") + 30)

    # Margin 1 — code folding
    e.SetMarginType(1, stc.STC_MARGIN_SYMBOL)
    e.SetMarginMask(1, stc.STC_MASK_FOLDERS)
    e.SetMarginSensitive(1, True)
    e.SetMarginWidth(1, 16)
    e.SetProperty("fold", "1")

    try:
        e.MarkerDefine(stc.STC_MARKNUM_FOLDER,        stc.STC_MARK_BOXPLUS,
                       wx.Colour(0x80, 0x80, 0x80), wx.Colour(0xC0, 0xC0, 0xC0))
        e.MarkerDefine(stc.STC_MARKNUM_FOLDEROPEN,    stc.STC_MARK_BOXMINUS,
                       wx.Colour(0x80, 0x80, 0x80), wx.Colour(0xC0, 0xC0, 0xC0))
        e.MarkerDefine(stc.STC_MARKNUM_FOLDERSUB,     stc.STC_MARK_VLINE,
                       wx.Colour(0x80, 0x80, 0x80), wx.Colour(0xC0, 0xC0, 0xC0))
        e.MarkerDefine(stc.STC_MARKNUM_FOLDERTAIL,    stc.STC_MARK_LCORNER,
                       wx.Colour(0x80, 0x80, 0x80), wx.Colour(0xC0, 0xC0, 0xC0))
        e.MarkerDefine(stc.STC_MARKNUM_FOLDEREND,     stc.STC_MARK_BOXPLUSCONNECTED,
                       wx.Colour(0x80, 0x80, 0x80), wx.Colour(0xC0, 0xC0, 0xC0))
        e.MarkerDefine(stc.STC_MARKNUM_FOLDEROPENMID, stc.STC_MARK_BOXMINUSCONNECTED,
                       wx.Colour(0x80, 0x80, 0x80), wx.Colour(0xC0, 0xC0, 0xC0))
        e.MarkerDefine(stc.STC_MARKNUM_FOLDERMIDTAIL, stc.STC_MARK_TCORNER,
                       wx.Colour(0x80, 0x80, 0x80), wx.Colour(0xC0, 0xC0, 0xC0))
    except Exception:
        pass

    e.AutoCompSetAutoHide(True)
    e.AutoCompSetIgnoreCase(True)
    e.AutoCompSetCancelAtStart(True)
    e.AutoCompSetSeparator(ord(' '))
    e.SetCaretWidth(2)
    e.SetCaretPeriod(500)

    _editor_apply_theme_palette(e)
    _editor_apply_font_inline(e, face, size)
    # Folding: Python lexer does not emit fold levels — compute our own.
    _editor_compute_fold_levels(e)
    _editor_bind_folding(e)

    if text:
        e.SetText(str(text))
        try:
            e.Colourise(0, -1)
        except Exception:
            pass

    _registry.register("editor", e)
    return e


# ------------------------------------------------------------------
# 29b. EDITOR public API — liveness-guarded, synchronous
# ------------------------------------------------------------------
def editor_set_text(e, text):
    if not _editor_is_alive(e):
        return
    e.SetText(str(text))
    try:
        e.Colourise(0, -1)
    except Exception:
        pass
    _rebuild_keyword_set(e)


def editor_get_text(e):
    if not _editor_is_alive(e):
        return ""
    try:
        return e.GetText()
    except RuntimeError:
        return ""


def editor_set_theme(e, theme):
    if not _editor_is_alive(e):
        return
    e._sc_theme = str(theme).lower()
    _editor_apply_theme_palette(e)


def editor_set_font(e, face, size=12):
    if not _editor_is_alive(e):
        return
    _editor_apply_font_inline(e, face, size)


def editor_set_fgcolor(e, color_hex):
    """
    Synchronous foreground override.

    Returns True on success, False if the editor is gone or the colour
    is invalid. Runs synchronously — deferred CallAfter callbacks are
    the root cause of the 'silent crash' seen when the target editor
    is destroyed between the call and the callback firing.
    """
    if stc is None:
        return False
    if not _editor_is_alive(e):
        return False
    c = _to_wx_color(color_hex)
    if c is None:
        return False

    if not hasattr(e, "_sc_palette"):
        e._sc_palette = {}
    e._sc_palette["fg"] = color_hex

    try:
        e.StyleSetForeground(stc.STC_STYLE_DEFAULT, c)
        e.StyleSetForeground(stc.STC_STYLE_LINENUMBER, c)
        for s in range(_EDITOR_STYLE_COUNT):
            try:
                e.StyleSetForeground(s, c)
            except RuntimeError:
                return False
            except Exception:
                pass
        e.SetCaretForeground(c)
        _editor_apply_theme_palette(e)
        return True
    except RuntimeError:
        return False
    except Exception:
        _log.exception("editor_set_fgcolor failed")
        return False


def editor_set_bgcolor(e, color_hex):
    """
    Synchronous background override.

    Returns True on success, False if the editor is gone or the colour
    is invalid. See editor_set_fgcolor for rationale.
    """
    if stc is None:
        return False
    if not _editor_is_alive(e):
        return False
    c = _to_wx_color(color_hex)
    if c is None:
        return False

    if not hasattr(e, "_sc_palette"):
        e._sc_palette = {}
    e._sc_palette["bg"] = color_hex

    try:
        e.StyleSetBackground(stc.STC_STYLE_DEFAULT, c)
        e.StyleSetBackground(stc.STC_STYLE_LINENUMBER, c)
        for s in range(_EDITOR_STYLE_COUNT):
            try:
                e.StyleSetBackground(s, c)
            except RuntimeError:
                return False
            except Exception:
                pass
        e.SetBackgroundColour(c)
        e.SetMarginBackground(0, c)
        e.SetMarginBackground(1, c)
        e.SetMarginBackground(2, c)
        _editor_apply_theme_palette(e)
        return True
    except RuntimeError:
        return False
    except Exception:
        _log.exception("editor_set_bgcolor failed")
        return False


def editor_reset_colors(e):
    if not _editor_is_alive(e):
        return
    e._sc_palette = {}
    _editor_apply_theme_palette(e)


def editor_get_fgcolor(e):
    if not _editor_is_alive(e):
        return ""
    try:
        overrides = getattr(e, "_sc_palette", None) or {}
        if overrides.get("fg"):
            return overrides["fg"]
        c = e.StyleGetForeground(stc.STC_STYLE_DEFAULT)
        return "#%02x%02x%02x" % (c.Red(), c.Green(), c.Blue())
    except (RuntimeError, AttributeError):
        return ""


def editor_get_bgcolor(e):
    if not _editor_is_alive(e):
        return ""
    try:
        overrides = getattr(e, "_sc_palette", None) or {}
        if overrides.get("bg"):
            return overrides["bg"]
        c = e.StyleGetBackground(stc.STC_STYLE_DEFAULT)
        return "#%02x%02x%02x" % (c.Red(), c.Green(), c.Blue())
    except (RuntimeError, AttributeError):
        return ""


def editor_goto_line(e, n):
    if not _editor_is_alive(e):
        return
    try:
        n = int(n)
        e.GotoLine(n - 1)
        e.EnsureVisible(n - 1)
        e.SetFocus()
    except (RuntimeError, ValueError, TypeError):
        pass


def editor_get_cursor(e):
    if not _editor_is_alive(e):
        return "1:1"
    try:
        pos = e.GetCurrentPos()
        line = e.LineFromPosition(pos) + 1
        col = e.GetColumn(pos) + 1
        return "%d:%d" % (line, col)
    except RuntimeError:
        return "1:1"


def editor_get_line_count(e):
    if not _editor_is_alive(e):
        return 0
    try:
        return e.GetLineCount()
    except RuntimeError:
        return 0


def editor_get_line(e, n):
    if not _editor_is_alive(e):
        return ""
    try:
        n = int(n)
        if 1 <= n <= e.GetLineCount():
            return e.GetLine(n - 1).rstrip("\r\n")
    except (RuntimeError, ValueError, TypeError):
        pass
    return ""


def editor_find(e, needle):
    if not _editor_is_alive(e):
        return ""
    needle = str(needle)
    if not needle:
        return ""
    try:
        e.SetTargetStart(e.GetCurrentPos())
        e.SetTargetEnd(e.GetTextLength())
        e.SetSearchFlags(0)
        pos = e.SearchInTarget(needle)
        if pos == -1:
            e.SetTargetStart(0)
            e.SetTargetEnd(e.GetCurrentPos())
            pos = e.SearchInTarget(needle)
        if pos != -1:
            e.SetSelection(pos, pos + len(needle))
            e.EnsureCaretVisible()
            return str(pos)
    except RuntimeError:
        pass
    return ""


def editor_replace_all(e, needle, repl):
    if not _editor_is_alive(e):
        return 0
    needle = str(needle)
    repl = str(repl)
    if not needle:
        return 0
    count = 0
    try:
        e.SetTargetStart(0)
        e.SetTargetEnd(e.GetTextLength())
        e.SetSearchFlags(0)
        pos = e.SearchInTarget(needle)
        while pos != -1:
            e.ReplaceTarget(repl)
            count += 1
            e.SetTargetStart(e.GetTargetEnd())
            e.SetTargetEnd(e.GetTextLength())
            pos = e.SearchInTarget(needle)
        e.Colourise(0, -1)
    except RuntimeError:
        pass
    return count


def editor_count_matches(e, needle):
    if not _editor_is_alive(e):
        return 0
    needle = str(needle)
    if not needle:
        return 0
    try:
        return e.GetText().count(needle)
    except RuntimeError:
        return 0


def editor_set_wrap(e, flag):
    if not _editor_is_alive(e):
        return
    try:
        e.SetWrapMode(stc.STC_WRAP_WORD if bool(flag) else stc.STC_WRAP_NONE)
    except RuntimeError:
        pass


def editor_set_zoom(e, zoom):
    if not _editor_is_alive(e):
        return
    try:
        e.SetZoom(int(zoom))
        e.Refresh()
    except (RuntimeError, ValueError, TypeError):
        pass


def editor_get_zoom(e):
    if not _editor_is_alive(e):
        return 0
    try:
        return e.GetZoom()
    except RuntimeError:
        return 0


def editor_set_readonly(e, flag):
    if not _editor_is_alive(e):
        return
    try:
        e.SetReadOnly(bool(flag))
    except RuntimeError:
        pass


def editor_set_line_numbers(e, flag):
    if not _editor_is_alive(e):
        return
    try:
        if bool(flag):
            e.SetMarginType(0, stc.STC_MARGIN_NUMBER)
            e.SetMarginWidth(0, e.TextWidth(stc.STC_STYLE_LINENUMBER, "99999") + 30)
        else:
            e.SetMarginWidth(0, 0)
    except RuntimeError:
        pass


def editor_set_autocomplete(e, flag):
    if not _editor_is_alive(e):
        return
    try:
        if bool(flag):
            e.AutoCompSetAutoHide(True)
            e.AutoCompSetIgnoreCase(True)
        else:
            e.AutoCompCancel()
    except RuntimeError:
        pass



_IMPORT_RE = re.compile(
    r"""
    ^\s*
    (?:
        (?:IMPORT|IMPORTS)\s+([A-Za-z_][A-Za-z0-9_.]*)(?:\s+AS\s+([A-Za-z_][A-Za-z0-9_]*))?
        |
        FROM\s+([A-Za-z_][A-Za-z0-9_.]*)\s+IMPORT\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+AS\s+([A-Za-z_][A-Za-z0-9_]*))?
    )
    """,
    re.IGNORECASE | re.MULTILINE | re.VERBOSE
)

def _get_import_names(text):
    """Extract all names used in code from import statements."""
    names = set()
    for m in _IMPORT_RE.finditer(text):
        # 'import X as Y' -> use Y; 'import X' -> use root of X
        if m.group(2): names.add(m.group(2))
        elif m.group(1): names.add(m.group(1).split('.')[0])
        # 'from X import Y as Z' -> use Z; 'from X import Y' -> use Y
        if m.group(5): names.add(m.group(5))
        elif m.group(4): names.add(m.group(4))
    return names

def _rebuild_keyword_set(e):
    """Rebuild keyword set 1 from constants + tracked user words."""
    if not _editor_is_alive(e):
        return
    extra = getattr(e, "_sc_extra_words", None)
    base = (" ".join(_PYLUA_CONSTANTS) + " "
            + " ".join(_PYLUA_BASIC_CONSTANTS) + " "
            + " ".join(_PYLUA_BUILTINS) + " "
            + " ".join(_PYLUA_BASIC_BUILTINS))
    if _editor_is_reb(e):
        reb_kw, reb_bi = _reb_words()
        if reb_bi:
            base = (base + " " + reb_bi).strip()
    if extra:
        base = (base + " " + " ".join(sorted(extra))).strip()
    try:
        e.SetKeyWords(1, base)
        e.Colourise(0, -1)
    except RuntimeError:
        pass


def editor_add_words(e, words):
    """Add custom words to the editor's keyword set 1."""
    if not _editor_is_alive(e):
        return
    if not isinstance(words, (list, tuple, set)):
        words = [words]

    if not hasattr(e, "_sc_extra_words"):
        e._sc_extra_words = set()
    for w in words:
        if w:
            e._sc_extra_words.add(str(w))

    _rebuild_keyword_set(e)


def editor_set_keywords(e, keywords):
    """Replace the custom keywords entirely."""
    if not _editor_is_alive(e):
        return
    if not isinstance(keywords, (list, tuple, set)):
        keywords = [keywords]
    e._sc_extra_words = set(str(k) for k in keywords if k)
    _rebuild_keyword_set(e)


def editor_get_keywords(e):
    """Return the custom keywords tracked for this editor."""
    if not _editor_is_alive(e):
        return ""
    extra = getattr(e, "_sc_extra_words", None)
    if extra:
        return " ".join(sorted(extra))
    return ""


def editor_show_autocomplete(e):
    if not _editor_is_alive(e):
        return
    try:
        base = (" ".join(_PYLUA_KEYWORDS) + " " + _PYLUA_EXTRA_KEYWORDS
                + " " + " ".join(_PYLUA_BASIC_KEYWORDS)
                + " " + " ".join(_PYLUA_BUILTINS)
                + " " + " ".join(_PYLUA_BASIC_BUILTINS))
        extra = getattr(e, "_sc_extra_words", None)
        if extra:
            base = (base + " " + " ".join(sorted(extra))).strip()
        e.AutoCompShow(0, base)
    except RuntimeError:
        pass

def _editor_compute_fold_levels(e):
    """
    Derive Python-style fold levels from indentation and reapply to the
    Scintilla document via SetFoldLevel().

    Scintilla fold level bits:
       SC_FOLDLEVELBASE     0x0400 (levels >= this are foldable)
       SC_FOLDLEVELHEADERFLAG 0x2000 (set on lines that own a fold)
       SC_FOLDLEVELWHITEFLAG  0x1000 (blank lines - never foldable)
    """
    if not _editor_is_alive(e):
        return
    try:
        n_lines = e.GetLineCount()
        if n_lines == 0:
            return

        # Pull all line texts + their indents in one pass (fast).
        texts = []
        indents = []
        for ln in range(n_lines):
            txt = e.GetLine(ln).rstrip("\r\n")
            texts.append(txt)
            stripped = txt.lstrip()
            if not stripped:
                indents.append(-1)          # blank line marker
            else:
                indents.append(len(txt) - len(stripped))

        BASE     = stc.STC_FOLDLEVELBASE
        HEADER   = stc.STC_FOLDLEVELHEADERFLAG
        WHITE    = stc.STC_FOLDLEVELWHITEFLAG

        # Two-pass: (a) assign provisional levels, (b) flag headers where
        # the *next* non-blank line is more indented.
        levels = [BASE] * n_lines
        for i in range(n_lines):
            ind = indents[i]
            if ind < 0:
                levels[i] = BASE | WHITE
            else:
                levels[i] = BASE + max(0, ind // e.GetIndent())

        for i in range(n_lines - 1):
            if indents[i] < 0:
                continue
            # Find next non-blank line
            j = i + 1
            while j < n_lines and indents[j] < 0:
                j += 1
            if j >= n_lines:
                continue
            if indents[j] > indents[i]:
                levels[i] |= HEADER

        # Apply — this is the only call that touches the C++ peer per line.
        e.Freeze()
        try:
            for ln in range(n_lines):
                e.SetFoldLevel(ln, levels[ln])
        finally:
            e.Thaw()

        # Force Scintilla to redraw the fold margin.
        e.Refresh()
        try:
            e.Update()
        except RuntimeError:
            pass
    except RuntimeError:
        return
    except Exception:
        _log.exception("editor fold-level computation failed")

def _editor_bind_folding(e):
    """Bind margin-click toggling + automatic fold-level refresh."""
    if not _editor_is_alive(e):
        return

    # --- margin 1 click toggles the fold on that line ---
    def on_margin_click(evt, _e=e):
        if not _editor_is_alive(_e):
            return
        try:
            if evt.GetMargin() == 1:
                line = _e.LineFromPosition(evt.GetPosition())
                _e.ToggleFold(line)
        except RuntimeError:
            pass
        evt.Skip()

    e.Bind(stc.EVT_STC_MARGINCLICK, on_margin_click)

    # --- debounced recompute after text changes ---
    def on_modified(evt, _e=e):
        if not _editor_is_alive(_e):
            return
        try:
            mt = evt.GetModificationType()
            text_bits = (getattr(stc, 'STC_MOD_INSERTTEXT', 0) |
                         getattr(stc, 'STC_MOD_DELETETEXT', 0))
            if mt & text_bits:
                _e._sc_fold_dirty = True
                # Debounce: cancel any pending timer, schedule new one.
                t = getattr(_e, '_sc_fold_timer', None)
                if t is not None:
                    try: t.Stop()
                    except RuntimeError: pass
                timer = wx.Timer(_e)
                _e._sc_fold_timer = timer
                def tick(tev, _ee=_e, _t=timer):
                    try: _t.Stop()
                    except RuntimeError: pass
                    if _editor_is_alive(_ee) and getattr(_ee, '_sc_fold_dirty', False):
                        _ee._sc_fold_dirty = False
                        _editor_compute_fold_levels(_ee)
                _e.Bind(wx.EVT_TIMER, tick, timer)
                timer.Start(150, wx.TIMER_ONE_SHOT)
        except RuntimeError:
            pass

    e.Bind(stc.EVT_STC_MODIFIED, on_modified)

def editor_fold_all(e):
    if not _editor_is_alive(e): return
    try: e.FoldAll(True)
    except RuntimeError: pass


def editor_unfold_all(e):
    if not _editor_is_alive(e): return
    try: e.FoldAll(False)
    except RuntimeError: pass


def editor_toggle_fold(e, line):
    if not _editor_is_alive(e): return
    try: e.ToggleFold(int(line) - 1)
    except (RuntimeError, ValueError, TypeError): pass


def editor_set_breakpoint(e, line):
    if not _editor_is_alive(e): return
    try:
        e.MarkerAdd(int(line) - 1, 0)
        e.SetMarginWidth(2, 16)
    except (RuntimeError, ValueError, TypeError):
        pass


def editor_clear_breakpoints(e):
    if not _editor_is_alive(e): return
    try:
        e.MarkerDeleteAll(0)
        e.SetMarginWidth(2, 0)
    except RuntimeError:
        pass


def editor_set_bookmark(e, line):
    if not _editor_is_alive(e): return
    try:
        e.MarkerAdd(int(line) - 1, 2)
        e.SetMarginWidth(2, 16)
    except (RuntimeError, ValueError, TypeError):
        pass


def editor_clear_bookmarks(e):
    if not _editor_is_alive(e): return
    try:
        e.MarkerDeleteAll(2)
        e.SetMarginWidth(2, 0)
    except RuntimeError:
        pass


def editor_get_modified(e):
    if not _editor_is_alive(e):
        return False
    try:
        return bool(e.GetModify())
    except RuntimeError:
        return False


def editor_set_modified(e, flag):
    if not _editor_is_alive(e):
        return
    try:
        if bool(flag):
            e.SetModify(True)
        else:
            e.SetSavePoint()
    except RuntimeError:
        pass


def editor_on_change(e, callback):
    """Only fire on text insert/delete, not style events."""
    if not _editor_is_alive(e) or not callable(callback):
        return

    def handler(evt, _e=e, _cb=callback):
        if not _editor_is_alive(_e):
            return
        try:
            mt = evt.GetModificationType()
            _text_events = (
                getattr(stc, 'STC_MOD_INSERTTEXT', 0) |
                getattr(stc, 'STC_MOD_DELETETEXT', 0)
            )
            if mt & _text_events:
                _safe_callback(_cb, _e, _e.GetText())
        except RuntimeError:
            pass
    _safe(e.Bind, stc.EVT_STC_MODIFIED, handler)


def editor_on_cursor(e, callback):
    if not _editor_is_alive(e) or not callable(callback):
        return

    def handler(evt, _e=e, _cb=callback):
        if not _editor_is_alive(_e):
            return
        try:
            pos = _e.GetCurrentPos()
            line = _e.LineFromPosition(pos) + 1
            col = _e.GetColumn(pos) + 1
            _safe_callback(_cb, _e, line, col)
        except RuntimeError:
            pass
    _safe(e.Bind, stc.EVT_STC_UPDATEUI, handler)


def editor_set_language(e, lang):
    """Switch editor keyword sets; 'reb'/'rebol' adds the reb vocabulary."""
    if not _editor_is_alive(e):
        return
    e._sc_reb_mode = str(lang).lower() in ("reb", "rebol", "red")
    _rebuild_keyword_sets(e)


# ------------------------------------------------------------------
# 29c. EDITOR (extended — remaining public API)
# ------------------------------------------------------------------
def editor_undo(e):
    if not _editor_is_alive(e): return
    try: e.Undo()
    except RuntimeError: pass


def editor_redo(e):
    if not _editor_is_alive(e): return
    try: e.Redo()
    except RuntimeError: pass


def editor_can_undo(e):
    if not _editor_is_alive(e): return False
    try: return bool(e.CanUndo())
    except RuntimeError: return False


def editor_can_redo(e):
    if not _editor_is_alive(e): return False
    try: return bool(e.CanRedo())
    except RuntimeError: return False


def editor_cut(e):
    if not _editor_is_alive(e): return
    try: e.Cut()
    except RuntimeError: pass


def editor_copy(e):
    if not _editor_is_alive(e): return
    try: e.Copy()
    except RuntimeError: pass


def editor_paste(e):
    if not _editor_is_alive(e): return
    try: e.Paste()
    except RuntimeError: pass


def editor_delete(e):
    if not _editor_is_alive(e): return
    try: e.DeleteBack()
    except RuntimeError: pass


def editor_select_all_text(e):
    if not _editor_is_alive(e): return
    try: e.SelectAll()
    except RuntimeError: pass


def editor_get_selected_text(e):
    if not _editor_is_alive(e): return ""
    try: return e.GetSelectedText()
    except RuntimeError: return ""


def editor_set_selection(e, start, end):
    if not _editor_is_alive(e): return
    try: e.SetSelection(_safe_int(start), _safe_int(end))
    except RuntimeError: pass


def editor_get_selection(e):
    if not _editor_is_alive(e): return (0, 0)
    try: return (e.GetSelectionStart(), e.GetSelectionEnd())
    except RuntimeError: return (0, 0)


def editor_indent(e):
    if not _editor_is_alive(e): return
    try: e.Tab()
    except RuntimeError: pass


def editor_unindent(e):
    if not _editor_is_alive(e): return
    try: e.BackTab()
    except RuntimeError: pass


def editor_to_upper(e):
    if not _editor_is_alive(e): return
    try: e.UpperCase()
    except RuntimeError: pass


def editor_to_lower(e):
    if not _editor_is_alive(e): return
    try: e.LowerCase()
    except RuntimeError: pass


def editor_duplicate_line(e):
    if not _editor_is_alive(e): return
    try:
        line = e.GetCurrentLine()
        text = e.GetLine(line)
        pos = e.GetLineEndPosition(line)
        e.InsertText(pos, "\n" + text.rstrip("\r\n"))
        e.GotoLine(line + 1)
    except RuntimeError:
        pass


def editor_delete_line(e):
    if not _editor_is_alive(e): return
    try:
        line = e.GetCurrentLine()
        start = e.PositionFromLine(line)
        end = e.GetLineEndPosition(line)
        if end < e.GetTextLength():
            end += 1
        e.SetSelection(start, end)
        e.ReplaceSelection("")
    except RuntimeError:
        pass


def editor_move_line_up(e):
    if not _editor_is_alive(e): return
    try: e.MoveSelectedLinesUp()
    except RuntimeError: pass


def editor_move_line_down(e):
    if not _editor_is_alive(e): return
    try: e.MoveSelectedLinesDown()
    except RuntimeError: pass


def editor_set_tab_width(e, width):
    if not _editor_is_alive(e): return
    try:
        e.SetTabWidth(_safe_int(width, 4))
        e.SetIndent(_safe_int(width, 4))
    except RuntimeError: pass


def editor_set_use_tabs(e, flag):
    if not _editor_is_alive(e): return
    try: e.SetUseTabs(bool(flag))
    except RuntimeError: pass


def editor_get_selected_or_word(e):
    if not _editor_is_alive(e): return ""
    try:
        sel = e.GetSelectedText()
        if sel:
            return sel
        pos = e.GetCurrentPos()
        start = e.WordStartPosition(pos, True)
        end = e.WordEndPosition(pos, True)
        return e.GetTextRange(start, end)
    except RuntimeError:
        return ""


def editor_scroll_to_line(e, n):
    if not _editor_is_alive(e): return
    try: e.EnsureVisible(max(0, _safe_int(n, 1) - 1))
    except RuntimeError: pass


def editor_get_first_visible_line(e):
    if not _editor_is_alive(e): return 1
    try: return e.GetFirstVisibleLine() + 1
    except RuntimeError: return 1


def editor_insert_text(e, pos, text):
    if not _editor_is_alive(e): return
    try: e.InsertText(_safe_int(pos, 0), str(text))
    except RuntimeError: pass


def editor_append_text(e, text):
    if not _editor_is_alive(e): return
    try: e.AppendText(str(text))
    except RuntimeError: pass


def editor_clear_all(e):
    if not _editor_is_alive(e): return
    try: e.ClearAll()
    except RuntimeError: pass


def editor_set_eol_mode(e, mode):
    if not _editor_is_alive(e): return
    try:
        m = {"lf": stc.STC_EOL_LF, "crlf": stc.STC_EOL_CRLF,
             "cr": stc.STC_EOL_CR}.get(str(mode).lower(), stc.STC_EOL_LF)
        e.SetEOLMode(m)
    except RuntimeError: pass


def editor_convert_eols(e, mode):
    if not _editor_is_alive(e): return
    try:
        m = {"lf": stc.STC_EOL_LF, "crlf": stc.STC_EOL_CRLF,
             "cr": stc.STC_EOL_CR}.get(str(mode).lower(), stc.STC_EOL_LF)
        e.ConvertEOLs(m)
    except RuntimeError: pass


# ==================================================================
# 30. FILE TREE HELPER
# ==================================================================
def file_tree(parent, callback_on_activate=None):
    t = wx.TreeCtrl(parent,
                    style=wx.TR_DEFAULT_STYLE | wx.TR_HAS_BUTTONS | wx.TR_HIDE_ROOT)
    if callback_on_activate and callable(callback_on_activate):
        def handler(evt, _t=t, _cb=callback_on_activate):
            item = evt.GetItem()
            data = _t.GetItemData(item)
            path = data.GetData() if hasattr(data, 'GetData') else data
            if hasattr(_t, '_reb_paths') and not isinstance(path, str):
                path = _t._reb_paths.get(path)
            if path:
                _safe_callback(_cb, _t, path)
        _safe(t.Bind, wx.EVT_TREE_ITEM_ACTIVATED, handler)
    _registry.register("file_tree", t)
    return t


def file_tree_populate(tree, root_path):
    if not (_is_alive(tree) and isinstance(tree, wx.TreeCtrl)):
        return
    root_path = str(root_path)
    if not os.path.isdir(root_path):
        _log.warning("file_tree_populate: not a directory: %s", root_path)
        return

    if not hasattr(tree, '_reb_paths'):
        tree._reb_paths = {}
    tree._reb_paths.clear()

    tree.DeleteAllItems()
    root = tree.AddRoot(root_path)

    def _store(item, path):
        key = hash(str(path))
        tree._reb_paths[key] = str(path)
        try:
            tree.SetItemData(item, key)
        except Exception:
            pass

    def add_dir(path, parent_item):
        try:
            entries = sorted(os.scandir(path),
                             key=lambda e: (not e.is_dir(), e.name.lower()))
        except (PermissionError, OSError):
            return
        for entry in entries:
            if entry.name.startswith(".") or entry.name == "__pycache__":
                continue
            try:
                child = tree.AppendItem(parent_item, entry.name)
                _store(child, entry.path)
                if entry.is_dir():
                    add_dir(entry.path, child)
            except (OSError, RuntimeError):
                continue

    add_dir(root_path, root)

    try:
        tree.Expand(root)
    except Exception:
        pass


def file_tree_get_path(tree, item):
    if not (_is_alive(tree) and isinstance(tree, wx.TreeCtrl)):
        return None
    try:
        data = tree.GetItemData(item)
        if hasattr(data, 'GetData'):
            data = data.GetData()
        if isinstance(data, str):
            return data
        if hasattr(tree, '_reb_paths'):
            return tree._reb_paths.get(data)
    except RuntimeError:
        pass
    return None


# ==================================================================
# 31. GENERIC WIDGET HELPERS
# ==================================================================
def widget_show(w): _show(w)
def widget_hide(w): _hide(w)
def widget_enable(w): _enable(w, True)
def widget_disable(w): _enable(w, False)
def widget_destroy(w): _destroy(w)
def widget_is_visible(w): return _is_visible(w)
def widget_is_enabled(w): return _is_enabled(w)


def widget_position(w, x, y):
    _set_position(w, x, y)


def widget_size(w, width, height):
    _set_size(w, width, height)


def widget_get_size(w):
    try:
        if _is_alive(w) and isinstance(w, wx.Window):
            s = w.GetSize()
            return (s.width, s.height)
    except RuntimeError:
        pass
    return (-1, -1)


def widget_get_position(w):
    try:
        if _is_alive(w) and isinstance(w, wx.Window):
            p = w.GetPosition()
            return (p.x, p.y)
    except RuntimeError:
        pass
    return (-1, -1)


def widget_get_client_size(w):
    try:
        if _is_alive(w) and isinstance(w, wx.Window):
            s = w.GetClientSize()
            return (s.width, s.height)
    except RuntimeError:
        pass
    return (-1, -1)


def widget_get_min_size(w):
    try:
        if _is_alive(w) and isinstance(w, wx.Window):
            s = w.GetMinSize()
            return (s.width, s.height)
    except RuntimeError:
        pass
    return (-1, -1)


def widget_get_max_size(w):
    try:
        if _is_alive(w) and isinstance(w, wx.Window):
            s = w.GetMaxSize()
            return (s.width, s.height)
    except RuntimeError:
        pass
    return (-1, -1)


def widget_get_best_size(w):
    try:
        if _is_alive(w) and isinstance(w, wx.Window):
            s = w.GetBestSize()
            return (s.width, s.height)
    except RuntimeError:
        pass
    return (-1, -1)


def widget_bgcolor(w, color): _set_bg(w, color)
def widget_fgcolor(w, color): _set_fg(w, color)
def widget_font(w, name, size): _set_font(w, name, size)
def widget_tooltip(w, text): _set_tooltip(w, text)


def widget_set_min_size(w, width, height):
    if _is_alive(w) and isinstance(w, wx.Window):
        _safe(w.SetMinSize, wx.Size(_scale(width), _scale(height)))


def widget_set_max_size(w, width, height):
    if _is_alive(w) and isinstance(w, wx.Window):
        _safe(w.SetMaxSize, wx.Size(_scale(width), _scale(height)))


def widget_focus(w):
    if _is_alive(w) and isinstance(w, wx.Window):
        _safe(w.SetFocus)


def widget_refresh(w):
    if _is_alive(w) and isinstance(w, wx.Window):
        _safe(w.Refresh)
        _safe(w.Update)


def widget_freeze(w):
    if _is_alive(w) and isinstance(w, wx.Window):
        _safe(w.Freeze)


def widget_thaw(w):
    if _is_alive(w) and isinstance(w, wx.Window):
        _safe(w.Thaw)


def widget_parent(w):
    try:
        return w.GetParent() if _is_alive(w) and isinstance(w, wx.Window) else None
    except RuntimeError:
        return None


def widget_top_level(w):
    try:
        return w.GetTopLevelParent() if _is_alive(w) and isinstance(w, wx.Window) else None
    except RuntimeError:
        return None


def widget_children(w):
    try:
        return list(w.GetChildren()) if _is_alive(w) and isinstance(w, wx.Window) else []
    except (RuntimeError, AttributeError):
        return []


def widget_name(w):
    try:
        return w.GetName() if _is_alive(w) and isinstance(w, wx.Window) else ""
    except RuntimeError:
        return ""


def widget_set_name(w, name):
    if _is_alive(w) and isinstance(w, wx.Window):
        _safe(w.SetName, str(name))


def widget_id(w):
    try:
        return w.GetId() if _is_alive(w) and isinstance(w, wx.Window) else -1
    except RuntimeError:
        return -1


def widget_client_size(w, width, height):
    if _is_alive(w) and isinstance(w, wx.Window):
        _safe(w.SetClientSize, wx.Size(_scale(width), _scale(height)))


def widget_destroy_children(w):
    return destroy_all_children(w)


def widget_center_on_parent(w):
    if _is_alive(w) and isinstance(w, wx.Window):
        _safe(w.CenterOnParent)


def widget_reparent(w, new_parent):
    if (_is_alive(w) and isinstance(w, wx.Window)
            and _is_alive(new_parent) and isinstance(new_parent, wx.Window)):
        _safe(w.Reparent, new_parent)


# ==================================================================
# 32. ENTERPRISE: INSPECTION & LIFECYCLE
# ==================================================================
def destroy_all_children(parent):
    if not (_is_alive(parent) and isinstance(parent, wx.Window)):
        return 0
    n = 0
    for child in list(parent.GetChildren()):
        try:
            child.Destroy()
            n += 1
        except RuntimeError:
            pass
    try:
        parent.Layout()
    except RuntimeError:
        pass
    return n


def walk_widgets(root):
    if not (_is_alive(root) and isinstance(root, wx.Window)):
        return
    stack = list(root.GetChildren())
    while stack:
        w = stack.pop()
        yield w
        try:
            stack.extend(w.GetChildren())
        except (RuntimeError, AttributeError):
            pass


def find_widgets(root, kind):
    k = str(kind).lower()
    return [w for w in walk_widgets(root)
            if w.__class__.__name__.lower() == k]


def gui_snapshot():
    return {
        "app_present": _wx_app is not None,
        "main_window": repr(_main_window) if _main_window else None,
        "dpi_scale": _dpi_scale,
        "radio_groups": len(_radio_groups),
        "menu_radio_groups": len(_menu_radio_groups),
        "widgets_by_kind": {k: _registry.count(k) for k in _registry.kinds()},
        "webview_available": _HAS_WEBVIEW,
        "scintilla_available": stc is not None,
        "scrolledpanel_available": _HAS_SCROLLEDPANEL,
    }


def reset_module_state():
    global _main_window, _radio_groups, _menu_radio_groups, _LAYOUT_TOP_SIZERS
    _main_window = None
    _radio_groups.clear()
    _menu_radio_groups.clear()
    _LAYOUT_TOP_SIZERS.clear()
    _registry.clear()


# ==================================================================
# 33. ENTERPRISE: APP-LEVEL UTILITIES
# ==================================================================
def app_set_info(name=None, version=None):
    if name is not None:
        _app_state["name"] = str(name)
    if version is not None:
        _app_state["version"] = str(version)


def app_get_info():
    return dict(_app_state)


def app_about(parent=None):
    p = parent or _safe_parent()
    info = None
    try:
        if hasattr(wx, 'adv'):
            import wx.adv as _adv
            info = _adv.AboutDialogInfo()
    except Exception:
        info = None
    if info is None:
        message("About", "%s %s" % (_app_state["name"], _app_state["version"]))
        return
    info.SetName(_app_state["name"])
    info.SetVersion(_app_state["version"])
    try:
        import wx.adv as _adv
        _adv.AboutBox(info, p)
    except Exception:
        message("About", "%s %s" % (_app_state["name"], _app_state["version"]))


def theme_apply_dark(widget=None, bg="#1e1e1e", fg="#d4d4d4"):
    def apply(w):
        if not (_is_alive(w) and isinstance(w, wx.Window)):
            return
        _set_bg(w, bg)
        _set_fg(w, fg)
        try:
            for child in w.GetChildren():
                apply(child)
        except (RuntimeError, AttributeError):
            pass
    apply(widget or _safe_parent())


def theme_apply_light(widget=None, bg="#ffffff", fg="#000000"):
    theme_apply_dark(widget, bg, fg)


def clipboard_set_text(text):
    def _do(_t=str(text)):
        try:
            if wx.TheClipboard.Open():
                wx.TheClipboard.SetData(wx.TextDataObject(_t))
                wx.TheClipboard.Close()
        except Exception:
            _log.exception("clipboard_set_text failed")
    call_after(_do)


def clipboard_get_text():
    try:
        if wx.TheClipboard.Open():
            data = wx.TextDataObject()
            ok = wx.TheClipboard.GetData(data)
            wx.TheClipboard.Close()
            if ok:
                return data.GetText()
    except Exception:
        pass
    return ""


def clipboard_clear():
    clipboard_set_text("")


def bell():
    try:
        wx.Bell()
    except Exception:
        pass


def busy_cursor(flag=True):
    try:
        if flag:
            wx.BeginBusyCursor()
        else:
            wx.EndBusyCursor()
    except Exception:
        pass


def screen_size():
    try:
        return (wx.DisplaySize()[0], wx.DisplaySize()[1])
    except Exception:
        return (0, 0)


def screen_work_area():
    try:
        r = wx.Display(0).GetClientArea()
        return (r.x, r.y, r.width, r.height)
    except Exception:
        return (0, 0, 0, 0)


def cursor_position():
    try:
        p = wx.GetMousePosition()
        return (p.x, p.y)
    except Exception:
        return (0, 0)


def cursor_set(shape="arrow"):
    cursors = {
        "arrow":  wx.CURSOR_ARROW,
        "wait":   wx.CURSOR_WAIT,
        "cross":  wx.CURSOR_CROSS,
        "hand":   wx.CURSOR_HAND,
        "ibeam":  wx.CURSOR_IBEAM,
        "size_ns": wx.CURSOR_SIZENS,
        "size_we": wx.CURSOR_SIZEWE,
    }
    try:
        wx.SetCursor(wx.Cursor(cursors.get(str(shape).lower(), wx.CURSOR_ARROW)))
    except Exception:
        pass


# ==================================================================
# 34. ENTERPRISE FONT DIALOG
# ==================================================================
def font_dialog(parent=None, face="Consolas", size=12):
    """Native font chooser. Returns (face, size) or None."""
    if parent is None:
        parent = _safe_parent()
    try:
        data = wx.FontData()
        data.SetAllowSymbols(False)
        data.SetRange(8, 72)
        try:
            init_font = wx.Font(_safe_int(size, 12), wx.FONTFAMILY_MODERN,
                                wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL,
                                faceName=str(face))
            data.SetInitialFont(init_font)
        except Exception:
            pass

        dlg = wx.FontDialog(parent, data)
        if dlg.ShowModal() == wx.ID_OK:
            chosen = dlg.GetFontData().GetChosenFont()
            result = (chosen.GetFaceName(), chosen.GetPointSize())
            dlg.Destroy()
            return result
        dlg.Destroy()
    except Exception:
        pass
    return None


def ask_font(title="Choose Font", face="Consolas", size=12):
    """Alias for font_dialog for API consistency."""
    return font_dialog(_safe_parent(), face, size)
