"""
pylua_richtext.py - Enterprise-Grade Rich Text Editing Extension for PyLua GUI

Provides Word-Processor capabilities for professional rich text applications:
  - Character formatting: bold, italic, underline, strikethrough
  - Font management: face, size, color, highlight/background
  - Paragraph formatting: alignment, indentation, spacing, bullets, numbering
  - File I/O: RTF, HTML, plain text, XML save/load
  - Search & replace with match-case and wrap-around
  - Image insertion with optional scaling
  - Hyperlink insertion
  - Printing and print preview
  - Clipboard operations
  - Undo/redo stack
  - State queries (is bold? is italic? current font? etc.)
  - Event callbacks (change, cursor, selection)
  - Formatting toolbar builder

Usage from PyLua:
    import pylua_richtext as rt
    editor = rt.richtext(parent, "document", "")
    rt.richtext_bold(editor)
    rt.richtext_font(editor, "Arial", 14)
    rt.richtext_color(editor, "#FF0000")
    rt.richtext_save(editor, "doc.rtf", "rtf")

Usage from Python:
    from pylua_richtext import richtext, richtext_bold, richtext_save

Requires: wxPython 4.x with wx.richtext module
"""
import wx
import os
import sys
import logging
import traceback

try:
    import wx.richtext as rt_mod
    _HAS_RICHTEXT = True
except Exception:
    _HAS_RICHTEXT = False
    rt_mod = None

_log = logging.getLogger("pylua_richtext")
if not _log.handlers:
    _h = logging.StreamHandler(sys.stderr)
    _h.setFormatter(logging.Formatter("[pylua_richtext %(levelname)s] %(message)s"))
    _log.addHandler(_h)
    _log.setLevel(logging.WARNING)


# ================================================================
# LIVENESS GUARD
# ================================================================

def _is_alive(w):
    """Check if a wx widget is still valid (not destroyed)."""
    if w is None:
        return False
    try:
        if isinstance(w, wx.Window):
            w.GetId()
            return True
        return True
    except (RuntimeError, AttributeError, TypeError):
        return False


def _safe(fn, *args, **kwargs):
    """Call fn(*args, **kwargs), return None on RuntimeError."""
    try:
        return fn(*args, **kwargs)
    except (RuntimeError, AttributeError, TypeError, ValueError) as e:
        _log.debug("safe call failed: %s", e)
        return None


# ================================================================
# COLOR PARSING
# ================================================================

_NAMED_COLORS = {
    "black": "#000000", "white": "#FFFFFF", "red": "#FF0000",
    "green": "#008000", "blue": "#0000FF", "yellow": "#FFFF00",
    "cyan": "#00FFFF", "magenta": "#FF00FF", "gray": "#808080",
    "grey": "#808080", "orange": "#FFA500", "pink": "#FFC0CB",
    "purple": "#800080", "brown": "#A52A2A", "navy": "#000080",
    "teal": "#008080", "olive": "#808000", "maroon": "#800000",
    "silver": "#C0C0C0", "lime": "#00FF00", "aqua": "#00FFFF",
    "fuchsia": "#FF00FF", "transparent": None,
    "lightgray": "#D3D3D3", "lightgrey": "#D3D3D3",
    "darkgray": "#404040", "darkgrey": "#404040",
    "lightblue": "#ADD8E6", "lightgreen": "#90EE90",
    "lightyellow": "#FFFFE0", "lightred": "#FFCCCB",
}


def _to_wx_color(color_str):
    """Parse a color string into a wx.Colour, or None on failure.

    Accepts: "#rrggbb", "#rgb", "rrggbb", named colors ("red", "blue"...).
    """
    if color_str is None:
        return None
    if isinstance(color_str, wx.Colour):
        return color_str
    s = str(color_str).strip()
    if not s:
        return None
    sl = s.lower()

    # Named color lookup
    if sl in _NAMED_COLORS:
        named = _NAMED_COLORS[sl]
        if named is None:
            return None  # transparent
        s = named
        sl = s.lower()

    # Strip leading #
    body = s[1:] if s.startswith("#") else s
    body = body.lower()

    # 6-digit hex: rrggbb
    if len(body) == 6 and all(c in "0123456789abcdef" for c in body):
        try:
            return wx.Colour(int(body[0:2], 16),
                            int(body[2:4], 16),
                            int(body[4:6], 16))
        except (ValueError, TypeError):
            return None

    # 3-digit hex: rgb -> rrggbb
    if len(body) == 3 and all(c in "0123456789abcdef" for c in body):
        try:
            r = int(body[0] * 2, 16)
            g = int(body[1] * 2, 16)
            b = int(body[2] * 2, 16)
            return wx.Colour(r, g, b)
        except (ValueError, TypeError):
            return None

    # Try wx.Colour constructor for named colors
    try:
        c = wx.Colour(sl)
        if c.IsOk():
            return c
    except Exception:
        pass

    return None


# ================================================================
# SELECTION HELPERS
# ================================================================

def _get_selection_range(rt):
    """Get (start, end) selection from RichTextCtrl safely.

    RichTextCtrl.GetSelection() may return a RichTextSelection object
    on some wxPython versions. We try multiple approaches.
    """
    if not _is_alive(rt):
        return (0, 0)
    try:
        # Method 1: GetSelectionRange (most reliable)
        if hasattr(rt, "GetSelectionRange"):
            r = rt.GetSelectionRange()
            return (int(r.GetStart()), int(r.GetEnd()))
    except (RuntimeError, AttributeError, TypeError):
        pass
    try:
        # Method 2: GetSelection -> try to unpack
        sel = rt.GetSelection()
        # RichTextSelection has GetStart/GetEnd
        if hasattr(sel, "GetStart") and hasattr(sel, "GetEnd"):
            return (int(sel.GetStart()), int(sel.GetEnd()))
        # Try tuple unpacking
        start, end = sel
        return (int(start), int(end))
    except (TypeError, ValueError, RuntimeError, AttributeError):
        pass
    try:
        # Method 3: Fall back to insertion point (no selection)
        pt = rt.GetInsertionPoint()
        return (int(pt), int(pt))
    except (RuntimeError, AttributeError, TypeError):
        return (0, 0)


def _get_paragraph_range(rt, pos):
    """Get the (start, end) of the paragraph containing pos."""
    if not _is_alive(rt):
        return (0, 0)
    try:
        text = rt.GetValue()
        # Search backward for newline
        start = text.rfind("\n", 0, pos)
        start = start + 1 if start != -1 else 0
        # Search forward for newline
        end = text.find("\n", pos)
        end = end if end != -1 else len(text)
        return (start, end)
    except (RuntimeError, AttributeError):
        try:
            return (0, rt.GetLastPosition())
        except (RuntimeError, AttributeError):
            return (0, 0)


def _has_selection(rt):
    """Check if there is an active text selection."""
    start, end = _get_selection_range(rt)
    return start != end


# ================================================================
# STYLE APPLICATION ENGINE
# ================================================================

# Build flag constants defensively — some may not exist on all wxPython builds
def _get_text_attr_flags():
    """Return a dict of available TEXT_ATTR_* flag constants."""
    flags = {}
    for name in [
        "TEXT_ATTR_FONT", "TEXT_ATTR_FONT_WEIGHT", "TEXT_ATTR_FONT_ITALIC",
        "TEXT_ATTR_FONT_UNDERLINE", "TEXT_ATTR_FONT_STRIKETHROUGH",
        "TEXT_ATTR_FONT_FACE_NAME", "TEXT_ATTR_FONT_SIZE",
        "TEXT_ATTR_FONT_PIXEL_SIZE", "TEXT_ATTR_TEXT_COLOUR",
        "TEXT_ATTR_BACKGROUND_COLOUR", "TEXT_ATTR_ALIGNMENT",
        "TEXT_ATTR_LEFT_INDENT", "TEXT_ATTR_RIGHT_INDENT",
        "TEXT_ATTR_BULLET_STYLE", "TEXT_ATTR_BULLET_NUMBER",
        "TEXT_ATTR_BULLET_TEXT", "TEXT_ATTR_TABS",
        "TEXT_ATTR_PARA_SPACING_BEFORE", "TEXT_ATTR_PARA_SPACING_AFTER",
        "TEXT_ATTR_LINE_SPACING", "TEXT_ATTR_CHARACTER_STYLE_NAME",
        "TEXT_ATTR_PARAGRAPH_STYLE_NAME", "TEXT_ATTR_LIST_STYLE_NAME",
        "TEXT_ATTR_URL", "TEXT_ATTR_PAGE_BREAK",
    ]:
        val = getattr(wx, name, None)
        if val is not None:
            flags[name] = val
    return flags

_TEXT_ATTR_FLAGS = _get_text_attr_flags()


def _set_flag(attr, flag_name):
    """Set a single TEXT_ATTR_* flag on a RichTextAttr."""
    val = _TEXT_ATTR_FLAGS.get(flag_name)
    if val is not None:
        try:
            attr.SetFlags(attr.GetFlags() | val)
        except (RuntimeError, AttributeError):
            pass


def _inject_flags_for_properties(attr, property_names):
    """Inject only the flags for properties we're actually setting.

    This is the correct approach: only set flags for properties that
    were actually modified, not all flags indiscriminately. Setting
    all flags causes properties to be "set" to their default values
    (e.g. alignment=left) when you only wanted to change the font.
    """
    for name in property_names:
        _set_flag(attr, name)


def _make_rich_text_attr():
    """Create a new RichTextAttr instance."""
    if _HAS_RICHTEXT and hasattr(rt_mod, "RichTextAttr"):
        return rt_mod.RichTextAttr()
    return wx.TextAttr()


def _get_style_at(rt, pos):
    """Get the RichTextAttr at the given position."""
    attr = _make_rich_text_attr()
    try:
        rt.GetStyle(pos, attr)
    except (RuntimeError, AttributeError):
        pass
    return attr


def _get_default_style(rt):
    """Get the default RichTextAttr (for future typing).

    RichTextCtrl.GetDefaultStyleEx() is the correct API — it returns
    the 'extended' default style that includes all rich text properties.
    GetDefaultStyle() exists but is deprecated and may not return
    the full attribute set.
    """
    attr = _make_rich_text_attr()
    try:
        # Prefer GetDefaultStyleEx (correct API for RichTextCtrl)
        if hasattr(rt, "GetDefaultStyleEx"):
            ds = rt.GetDefaultStyleEx()
            if ds is not None:
                return ds
        # Fallback: GetDefaultStyle
        ds = rt.GetDefaultStyle()
        if ds is not None:
            return ds
    except (RuntimeError, AttributeError):
        pass
    return attr


def _apply_style_to_selection(rt, attr):
    """Apply a RichTextAttr to the current selection (or paragraph if no selection)."""
    if not _is_alive(rt):
        return False
    start, end = _get_selection_range(rt)
    if start == end:
        # No selection — apply to the whole paragraph
        start, end = _get_paragraph_range(rt, start)
        if start == end:
            # Empty paragraph — set as default style for future typing
            try:
                rt.SetDefaultStyle(attr)
            except (RuntimeError, AttributeError):
                return False
            return True
    try:
        rt.SetStyle(start, end, attr)
        return True
    except (RuntimeError, AttributeError) as e:
        _log.debug("SetStyle failed: %s", e)
        return False


def _apply_style_and_default(rt, modifier_func, flag_names):
    """Apply a style modification to selection + update default style.

    1. Get current style at selection start
    2. Apply modifier_func to it
    3. Inject only the relevant flags
    4. Apply to selection
    5. Also update default style so continued typing inherits the change
    """
    if not _is_alive(rt):
        return
    start, end = _get_selection_range(rt)

    # If no selection, apply to paragraph AND set as default for future typing
    if start == end:
        start, end = _get_paragraph_range(rt, start)

    try:
        attr = _get_style_at(rt, start)
        modifier_func(attr)
        _inject_flags_for_properties(attr, flag_names)
        _apply_style_to_selection(rt, attr)

        # Also update default style so continued typing inherits the change
        def_attr = _get_default_style(rt)
        modifier_func(def_attr)
        _inject_flags_for_properties(def_attr, flag_names)
        try:
            rt.SetDefaultStyle(def_attr)
        except (RuntimeError, AttributeError):
            pass
    except Exception as e:
        _log.debug("Style application failed: %s", e)

    try:
        rt.Refresh()
        rt.Update()
    except (RuntimeError, AttributeError):
        pass


# ================================================================
# WIDGET CREATION
# ================================================================

def richtext(parent, name="", default_val=""):
    """Create a RichTextCtrl widget.

    Args:
        parent: wx.Window parent (required)
        name: Internal widget name
        default_val: Initial text content

    Returns:
        wx.richtext.RichTextCtrl instance

    Raises:
        RuntimeError if wx.richtext is not available
    """
    if not _HAS_RICHTEXT:
        raise RuntimeError(
            "wx.richtext is not available in this wxPython installation."
        )
    style = (wx.TE_MULTILINE | wx.VSCROLL | wx.HSCROLL |
             wx.BORDER_SUNKEN)
    if hasattr(rt_mod, "RE_MULTILINE"):
        style |= rt_mod.RE_MULTILINE

    w = rt_mod.RichTextCtrl(parent, name=str(name), style=style)

    if default_val:
        try:
            w.SetValue(str(default_val))
        except (RuntimeError, AttributeError):
            pass

    return w


# ================================================================
# CONTENT MANAGEMENT
# ================================================================

def richtext_get_text(rt):
    """Return the plain text content of the editor."""
    if not _is_alive(rt):
        return ""
    return _safe(rt.GetValue) or ""


def richtext_set_text(rt, val):
    """Replace all content with the given plain text (clears formatting)."""
    if not _is_alive(rt):
        return
    try:
        rt.Freeze()
        rt.SetValue(str(val))
    except (RuntimeError, AttributeError):
        pass
    finally:
        _safe(rt.Thaw)


def richtext_clear(rt):
    """Clear all content."""
    if _is_alive(rt):
        _safe(rt.Clear)


def richtext_append(rt, text):
    """Append text at the end of the document."""
    if not _is_alive(rt):
        return
    _safe(rt.AppendText, str(text))


def richtext_write(rt, text):
    """Write text at the current cursor position (inserts, doesn't replace)."""
    if not _is_alive(rt):
        return
    _safe(rt.WriteText, str(text))


def richtext_insert(rt, pos, text):
    """Insert text at the given position."""
    if not _is_alive(rt):
        return
    try:
        rt.InsertTextWithProperties(int(pos), str(text), None)
    except (RuntimeError, AttributeError):
        try:
            # Fallback: move cursor and write
            old_pos = rt.GetInsertionPoint()
            rt.SetInsertionPoint(int(pos))
            rt.WriteText(str(text))
            rt.SetInsertionPoint(old_pos)
        except (RuntimeError, AttributeError):
            pass


def richtext_get_length(rt):
    """Return the total number of characters."""
    if not _is_alive(rt):
        return 0
    return _safe(rt.GetLastPosition) or 0


def richtext_word_count(rt):
    """Return the number of words in the document."""
    if not _is_alive(rt):
        return 0
    text = richtext_get_text(rt).strip()
    if not text:
        return 0
    return len(text.split())


def richtext_char_count(rt):
    """Return the number of characters (excluding newlines)."""
    if not _is_alive(rt):
        return 0
    text = richtext_get_text(rt)
    return len(text.replace("\n", "").replace("\r", ""))


def richtext_line_count(rt):
    """Return the number of lines."""
    if not _is_alive(rt):
        return 0
    return _safe(rt.GetNumberOfLines) or 1


# ================================================================
# HTML / RTF I/O (using file-based approach)
# ================================================================

def richtext_get_html(rt):
    """Return the document content as an HTML string."""
    if not _is_alive(rt):
        return ""
    # wx.richtext doesn't have StringOutputStream; use a temp file
    import tempfile
    tmp = None
    try:
        tmp = tempfile.NamedTemporaryFile(
            suffix=".html", delete=False, mode="w"
        )
        tmp.close()
        rt.SaveFile(tmp.name, rt_mod.RICHTEXT_TYPE_HTML)
        with open(tmp.name, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        _log.debug("get_html failed: %s", e)
        return ""
    finally:
        if tmp and os.path.exists(tmp.name):
            try:
                os.unlink(tmp.name)
            except OSError:
                pass


def richtext_set_html(rt, html):
    """Load HTML content into the editor (replaces current content)."""
    if not _is_alive(rt):
        return
    import tempfile
    tmp = None
    try:
        rt.Freeze()
        tmp = tempfile.NamedTemporaryFile(
            suffix=".html", delete=False, mode="w"
        )
        tmp.write(str(html))
        tmp.close()
        rt.LoadFile(tmp.name, rt_mod.RICHTEXT_TYPE_HTML)
    except Exception as e:
        _log.debug("set_html failed: %s", e)
    finally:
        _safe(rt.Thaw)
        if tmp and os.path.exists(tmp.name):
            try:
                os.unlink(tmp.name)
            except OSError:
                pass


def richtext_get_rtf(rt):
    """Return the document content as an RTF string."""
    if not _is_alive(rt):
        return ""
    import tempfile
    tmp = None
    try:
        tmp = tempfile.NamedTemporaryFile(
            suffix=".rtf", delete=False, mode="w"
        )
        tmp.close()
        rt.SaveFile(tmp.name, rt_mod.RICHTEXT_TYPE_RTF)
        with open(tmp.name, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        _log.debug("get_rtf failed: %s", e)
        return ""
    finally:
        if tmp and os.path.exists(tmp.name):
            try:
                os.unlink(tmp.name)
            except OSError:
                pass


def richtext_set_rtf(rt, rtf):
    """Load RTF content into the editor."""
    if not _is_alive(rt):
        return
    import tempfile
    tmp = None
    try:
        rt.Freeze()
        tmp = tempfile.NamedTemporaryFile(
            suffix=".rtf", delete=False, mode="w"
        )
        tmp.write(str(rtf))
        tmp.close()
        rt.LoadFile(tmp.name, rt_mod.RICHTEXT_TYPE_RTF)
    except Exception as e:
        _log.debug("set_rtf failed: %s", e)
    finally:
        _safe(rt.Thaw)
        if tmp and os.path.exists(tmp.name):
            try:
                os.unlink(tmp.name)
            except OSError:
                pass


# ================================================================
# SELECTION & CURSOR
# ================================================================

def richtext_get_selection(rt):
    """Return (start, end) of the current selection."""
    return _get_selection_range(rt)


def richtext_set_selection(rt, start, end):
    """Set the selection range."""
    if not _is_alive(rt):
        return
    try:
        rt.SetSelection(int(start), int(end))
    except (RuntimeError, AttributeError):
        pass


def richtext_select_all(rt):
    """Select all text."""
    if _is_alive(rt):
        _safe(rt.SelectAll)


def richtext_select_none(rt):
    """Remove the selection (deselect)."""
    if not _is_alive(rt):
        return
    try:
        pos = rt.GetInsertionPoint()
        rt.SetSelection(pos, pos)
    except (RuntimeError, AttributeError):
        pass


def richtext_get_selected_text(rt):
    """Return the currently selected text as a string."""
    if not _is_alive(rt):
        return ""
    try:
        start, end = _get_selection_range(rt)
        if start == end:
            return ""
        return rt.GetStringRange(start, end - start)
    except (RuntimeError, AttributeError):
        return ""


def richtext_get_cursor(rt):
    """Return (line, col) of the cursor (1-indexed)."""
    if not _is_alive(rt):
        return (1, 1)
    try:
        pos = rt.GetInsertionPoint()
        line = rt.PositionToXY(pos)
        # PositionToXY returns (ok, x, y)
        if isinstance(line, tuple) and len(line) == 3:
            ok, col, ln = line
            return (ln + 1, col + 1)
        # Fallback
        col = rt.GetColumn(pos)
        ln = rt.PositionToLine(pos)
        return (ln + 1, col + 1)
    except (RuntimeError, AttributeError):
        return (1, 1)


def richtext_set_cursor(rt, pos):
    """Set the cursor position."""
    if _is_alive(rt):
        _safe(rt.SetInsertionPoint, int(pos))


def richtext_goto_line(rt, line):
    """Scroll to and place cursor on the given line (1-indexed)."""
    if not _is_alive(rt):
        return
    try:
        line_idx = int(line) - 1
        if line_idx < 0:
            line_idx = 0
        pos = rt.GetLineRange(line_idx)
        if isinstance(pos, tuple):
            rt.SetInsertionPoint(pos[0])
        else:
            # GetLineRange might return a Range
            rt.SetInsertionPoint(pos.GetStart())
        rt.ShowPosition(rt.GetInsertionPoint())
    except (RuntimeError, AttributeError, IndexError):
        pass


def richtext_scroll_to_position(rt, pos):
    """Scroll so the given position is visible."""
    if _is_alive(rt):
        _safe(rt.ShowPosition, int(pos))


# ================================================================
# CHARACTER FORMATTING
# ================================================================

def richtext_bold(rt):
    """Toggle bold on the current selection (or set for future typing)."""
    if not _is_alive(rt):
        return
    # Use native ApplyBoldToSelection if available (handles toggle correctly)
    if hasattr(rt, "ApplyBoldToSelection"):
        _safe(rt.ApplyBoldToSelection)
        return
    # Fallback: manual toggle
    def toggle(attr):
        try:
            w = attr.GetFontWeight()
            attr.SetFontWeight(
                wx.FONTWEIGHT_BOLD if w != wx.FONTWEIGHT_BOLD
                else wx.FONTWEIGHT_NORMAL
            )
        except (RuntimeError, AttributeError):
            pass
    _apply_style_and_default(rt, toggle, ["TEXT_ATTR_FONT_WEIGHT"])


def richtext_italic(rt):
    """Toggle italic on the current selection."""
    if not _is_alive(rt):
        return
    if hasattr(rt, "ApplyItalicToSelection"):
        _safe(rt.ApplyItalicToSelection)
        return
    def toggle(attr):
        try:
            s = attr.GetFontStyle()
            attr.SetFontStyle(
                wx.FONTSTYLE_ITALIC if s != wx.FONTSTYLE_ITALIC
                else wx.FONTSTYLE_NORMAL
            )
        except (RuntimeError, AttributeError):
            pass
    _apply_style_and_default(rt, toggle, ["TEXT_ATTR_FONT_ITALIC"])


def richtext_underline(rt):
    """Toggle underline on the current selection."""
    if not _is_alive(rt):
        return
    if hasattr(rt, "ApplyUnderlineToSelection"):
        _safe(rt.ApplyUnderlineToSelection)
        return
    def toggle(attr):
        try:
            attr.SetFontUnderlined(not attr.GetFontUnderlined())
        except (RuntimeError, AttributeError):
            pass
    _apply_style_and_default(rt, toggle, ["TEXT_ATTR_FONT_UNDERLINE"])


def richtext_strikethrough(rt):
    """Toggle strikethrough on the current selection."""
    if not _is_alive(rt):
        return
    def toggle(attr):
        try:
            attr.SetFontStrikethrough(not attr.GetFontStrikethrough())
        except (RuntimeError, AttributeError):
            pass
    flags = ["TEXT_ATTR_FONT_STRIKETHROUGH"]
    _apply_style_and_default(rt, toggle, flags)


def richtext_font(rt, face, size):
    """Set font face name and size for the current selection.

    Args:
        face: Font face name (e.g., "Arial", "Times New Roman")
        size: Font size in points (e.g., 12, 14, 18)
    """
    if not _is_alive(rt):
        return
    def apply(attr):
        try:
            attr.SetFontFaceName(str(face))
            attr.SetFontSize(int(size))
        except (RuntimeError, AttributeError):
            pass
    _apply_style_and_default(rt, apply, [
        "TEXT_ATTR_FONT_FACE_NAME", "TEXT_ATTR_FONT_SIZE"
    ])


def richtext_font_face(rt, face):
    """Set only the font face name (keep current size)."""
    if not _is_alive(rt):
        return
    def apply(attr):
        try:
            attr.SetFontFaceName(str(face))
        except (RuntimeError, AttributeError):
            pass
    _apply_style_and_default(rt, apply, ["TEXT_ATTR_FONT_FACE_NAME"])


def richtext_font_size(rt, size):
    """Set only the font size (keep current face)."""
    if not _is_alive(rt):
        return
    def apply(attr):
        try:
            attr.SetFontSize(int(size))
        except (RuntimeError, AttributeError):
            pass
    _apply_style_and_default(rt, apply, ["TEXT_ATTR_FONT_SIZE"])


def richtext_font_increase(rt, delta=1):
    """Increase font size by delta points (default +1)."""
    if not _is_alive(rt):
        return
    try:
        start = _get_selection_range(rt)[0]
        attr = _get_style_at(rt, start)
        current_size = attr.GetFontSize()
        richtext_font_size(rt, current_size + int(delta))
    except (RuntimeError, AttributeError):
        pass


def richtext_font_decrease(rt, delta=1):
    """Decrease font size by delta points (default -1)."""
    richtext_font_increase(rt, -int(delta))


def richtext_color(rt, fg_color, bg_color=None):
    """Set text color (and optionally background color).

    Args:
        fg_color: Foreground color ("#FF0000", "red", etc.)
        bg_color: Background/highlight color, or None to leave unchanged
    """
    if not _is_alive(rt):
        return
    fg = _to_wx_color(fg_color)
    bg = _to_wx_color(bg_color) if bg_color else None

    flag_names = ["TEXT_ATTR_TEXT_COLOUR"]
    if bg is not None:
        flag_names.append("TEXT_ATTR_BACKGROUND_COLOUR")

    def apply(attr):
        if fg:
            try:
                attr.SetTextColour(fg)
            except (RuntimeError, AttributeError):
                pass
        if bg is not None:
            try:
                attr.SetBackgroundColour(bg)
            except (RuntimeError, AttributeError):
                pass

    _apply_style_and_default(rt, apply, flag_names)


def richtext_text_color(rt, color):
    """Set only the text foreground color."""
    richtext_color(rt, color, None)


def richtext_highlight(rt, color):
    """Set the text background color (highlight)."""
    if not _is_alive(rt):
        return
    bg = _to_wx_color(color)
    if bg is None:
        return

    def apply(attr):
        try:
            attr.SetBackgroundColour(bg)
        except (RuntimeError, AttributeError):
            pass

    _apply_style_and_default(rt, apply, ["TEXT_ATTR_BACKGROUND_COLOUR"])


def richtext_clear_highlight(rt):
    """Clear the background highlight (set to white)."""
    richtext_highlight(rt, "#FFFFFF")


def richtext_clear_formatting(rt):
    """Clear all character formatting on the selection."""
    if not _is_alive(rt):
        return
    try:
        attr = _make_rich_text_attr()
        # Set to sensible defaults
        attr.SetFontWeight(wx.FONTWEIGHT_NORMAL)
        attr.SetFontStyle(wx.FONTSTYLE_NORMAL)
        attr.SetFontUnderlined(False)
        try:
            attr.SetFontStrikethrough(False)
        except (RuntimeError, AttributeError):
            pass
        _inject_flags_for_properties(attr, [
            "TEXT_ATTR_FONT_WEIGHT", "TEXT_ATTR_FONT_ITALIC",
            "TEXT_ATTR_FONT_UNDERLINE", "TEXT_ATTR_FONT_STRIKETHROUGH",
        ])
        _apply_style_to_selection(rt, attr)
    except Exception as e:
        _log.debug("Clear formatting failed: %s", e)


# ================================================================
# PARAGRAPH FORMATTING
# ================================================================

def richtext_align(rt, align):
    """Set paragraph alignment.

    Args:
        align: "left", "center", "right", or "justify"
    """
    if not _is_alive(rt):
        return
    align_str = str(align).lower()
    wx_align = wx.TEXT_ALIGNMENT_LEFT
    if align_str == "center":
        wx_align = wx.TEXT_ALIGNMENT_CENTRE
    elif align_str == "right":
        wx_align = wx.TEXT_ALIGNMENT_RIGHT
    elif align_str == "justify":
        wx_align = wx.TEXT_ALIGNMENT_JUSTIFIED

    def apply(attr):
        try:
            attr.SetAlignment(wx_align)
        except (RuntimeError, AttributeError):
            pass

    _apply_style_and_default(rt, apply, ["TEXT_ATTR_ALIGNMENT"])


def richtext_align_left(rt):
    richtext_align(rt, "left")


def richtext_align_center(rt):
    richtext_align(rt, "center")


def richtext_align_right(rt):
    richtext_align(rt, "right")


def richtext_align_justify(rt):
    richtext_align(rt, "justify")


def richtext_indent(rt, level):
    """Set paragraph left indent level.

    Args:
        level: Indent level (0 = no indent, 1 = one tab, 2 = two tabs, etc.)
               Each level is approximately 0.25 inch (360 twips).
    """
    if not _is_alive(rt):
        return
    indent_val = int(level) * 360

    def apply(attr):
        try:
            attr.SetLeftIndent(indent_val, 0)
        except (RuntimeError, AttributeError):
            try:
                attr.SetLeftIndent(indent_val)
            except (RuntimeError, AttributeError):
                pass

    _apply_style_and_default(rt, apply, ["TEXT_ATTR_LEFT_INDENT"])


def richtext_right_indent(rt, indent):
    """Set the right indent (in twips, 1/20 of a point)."""
    if not _is_alive(rt):
        return
    indent_val = int(indent)

    def apply(attr):
        try:
            attr.SetRightIndent(indent_val)
        except (RuntimeError, AttributeError):
            pass

    _apply_style_and_default(rt, apply, ["TEXT_ATTR_RIGHT_INDENT"])


def richtext_line_spacing(rt, spacing):
    """Set line spacing for the paragraph.

    Args:
        spacing: 1.0 = single, 1.5 = 1.5 lines, 2.0 = double
    """
    if not _is_alive(rt):
        return
    # Convert to wx line spacing (10 = single, 15 = 1.5, 20 = double)
    wx_spacing = int(float(spacing) * 10)

    def apply(attr):
        try:
            attr.SetLineSpacing(wx_spacing)
        except (RuntimeError, AttributeError):
            pass

    flags = ["TEXT_ATTR_LINE_SPACING"]
    _apply_style_and_default(rt, apply, flags)


def richtext_paragraph_spacing_before(rt, spacing):
    """Set spacing before the paragraph (in points)."""
    if not _is_alive(rt):
        return

    def apply(attr):
        try:
            attr.SetParagraphSpacingBefore(int(spacing))
        except (RuntimeError, AttributeError):
            pass

    _apply_style_and_default(rt, apply, ["TEXT_ATTR_PARA_SPACING_BEFORE"])


def richtext_paragraph_spacing_after(rt, spacing):
    """Set spacing after the paragraph (in points)."""
    if not _is_alive(rt):
        return

    def apply(attr):
        try:
            attr.SetParagraphSpacingAfter(int(spacing))
        except (RuntimeError, AttributeError):
            pass

    _apply_style_and_default(rt, apply, ["TEXT_ATTR_PARA_SPACING_AFTER"])


def richtext_bullet(rt, style="bullet"):
    """Apply bullet or numbering to the current paragraph(s).

    Args:
        style: "bullet" for bullet points, "number" for numbered list,
               "none" to remove bullets/numbering
    """
    if not _is_alive(rt):
        return
    style_str = str(style).lower()

    def apply(attr):
        try:
            if style_str == "none":
                attr.SetBulletStyle(0)
            elif style_str == "number":
                attr.SetBulletStyle(wx.TEXT_ATTR_BULLET_STYLE_ARABIC)
            elif style_str == "letter":
                attr.SetBulletStyle(wx.TEXT_ATTR_BULLET_STYLE_LETTERS_LOWER)
            elif style_str == "letter_upper":
                attr.SetBulletStyle(wx.TEXT_ATTR_BULLET_STYLE_LETTERS_UPPER)
            elif style_str == "roman":
                attr.SetBulletStyle(wx.TEXT_ATTR_BULLET_STYLE_ROMAN_LOWER)
            elif style_str == "roman_upper":
                attr.SetBulletStyle(wx.TEXT_ATTR_BULLET_STYLE_ROMAN_UPPER)
            elif style_str == "outline":
                attr.SetBulletStyle(wx.TEXT_ATTR_BULLET_STYLE_OUTLINE)
            else:
                # Default: standard bullet
                attr.SetBulletStyle(wx.TEXT_ATTR_BULLET_STYLE_STANDARD)
        except (RuntimeError, AttributeError):
            pass

    _apply_style_and_default(rt, apply, ["TEXT_ATTR_BULLET_STYLE"])


def richtext_remove_bullet(rt):
    """Remove bullet/numbering from the current paragraph(s)."""
    richtext_bullet(rt, "none")


# ================================================================
# HYPERLINKS
# ================================================================

def richtext_insert_hyperlink(rt, url, label=None):
    """Insert a hyperlink at the current cursor position.

    Args:
        url: The URL to link to (e.g., "https://example.com")
        label: Display text for the link. If None, uses the URL.
    """
    if not _is_alive(rt):
        return False
    try:
        display = str(label) if label else str(url)

        # Create a URL style
        url_attr = _make_rich_text_attr()
        url_attr.SetTextColour(wx.Colour(0, 0, 255))
        url_attr.SetFontUnderlined(True)

        url_flags = _TEXT_ATTR_FLAGS.get("TEXT_ATTR_URL", 0)
        url_attr.SetFlags(url_attr.GetFlags() |
                          _TEXT_ATTR_FLAGS.get("TEXT_ATTR_TEXT_COLOUR", 0) |
                          _TEXT_ATTR_FLAGS.get("TEXT_ATTR_FONT_UNDERLINE", 0) |
                          url_flags)

        # Try to set the URL property
        try:
            url_attr.SetURL(str(url))
        except (RuntimeError, AttributeError):
            pass

        # Write the text and apply the style
        start_pos = rt.GetInsertionPoint()
        rt.WriteText(display)
        end_pos = rt.GetInsertionPoint()
        rt.SetStyle(start_pos, end_pos, url_attr)
        return True
    except Exception as e:
        _log.debug("Hyperlink insert failed: %s", e)
        return False


def richtext_make_hyperlink(rt, url):
    """Convert the current selection into a hyperlink."""
    if not _is_alive(rt):
        return False
    start, end = _get_selection_range(rt)
    if start == end:
        return False
    try:
        url_attr = _make_rich_text_attr()
        url_attr.SetTextColour(wx.Colour(0, 0, 255))
        url_attr.SetFontUnderlined(True)
        try:
            url_attr.SetURL(str(url))
        except (RuntimeError, AttributeError):
            pass
        _inject_flags_for_properties(url_attr, [
            "TEXT_ATTR_TEXT_COLOUR", "TEXT_ATTR_FONT_UNDERLINE", "TEXT_ATTR_URL"
        ])
        rt.SetStyle(start, end, url_attr)
        return True
    except (RuntimeError, AttributeError) as e:
        _log.debug("Make hyperlink failed: %s", e)
        return False


# ================================================================
# STYLE STATE QUERIES (for toolbar button states)
# ================================================================

def richtext_is_bold(rt):
    """Check if the current selection (or cursor position) is bold."""
    if not _is_alive(rt):
        return False
    try:
        start, _ = _get_selection_range(rt)
        attr = _get_style_at(rt, start)
        return attr.GetFontWeight() == wx.FONTWEIGHT_BOLD
    except (RuntimeError, AttributeError):
        return False


def richtext_is_italic(rt):
    """Check if the current selection is italic."""
    if not _is_alive(rt):
        return False
    try:
        start, _ = _get_selection_range(rt)
        attr = _get_style_at(rt, start)
        return attr.GetFontStyle() == wx.FONTSTYLE_ITALIC
    except (RuntimeError, AttributeError):
        return False


def richtext_is_underline(rt):
    """Check if the current selection is underlined."""
    if not _is_alive(rt):
        return False
    try:
        start, _ = _get_selection_range(rt)
        attr = _get_style_at(rt, start)
        return bool(attr.GetFontUnderlined())
    except (RuntimeError, AttributeError):
        return False


def richtext_is_strikethrough(rt):
    """Check if the current selection has strikethrough."""
    if not _is_alive(rt):
        return False
    try:
        start, _ = _get_selection_range(rt)
        attr = _get_style_at(rt, start)
        return bool(attr.GetFontStrikethrough())
    except (RuntimeError, AttributeError):
        return False


def richtext_get_font_face(rt):
    """Return the font face name at the current position."""
    if not _is_alive(rt):
        return ""
    try:
        start, _ = _get_selection_range(rt)
        attr = _get_style_at(rt, start)
        return str(attr.GetFontFaceName())
    except (RuntimeError, AttributeError):
        return ""


def richtext_get_font_size(rt):
    """Return the font size at the current position."""
    if not _is_alive(rt):
        return 0
    try:
        start, _ = _get_selection_range(rt)
        attr = _get_style_at(rt, start)
        return int(attr.GetFontSize())
    except (RuntimeError, AttributeError):
        return 0


def richtext_get_text_color(rt):
    """Return the text foreground color as '#rrggbb' string."""
    if not _is_alive(rt):
        return ""
    try:
        start, _ = _get_selection_range(rt)
        attr = _get_style_at(rt, start)
        c = attr.GetTextColour()
        if c and c.IsOk():
            return "#%02x%02x%02x" % (c.Red(), c.Green(), c.Blue())
    except (RuntimeError, AttributeError):
        pass
    return ""


def richtext_get_bg_color(rt):
    """Return the background color as '#rrggbb' string."""
    if not _is_alive(rt):
        return ""
    try:
        start, _ = _get_selection_range(rt)
        attr = _get_style_at(rt, start)
        c = attr.GetBackgroundColour()
        if c and c.IsOk():
            return "#%02x%02x%02x" % (c.Red(), c.Green(), c.Blue())
    except (RuntimeError, AttributeError):
        pass
    return ""


def richtext_get_alignment(rt):
    """Return the paragraph alignment as a string: 'left', 'center', 'right', 'justify'."""
    if not _is_alive(rt):
        return "left"
    try:
        start, _ = _get_selection_range(rt)
        attr = _get_style_at(rt, start)
        align = attr.GetAlignment()
        if align == wx.TEXT_ALIGNMENT_CENTRE:
            return "center"
        elif align == wx.TEXT_ALIGNMENT_RIGHT:
            return "right"
        elif align == wx.TEXT_ALIGNMENT_JUSTIFIED:
            return "justify"
        return "left"
    except (RuntimeError, AttributeError):
        return "left"


# ================================================================
# DEFAULT STYLE MANAGEMENT
# ================================================================

def richtext_set_default_style(rt, face="Arial", size=12, color="black",
                                bg_color=None, bold=False, italic=False,
                                underline=False):
    """Set the default style for the entire control and future typing.

    This is the starting style that new text inherits when no style
    has been explicitly applied.
    """
    if not _is_alive(rt):
        return
    try:
        attr = _make_rich_text_attr()
        attr.SetFontFaceName(str(face))
        attr.SetFontSize(int(size))

        fg = _to_wx_color(color)
        if fg:
            attr.SetTextColour(fg)

        if bg_color:
            bg = _to_wx_color(bg_color)
            if bg:
                attr.SetBackgroundColour(bg)

        attr.SetFontWeight(
            wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL
        )
        attr.SetFontStyle(
            wx.FONTSTYLE_ITALIC if italic else wx.FONTSTYLE_NORMAL
        )
        attr.SetFontUnderlined(bool(underline))

        # Set all relevant flags
        _inject_flags_for_properties(attr, [
            "TEXT_ATTR_FONT_FACE_NAME", "TEXT_ATTR_FONT_SIZE",
            "TEXT_ATTR_TEXT_COLOUR", "TEXT_ATTR_BACKGROUND_COLOUR",
            "TEXT_ATTR_FONT_WEIGHT", "TEXT_ATTR_FONT_ITALIC",
            "TEXT_ATTR_FONT_UNDERLINE",
        ])

        rt.SetDefaultStyle(attr)
        rt.Refresh()
    except (RuntimeError, AttributeError) as e:
        _log.debug("Set default style failed: %s", e)


def richtext_apply_style_to_all(rt, face=None, size=None, color=None,
                                 bg_color=None, bold=None, italic=None,
                                 underline=None, align=None):
    """Apply formatting to the entire document.

    Only sets properties that are not None — pass only what you want
    to change.
    """
    if not _is_alive(rt):
        return
    try:
        attr = _make_rich_text_attr()
        flag_names = []

        if face is not None:
            attr.SetFontFaceName(str(face))
            flag_names.append("TEXT_ATTR_FONT_FACE_NAME")

        if size is not None:
            attr.SetFontSize(int(size))
            flag_names.append("TEXT_ATTR_FONT_SIZE")

        if color is not None:
            fg = _to_wx_color(color)
            if fg:
                attr.SetTextColour(fg)
                flag_names.append("TEXT_ATTR_TEXT_COLOUR")

        if bg_color is not None:
            bg = _to_wx_color(bg_color)
            if bg:
                attr.SetBackgroundColour(bg)
                flag_names.append("TEXT_ATTR_BACKGROUND_COLOUR")

        if bold is not None:
            attr.SetFontWeight(
                wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL
            )
            flag_names.append("TEXT_ATTR_FONT_WEIGHT")

        if italic is not None:
            attr.SetFontStyle(
                wx.FONTSTYLE_ITALIC if italic else wx.FONTSTYLE_NORMAL
            )
            flag_names.append("TEXT_ATTR_FONT_ITALIC")

        if underline is not None:
            attr.SetFontUnderlined(bool(underline))
            flag_names.append("TEXT_ATTR_FONT_UNDERLINE")

        if align is not None:
            align_str = str(align).lower()
            wx_align = wx.TEXT_ALIGNMENT_LEFT
            if align_str == "center":
                wx_align = wx.TEXT_ALIGNMENT_CENTRE
            elif align_str == "right":
                wx_align = wx.TEXT_ALIGNMENT_RIGHT
            elif align_str == "justify":
                wx_align = wx.TEXT_ALIGNMENT_JUSTIFIED
            attr.SetAlignment(wx_align)
            flag_names.append("TEXT_ATTR_ALIGNMENT")

        _inject_flags_for_properties(attr, flag_names)

        # Apply to entire document
        last = rt.GetLastPosition()
        if last > 0:
            rt.SetStyle(0, last, attr)
        rt.SetDefaultStyle(attr)
        rt.Refresh()
    except (RuntimeError, AttributeError) as e:
        _log.debug("Apply style to all failed: %s", e)


# ================================================================
# EDITING ACTIONS
# ================================================================

def richtext_undo(rt):
    if _is_alive(rt):
        _safe(rt.Undo)


def richtext_redo(rt):
    if _is_alive(rt):
        _safe(rt.Redo)


def richtext_can_undo(rt):
    if not _is_alive(rt):
        return False
    try:
        return bool(rt.CanUndo())
    except (RuntimeError, AttributeError):
        return False


def richtext_can_redo(rt):
    if not _is_alive(rt):
        return False
    try:
        return bool(rt.CanRedo())
    except (RuntimeError, AttributeError):
        return False


def richtext_cut(rt):
    if _is_alive(rt):
        _safe(rt.Cut)


def richtext_copy(rt):
    if _is_alive(rt):
        _safe(rt.Copy)


def richtext_paste(rt):
    if _is_alive(rt):
        _safe(rt.Paste)


def richtext_delete(rt):
    if _is_alive(rt):
        _safe(rt.DeleteSelection)


def richtext_select_word(rt):
    """Select the word at the current cursor position."""
    if not _is_alive(rt):
        return
    try:
        pos = rt.GetInsertionPoint()
        start = rt.WordStartPosition(pos, True)
        end = rt.WordEndPosition(pos, True)
        rt.SetSelection(start, end)
    except (RuntimeError, AttributeError):
        pass


def richtext_select_line(rt):
    """Select the current line."""
    if not _is_alive(rt):
        return
    try:
        pos = rt.GetInsertionPoint()
        line = rt.PositionToLine(pos)
        start = rt.GetLineStartPos(line)
        end = rt.GetLineEndPos(line)
        rt.SetSelection(start, end)
    except (RuntimeError, AttributeError):
        pass


def richtext_select_paragraph(rt):
    """Select the current paragraph."""
    if not _is_alive(rt):
        return
    start, end = _get_selection_range(rt)
    para_start, para_end = _get_paragraph_range(rt, start)
    if para_start != para_end:
        rt.SetSelection(para_start, para_end)


# ================================================================
# FILE OPERATIONS
# ================================================================

def richtext_save(rt, filepath, format="rtf"):
    """Save the document to a file.

    Args:
        rt: RichTextCtrl
        filepath: Output file path
        format: "rtf", "html", "txt", or "xml"

    Returns:
        True on success, False on failure
    """
    if not _is_alive(rt):
        return False
    fmt = str(format).lower()
    wx_fmt = rt_mod.RICHTEXT_TYPE_RTF
    if fmt == "html":
        wx_fmt = rt_mod.RICHTEXT_TYPE_HTML
    elif fmt == "txt":
        wx_fmt = rt_mod.RICHTEXT_TYPE_TEXT
    elif fmt == "xml":
        if hasattr(rt_mod, "RICHTEXT_TYPE_XML"):
            wx_fmt = rt_mod.RICHTEXT_TYPE_XML

    try:
        rt.Freeze()
        result = bool(rt.SaveFile(str(filepath), wx_fmt))
        return result
    except Exception as e:
        _log.debug("Save failed: %s", e)
        return False
    finally:
        _safe(rt.Thaw)


def richtext_load(rt, filepath, format="rtf"):
    """Load a document from a file.

    Args:
        rt: RichTextCtrl
        filepath: Input file path
        format: "rtf", "html", "txt", or "xml"

    Returns:
        True on success, False on failure
    """
    if not _is_alive(rt):
        return False
    if not os.path.exists(str(filepath)):
        return False

    fmt = str(format).lower()
    wx_fmt = rt_mod.RICHTEXT_TYPE_RTF
    if fmt == "html":
        wx_fmt = rt_mod.RICHTEXT_TYPE_HTML
    elif fmt == "txt":
        wx_fmt = rt_mod.RICHTEXT_TYPE_TEXT
    elif fmt == "xml":
        if hasattr(rt_mod, "RICHTEXT_TYPE_XML"):
            wx_fmt = rt_mod.RICHTEXT_TYPE_XML

    try:
        rt.Freeze()
        result = bool(rt.LoadFile(str(filepath), wx_fmt))
        return result
    except Exception as e:
        _log.debug("Load failed: %s", e)
        return False
    finally:
        _safe(rt.Thaw)


# ================================================================
# SEARCH & REPLACE
# ================================================================

def richtext_find(rt, text, match_case=False, wrap=True):
    """Find text in the document.

    Args:
        rt: RichTextCtrl
        text: Search string
        match_case: If True, case-sensitive search
        wrap: If True, wrap around when reaching the end

    Returns:
        True if found, False if not found
    """
    if not _is_alive(rt) or not text:
        return False
    try:
        content = rt.GetValue()
        search_text = str(text) if match_case else str(text).lower()
        content_search = content if match_case else content.lower()

        pos = rt.GetInsertionPoint()

        # Search forward from current position
        idx = content_search.find(search_text, pos)

        # Wrap around if not found and wrap is enabled
        if idx == -1 and wrap:
            idx = content_search.find(search_text, 0)

        if idx != -1:
            rt.SetSelection(idx, idx + len(text))
            rt.ShowPosition(idx)
            return True
        return False
    except (RuntimeError, AttributeError):
        return False


def richtext_find_next(rt, text, match_case=False):
    """Find the next occurrence of text (continues from current selection)."""
    if not _is_alive(rt) or not text:
        return False
    try:
        content = rt.GetValue()
        search_text = str(text) if match_case else str(text).lower()
        content_search = content if match_case else content.lower()

        # Start searching after the current selection end
        _, sel_end = _get_selection_range(rt)
        idx = content_search.find(search_text, sel_end)

        # Wrap around
        if idx == -1:
            idx = content_search.find(search_text, 0)

        if idx != -1:
            rt.SetSelection(idx, idx + len(text))
            rt.ShowPosition(idx)
            return True
        return False
    except (RuntimeError, AttributeError):
        return False


def richtext_replace(rt, old_text, new_text, match_case=False):
    """Replace the currently selected occurrence of old_text with new_text.

    Returns 1 if replaced, 0 if not.
    """
    if not _is_alive(rt) or not old_text:
        return 0
    try:
        start, end = _get_selection_range(rt)
        if start == end:
            return 0
        content = rt.GetValue()
        selected = content[start:end]
        compare_old = str(old_text) if match_case else str(old_text).lower()
        compare_sel = selected if match_case else selected.lower()

        if compare_sel == compare_old:
            rt.Replace(start, end, str(new_text))
            # Select the replacement text
            new_end = start + len(str(new_text))
            rt.SetSelection(start, new_end)
            return 1
        return 0
    except (RuntimeError, AttributeError):
        return 0


def richtext_replace_all(rt, old_text, new_text, match_case=False):
    """Replace all occurrences of old_text with new_text.

    Uses wx.RichTextCtrl's Replace() method to preserve formatting
    where possible.

    Returns the number of replacements made.
    """
    if not _is_alive(rt) or not old_text:
        return 0
    try:
        content = rt.GetValue()
        search_text = str(old_text) if match_case else str(old_text).lower()
        content_search = content if match_case else content.lower()

        count = 0
        pos = 0
        while True:
            idx = content_search.find(search_text, pos)
            if idx == -1:
                break
            # Replace this occurrence
            end = idx + len(old_text)
            rt.Replace(idx, end, str(new_text))
            count += 1
            # Move past the replacement
            pos = idx + len(str(new_text))
            # Re-read content since it changed
            content = rt.GetValue()
            if not match_case:
                content_search = content.lower()
            else:
                content_search = content

        if count > 0:
            rt.Refresh()
        return count
    except (RuntimeError, AttributeError) as e:
        _log.debug("Replace all failed: %s", e)
        return 0


# ================================================================
# IMAGES
# ================================================================

def richtext_insert_image(rt, filepath, width=0, height=0):
    """Insert an image at the current cursor position.

    Args:
        rt: RichTextCtrl
        filepath: Path to the image file
        width: Desired width (0 = natural size)
        height: Desired height (0 = natural size)

    Returns:
        True on success, False on failure
    """
    if not _is_alive(rt) or not os.path.exists(str(filepath)):
        return False
    try:
        bmp = wx.Bitmap(str(filepath), wx.BITMAP_TYPE_ANY)
        if not bmp.IsOk():
            return False

        if width > 0 and height > 0:
            img = bmp.ConvertToImage().Scale(
                int(width), int(height), wx.IMAGE_QUALITY_HIGH
            )
            bmp = wx.Bitmap(img)
        elif width > 0:
            # Scale proportionally based on width
            old_h = bmp.GetHeight()
            old_w = bmp.GetWidth()
            if old_w > 0:
                ratio = float(width) / old_w
                new_h = int(old_h * ratio)
                img = bmp.ConvertToImage().Scale(
                    int(width), new_h, wx.IMAGE_QUALITY_HIGH
                )
                bmp = wx.Bitmap(img)
        elif height > 0:
            old_h = bmp.GetHeight()
            old_w = bmp.GetWidth()
            if old_h > 0:
                ratio = float(height) / old_h
                new_w = int(old_w * ratio)
                img = bmp.ConvertToImage().Scale(
                    new_w, int(height), wx.IMAGE_QUALITY_HIGH
                )
                bmp = wx.Bitmap(img)

        rt.WriteImage(bmp)
        return True
    except (RuntimeError, AttributeError, Exception) as e:
        _log.debug("Image insert failed: %s", e)
        return False


# ================================================================
# PRINTING
# ================================================================

def richtext_print(rt):
    """Print the document using the system print dialog."""
    if not _is_alive(rt):
        return False
    try:
        prt = rt_mod.RichTextPrinting()
        prt.SetRichTextBuffer(rt.GetBuffer())
        prt.PrintPrompt()
        return True
    except (RuntimeError, AttributeError) as e:
        _log.debug("Print failed: %s", e)
        return False


def richtext_print_preview(rt):
    """Show a print preview of the document."""
    if not _is_alive(rt):
        return False
    try:
        prt = rt_mod.RichTextPrinting()
        prt.SetRichTextBuffer(rt.GetBuffer())
        prt.PreviewPrompt()
        return True
    except (RuntimeError, AttributeError) as e:
        _log.debug("Print preview failed: %s", e)
        return False


def richtext_page_setup(rt):
    """Show the page setup dialog."""
    if not _is_alive(rt):
        return False
    try:
        prt = rt_mod.RichTextPrinting()
        prt.SetRichTextBuffer(rt.GetBuffer())
        prt.PageSetup()
        return True
    except (RuntimeError, AttributeError) as e:
        _log.debug("Page setup failed: %s", e)
        return False


# ================================================================
# EVENT CALLBACKS
# ================================================================

def richtext_on_change(rt, callback):
    """Bind a callback for text content changes.

    Callback signature: callback(rt)
    """
    if not _is_alive(rt) or not callable(callback):
        return

    def handler(evt, _rt=rt, _cb=callback):
        if _is_alive(_rt):
            try:
                _cb(_rt)
            except Exception as e:
                _log.debug("Change callback error: %s", e)
        evt.Skip()

    try:
        rt.Bind(wx.EVT_TEXT, handler)
    except (RuntimeError, AttributeError):
        pass


def richtext_on_cursor(rt, callback):
    """Bind a callback for cursor movement and selection changes.

    Callback signature: callback(rt, line, col)
    """
    if not _is_alive(rt) or not callable(callback):
        return

    def handler(evt, _rt=rt, _cb=callback):
        if _is_alive(_rt):
            try:
                line, col = richtext_get_cursor(_rt)
                _cb(_rt, line, col)
            except Exception as e:
                _log.debug("Cursor callback error: %s", e)
        evt.Skip()

    # RichTextCtrl uses EVT_RICHTEXT_SELECTION_CHANGED for selection changes
    if hasattr(rt_mod, "EVT_RICHTEXT_SELECTION_CHANGED"):
        try:
            rt.Bind(rt_mod.EVT_RICHTEXT_SELECTION_CHANGED, handler)
        except (RuntimeError, AttributeError):
            pass
    # Also bind key/mouse events for cursor movement
    try:
        rt.Bind(wx.EVT_KEY_UP, handler)
    except (RuntimeError, AttributeError):
        pass
    try:
        rt.Bind(wx.EVT_LEFT_UP, handler)
    except (RuntimeError, AttributeError):
        pass


def richtext_on_selection_change(rt, callback):
    """Bind a callback specifically for selection changes.

    Callback signature: callback(rt, start, end)
    """
    if not _is_alive(rt) or not callable(callback):
        return

    def handler(evt, _rt=rt, _cb=callback):
        if _is_alive(_rt):
            try:
                start, end = _get_selection_range(_rt)
                _cb(_rt, start, end)
            except Exception as e:
                _log.debug("Selection callback error: %s", e)
        evt.Skip()

    if hasattr(rt_mod, "EVT_RICHTEXT_SELECTION_CHANGED"):
        try:
            rt.Bind(rt_mod.EVT_RICHTEXT_SELECTION_CHANGED, handler)
        except (RuntimeError, AttributeError):
            pass


def richtext_on_style_changed(rt, callback):
    """Bind a callback for style changes at the cursor.

    Callback signature: callback(rt)
    Useful for updating toolbar button states (bold/italic/underline).
    """
    if not _is_alive(rt) or not callable(callback):
        return

    def handler(evt, _rt=rt, _cb=callback):
        if _is_alive(_rt):
            try:
                _cb(_rt)
            except Exception as e:
                _log.debug("Style change callback error: %s", e)
        evt.Skip()

    # Bind both selection changes and character events
    if hasattr(rt_mod, "EVT_RICHTEXT_SELECTION_CHANGED"):
        try:
            rt.Bind(rt_mod.EVT_RICHTEXT_SELECTION_CHANGED, handler)
        except (RuntimeError, AttributeError):
            pass
    if hasattr(rt_mod, "EVT_RICHTEXT_CHARACTER"):
        try:
            rt.Bind(rt_mod.EVT_RICHTEXT_CHARACTER, handler)
        except (RuntimeError, AttributeError):
            pass


# ================================================================
# FORMATTING TOOLBAR BUILDER
# ================================================================

def richtext_build_toolbar(parent, rt, icons_only=False):
    """Build a formatting toolbar with standard word-processor buttons.

    Creates: Bold, Italic, Underline, Strikethrough | Align Left,
    Align Center, Align Right, Align Justify | Bullet List, Numbered List |
    Font Size Increase, Font Size Decrease | Clear Formatting

    Args:
        parent: wx.Window parent for the toolbar
        rt: RichTextCtrl to control
        icons_only: If True, use short text labels instead of full names

    Returns:
        wx.ToolBar instance
    """
    if not _is_alive(parent) or not isinstance(parent, wx.Frame):
        return None

    tb = parent.CreateToolBar()

    def _btn(label, tooltip, callback):
        b = wx.Button(tb, label=label)
        b.SetToolTip(wx.ToolTip(tooltip))
        b.Bind(wx.EVT_BUTTON, lambda e: callback())
        tb.AddControl(b)
        return b

    # Character formatting group
    _btn("B" if icons_only else "Bold", "Bold (Ctrl+B)",
         lambda: richtext_bold(rt))
    _btn("I" if icons_only else "Italic", "Italic (Ctrl+I)",
         lambda: richtext_italic(rt))
    _btn("U" if icons_only else "Underline", "Underline (Ctrl+U)",
         lambda: richtext_underline(rt))
    _btn("S" if icons_only else "Strike", "Strikethrough",
         lambda: richtext_strikethrough(rt))

    tb.AddSeparator()

    # Alignment group
    _btn("L" if icons_only else "Left", "Align Left",
         lambda: richtext_align_left(rt))
    _btn("C" if icons_only else "Center", "Align Center",
         lambda: richtext_align_center(rt))
    _btn("R" if icons_only else "Right", "Align Right",
         lambda: richtext_align_right(rt))
    _btn("J" if icons_only else "Justify", "Align Justify",
         lambda: richtext_align_justify(rt))

    tb.AddSeparator()

    # List group
    _btn("•" if icons_only else "Bullet", "Bullet List",
         lambda: richtext_bullet(rt, "bullet"))
    _btn("1." if icons_only else "Number", "Numbered List",
         lambda: richtext_bullet(rt, "number"))

    tb.AddSeparator()

    # Font size group
    _btn("A+" if icons_only else "Font+", "Increase Font Size",
         lambda: richtext_font_increase(rt))
    _btn("A-" if icons_only else "Font-", "Decrease Font Size",
         lambda: richtext_font_decrease(rt))

    tb.AddSeparator()

    # Clear formatting
    _btn("X" if icons_only else "Clear", "Clear Formatting",
         lambda: richtext_clear_formatting(rt))

    tb.Realize()
    return tb


# ================================================================
# UTILITY: GET AVAILABLE FONT NAMES
# ================================================================

def richtext_get_font_names():
    """Return a list of available system font face names."""
    try:
        ef = wx.FontEnumerator()
        ef.EnumerateFacenames()
        return sorted(ef.GetFacenames())
    except Exception:
        # Fallback: return common fonts
        return [
            "Arial", "Calibri", "Cambria", "Comic Sans MS",
            "Courier New", "Georgia", "Helvetica", "Impact",
            "Lucida Console", "Palatino", "Tahoma", "Times New Roman",
            "Trebuchet MS", "Verdana",
        ]


def richtext_get_common_font_names():
    """Return a curated list of common fonts (guaranteed to exist)."""
    return [
        "Arial", "Calibri", "Cambria", "Comic Sans MS",
        "Courier New", "Georgia", "Helvetica", "Impact",
        "Lucida Console", "Palatino", "Tahoma", "Times New Roman",
        "Trebuchet MS", "Verdana",
    ]


# ================================================================
# UTILITY: GET STANDARD FONT SIZES
# ================================================================

def richtext_get_standard_sizes():
    """Return a list of standard font sizes (in points)."""
    return [8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 32, 36, 48, 72]


# ================================================================
# MODULE STATUS
# ================================================================

def is_available():
    """Check if wx.richtext is available."""
    return _HAS_RICHTEXT


def get_version():
    """Return the module version string."""
    return "2.0.0"


# ================================================================
# SELF-TEST
# ================================================================

def _self_test():
    """Print module status and available features."""
    print("=== pylua_richtext Self-Test ===")
    print(f"Version: {get_version()}")
    print(f"wx.richtext available: {_HAS_RICHTEXT}")
    print(f"Available TEXT_ATTR flags: {len(_TEXT_ATTR_FLAGS)}")
    for name in sorted(_TEXT_ATTR_FLAGS.keys()):
        print(f"  - {name}")
    print()
    print("Public API functions:")
    funcs = [name for name in dir() if name.startswith("richtext_")]
    for f in sorted(funcs):
        print(f"  - {f}")
    print(f"\nTotal: {len(funcs)} public functions")
    print("=== Self-test complete ===")


if __name__ == "__main__":
    _self_test()
