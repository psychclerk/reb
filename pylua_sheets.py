"""
pylua_sheets.py - Spreadsheet / DataGrid widget module for PyLua GUI

Provides a professional-grade data grid with:
  - Editable cells (text, numeric)
  - Row/column headers (auto-numbered, resizable)
  - Cell selection (single, range, row, column)
  - Copy/paste (tab-separated, Excel-compatible)
  - Column auto-sizing
  - Sortable columns
  - CSV import/export
  - Formula evaluation (=A1+B2, =SUM(A1:A10), =AVG(B1:B5), etc.)
  - Find & replace
  - Frozen header row
  - Scrollable (thousands of rows)
  - Cell formatting (alignment, color hints)

Usage from PyLua:
    import pylua_sheets as sheets
    grid = sheets.datagrid(parent, 10, 5)   # 10 rows, 5 cols
    sheets.set_cell(grid, 0, 0, "Hello")
    val = sheets.get_cell(grid, 0, 0)
    sheets.load_csv(grid, "data.csv")
    sheets.save_csv(grid, "output.csv")

Requires: wxPython 4.x
"""
import wx
import wx.grid as gridlib
import os
import csv
import io
import re
import logging

_log = logging.getLogger("pylua_sheets")


# ================================================================
# Liveness guard
# ================================================================

def _is_alive(g):
    if g is None:
        return False
    try:
        if isinstance(g, wx.Window):
            g.GetId()
            return True
        return True
    except (RuntimeError, AttributeError):
        return False


def _safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (RuntimeError, AttributeError, TypeError, ValueError) as e:
        _log.debug("safe call failed: %s", e)
        return None


# ================================================================
# DataGrid creation
# ================================================================

def datagrid(parent, rows=10, cols=5, name=""):
    """Create a data grid widget.

    Args:
        parent: wx.Window parent
        rows: Initial number of rows (can grow dynamically)
        cols: Number of columns
        name: Internal name

    Returns:
        wx.grid.Grid instance
    """
    g = gridlib.Grid(parent, name=str(name))
    g.CreateGrid(int(rows), int(cols))

    # Label appearance
    g.SetLabelFont(wx.Font(10, wx.FONTFAMILY_DEFAULT,
                           wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD))
    g.SetColLabelSize(28)
    g.SetRowLabelSize(50)
    g.SetDefaultColSize(100, resizeExistingCols=True)
    g.SetDefaultRowSize(22, resizeExistingRows=True)

    # Grid appearance
    g.SetGridLineColour(wx.Colour(200, 200, 200))
    g.SetCellHighlightColour(wx.Colour(100, 150, 255))
    g.SetCellHighlightPenWidth(2)
    g.SetCellHighlightROPenWidth(2)

    # Default cell font
    g.SetDefaultCellFont(wx.Font(10, wx.FONTFAMILY_MODERN,
                                 wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL))
    g.SetDefaultCellAlignment(wx.ALIGN_LEFT, wx.ALIGN_CENTRE)

    # Enable editing
    g.EnableEditing(True)
    g.EnableGridLines(True)

    # Auto size columns to label
    g.AutoSizeColumns()
    g.AutoSizeRows()

    # Store formula cache on the grid object
    g._pylua_formulas = {}
    g._pylua_auto_recalc = True

    return g


# ================================================================
# Cell access
# ================================================================

def get_cell(grid, row, col):
    """Get cell value as a string."""
    if not _is_alive(grid):
        return ""
    r, c = int(row), int(col)
    n_rows = grid.GetNumberRows()
    n_cols = grid.GetNumberCols()
    if r < 0 or r >= n_rows or c < 0 or c >= n_cols:
        return ""
    return grid.GetCellValue(r, c)


def set_cell(grid, row, col, value):
    """Set cell value (string)."""
    if not _is_alive(grid):
        return
    r, c = int(row), int(col)
    n_rows = grid.GetNumberRows()
    n_cols = grid.GetNumberCols()
    if r >= n_rows:
        append_rows(grid, r - n_rows + 1)
    if c >= n_cols:
        append_cols(grid, c - n_cols + 1)
    grid.SetCellValue(r, c, str(value))
    _recalc_if_needed(grid)


def get_cell_float(grid, row, col, default=0.0):
    """Get cell value as float, or default if not numeric."""
    val = get_cell(grid, row, col)
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def get_cell_int(grid, row, col, default=0):
    """Get cell value as int, or default if not numeric."""
    val = get_cell(grid, row, col)
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def clear_cell(grid, row, col):
    """Clear a single cell."""
    if _is_alive(grid):
        grid.SetCellValue(int(row), int(col), "")
        _recalc_if_needed(grid)


def clear_all(grid):
    """Clear all cells."""
    if not _is_alive(grid):
        return
    n_rows = grid.GetNumberRows()
    n_cols = grid.GetNumberCols()
    for r in range(n_rows):
        for c in range(n_cols):
            grid.SetCellValue(r, c, "")
    if hasattr(grid, "_pylua_formulas"):
        grid._pylua_formulas.clear()


# ================================================================
# Row/Column management
# ================================================================

def append_rows(grid, count=1):
    """Append count rows to the grid."""
    if not _is_alive(grid):
        return
    grid.AppendRows(int(count))


def append_cols(grid, count=1):
    """Append count columns to the grid."""
    if not _is_alive(grid):
        return
    grid.AppendCols(int(count))


def insert_row(grid, pos, count=1):
    """Insert rows at the given position."""
    if _is_alive(grid):
        grid.InsertRows(int(pos), int(count))


def insert_col(grid, pos, count=1):
    """Insert columns at the given position."""
    if _is_alive(grid):
        grid.InsertCols(int(pos), int(count))


def delete_rows(grid, pos, count=1):
    """Delete rows starting at pos."""
    if _is_alive(grid):
        grid.DeleteRows(int(pos), int(count))


def delete_cols(grid, pos, count=1):
    """Delete columns starting at pos."""
    if _is_alive(grid):
        grid.DeleteCols(int(pos), int(count))


def set_row_count(grid, count):
    """Set total number of rows (grow or shrink)."""
    if not _is_alive(grid):
        return
    current = grid.GetNumberRows()
    target = int(count)
    if target > current:
        grid.AppendRows(target - current)
    elif target < current:
        grid.DeleteRows(target, current - target)


def set_col_count(grid, count):
    """Set total number of columns (grow or shrink)."""
    if not _is_alive(grid):
        return
    current = grid.GetNumberCols()
    target = int(count)
    if target > current:
        grid.AppendCols(target - current)
    elif target < current:
        grid.DeleteCols(target, current - target)


def get_row_count(grid):
    """Return the number of rows."""
    if not _is_alive(grid):
        return 0
    return grid.GetNumberRows()


def get_col_count(grid):
    """Return the number of columns."""
    if not _is_alive(grid):
        return 0
    return grid.GetNumberCols()


# ================================================================
# Headers
# ================================================================

def set_col_label(grid, col, label):
    """Set a column header label."""
    if _is_alive(grid):
        grid.SetColLabelValue(int(col), str(label))


def get_col_label(grid, col):
    """Get a column header label."""
    if not _is_alive(grid):
        return ""
    return grid.GetColLabelValue(int(col)) or ""


def set_row_label(grid, row, label):
    """Set a row header label."""
    if _is_alive(grid):
        grid.SetRowLabelValue(int(row), str(label))


def get_row_label(grid, row):
    """Get a row header label."""
    if not _is_alive(grid):
        return ""
    return grid.GetRowLabelValue(int(row)) or ""


def set_col_labels(grid, labels):
    """Set all column labels from a list."""
    if not _is_alive(grid):
        return
    for i, label in enumerate(labels):
        if i < grid.GetNumberCols():
            grid.SetColLabelValue(i, str(label))


def get_col_labels(grid):
    """Return all column labels as a list."""
    if not _is_alive(grid):
        return []
    return [grid.GetColLabelValue(i) or "" for i in range(grid.GetNumberCols())]


# ================================================================
# Column sizing
# ================================================================

def set_col_width(grid, col, width):
    if _is_alive(grid):
        grid.SetColSize(int(col), int(width))


def get_col_width(grid, col):
    if not _is_alive(grid):
        return 0
    return grid.GetColSize(int(col))


def autosize_cols(grid):
    """Auto-size all columns to fit their content."""
    if _is_alive(grid):
        grid.AutoSizeColumns()


def autosize_rows(grid):
    """Auto-size all rows to fit their content."""
    if _is_alive(grid):
        grid.AutoSizeRows()


def set_default_col_width(grid, width):
    if _is_alive(grid):
        grid.SetDefaultColSize(int(width), resizeExistingCols=True)


# ================================================================
# Selection
# ================================================================

def get_selection(grid):
    """Return (top_row, left_col, bottom_row, right_col) of current selection,
    or None if nothing selected."""
    if not _is_alive(grid):
        return None
    try:
        sel = grid.GetSelectionBlockTopLeft()
        sel_br = grid.GetSelectionBlockBottomRight()
        if sel and sel_br:
            tl = sel[0]
            br = sel_br[0]
            return (tl[0], tl[1], br[0], br[1])
        # Single cell selection
        row = grid.GetGridCursorRow()
        col = grid.GetGridCursorCol()
        return (row, col, row, col)
    except (RuntimeError, AttributeError, IndexError):
        return None


def select_cell(grid, row, col):
    if _is_alive(grid):
        grid.SetGridCursor(int(row), int(col))
        grid.SelectBlock(int(row), int(col), int(row), int(col))


def select_range(grid, r1, c1, r2, c2):
    if _is_alive(grid):
        grid.SelectBlock(int(r1), int(c1), int(r2), int(c2))


def select_all(grid):
    if _is_alive(grid):
        grid.SelectAll()


def select_row(grid, row):
    if _is_alive(grid):
        grid.SelectRow(int(row))


def select_col(grid, col):
    if _is_alive(grid):
        grid.SelectCol(int(col))


def get_cursor_row(grid):
    if not _is_alive(grid):
        return 0
    return grid.GetGridCursorRow()


def get_cursor_col(grid):
    if not _is_alive(grid):
        return 0
    return grid.GetGridCursorCol()


# ================================================================
# Clipboard (copy/paste)
# ================================================================

def copy_selection(grid):
    """Copy the current selection to clipboard as tab-separated text."""
    if not _is_alive(grid):
        return ""
    sel = get_selection(grid)
    if sel is None:
        return ""
    r1, c1, r2, c2 = sel
    lines = []
    for r in range(r1, r2 + 1):
        cells = []
        for c in range(c1, c2 + 1):
            cells.append(grid.GetCellValue(r, c))
        lines.append("\t".join(cells))
    text = "\n".join(lines)
    try:
        if wx.TheClipboard.Open():
            wx.TheClipboard.SetData(wx.TextDataObject(text))
            wx.TheClipboard.Close()
    except (RuntimeError, AttributeError):
        pass
    return text


def paste_to_cursor(grid):
    """Paste tab-separated text from clipboard at the cursor position."""
    if not _is_alive(grid):
        return 0
    text = ""
    try:
        if wx.TheClipboard.Open():
            data = wx.TextDataObject()
            ok = wx.TheClipboard.GetData(data)
            wx.TheClipboard.Close()
            if ok:
                text = data.GetText()
    except (RuntimeError, AttributeError):
        return 0
    if not text:
        return 0

    row = grid.GetGridCursorRow()
    col = grid.GetGridCursorCol()
    lines = text.strip().split("\n")
    pasted = 0
    for dr, line in enumerate(lines):
        cells = line.split("\t")
        r = row + dr
        # Grow rows if needed
        if r >= grid.GetNumberRows():
            grid.AppendRows(r - grid.GetNumberRows() + 1)
        for dc, val in enumerate(cells):
            c = col + dc
            if c >= grid.GetNumberCols():
                grid.AppendCols(c - grid.GetNumberCols() + 1)
            grid.SetCellValue(r, c, val)
            pasted += 1
    _recalc_if_needed(grid)
    return pasted


# ================================================================
# CSV import / export
# ================================================================

def load_csv(grid, filepath, delimiter=",", has_header=True):
    """Load a CSV file into the grid.

    Args:
        grid: DataGrid instance
        filepath: Path to CSV file
        delimiter: Column delimiter (default: comma)
        has_header: If True, first row is treated as column labels

    Returns:
        Number of data rows loaded, or -1 on error
    """
    if not _is_alive(grid):
        return -1
    try:
        with open(filepath, "r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f, delimiter=delimiter)
            rows_data = list(reader)
    except Exception as e:
        _log.debug("CSV load failed: %s", e)
        try:
            with open(filepath, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f, delimiter=delimiter)
                rows_data = list(reader)
        except Exception as e2:
            _log.debug("CSV load (BOM) failed: %s", e2)
            return -1

    if not rows_data:
        return 0

    # Clear existing data
    clear_all(grid)

    # Determine dimensions
    max_cols = max(len(row) for row in rows_data)
    n_rows = len(rows_data)

    # Ensure grid has enough rows and columns
    if grid.GetNumberRows() < n_rows:
        grid.AppendRows(n_rows - grid.GetNumberRows())
    if grid.GetNumberCols() < max_cols:
        grid.AppendCols(max_cols - grid.GetNumberCols())

    # Load data
    start_row = 0
    if has_header and n_rows > 0:
        for c, val in enumerate(rows_data[0]):
            if c < grid.GetNumberCols():
                grid.SetColLabelValue(c, str(val))
        start_row = 1

    data_rows = 0
    for r in range(start_row, n_rows):
        for c, val in enumerate(rows_data[r]):
            if c < grid.GetNumberCols():
                grid.SetCellValue(r - start_row, c, str(val))
        data_rows += 1

    grid.AutoSizeColumns()
    return data_rows


def save_csv(grid, filepath, delimiter=",", include_header=True):
    """Save the grid contents to a CSV file.

    Args:
        grid: DataGrid instance
        filepath: Output file path
        delimiter: Column delimiter
        include_header: If True, write column labels as first row

    Returns:
        True on success, False on failure
    """
    if not _is_alive(grid):
        return False
    try:
        n_rows = grid.GetNumberRows()
        n_cols = grid.GetNumberCols()
        with open(filepath, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, delimiter=delimiter)
            if include_header:
                headers = []
                for c in range(n_cols):
                    label = grid.GetColLabelValue(c) or ""
                    headers.append(label)
                writer.writerow(headers)
            for r in range(n_rows):
                row_data = []
                for c in range(n_cols):
                    row_data.append(grid.GetCellValue(r, c))
                writer.writerow(row_data)
        return True
    except Exception as e:
        _log.debug("CSV save failed: %s", e)
        return False


# ================================================================
# Sorting
# ================================================================

def sort_by_col(grid, col, ascending=True):
    """Sort all rows by the values in the given column.

    Numeric values sort numerically; non-numeric sort alphabetically.
    """
    if not _is_alive(grid):
        return
    n_rows = grid.GetNumberRows()
    n_cols = grid.GetNumberCols()
    target_col = int(col)

    # Collect rows
    rows_data = []
    for r in range(n_rows):
        row_vals = [grid.GetCellValue(r, c) for c in range(n_cols)]
        rows_data.append(row_vals)

    # Sort key: try numeric, fall back to string
    def sort_key(row):
        val = row[target_col] if target_col < len(row) else ""
        try:
            return (0, float(val))
        except (ValueError, TypeError):
            return (1, str(val).lower())

    rows_data.sort(key=sort_key, reverse=not ascending)

    # Write back
    for r in range(n_rows):
        for c in range(n_cols):
            grid.SetCellValue(r, c, rows_data[r][c])


# ================================================================
# Cell formatting
# ================================================================

def set_cell_align(grid, row, col, align="left"):
    """Set cell alignment: 'left', 'center', 'right'."""
    if not _is_alive(grid):
        return
    a = str(align).lower()
    h = wx.ALIGN_LEFT
    if a == "center":
        h = wx.ALIGN_CENTRE
    elif a == "right":
        h = wx.ALIGN_RIGHT
    grid.SetCellAlignment(int(row), int(col), h, wx.ALIGN_CENTRE)


def set_cell_color(grid, row, col, fg_color=None, bg_color=None):
    """Set cell text color and/or background color."""
    if not _is_alive(grid):
        return
    r, c = int(row), int(col)
    if fg_color:
        col_obj = _parse_color(fg_color)
        if col_obj:
            grid.SetCellTextColour(r, c, col_obj)
    if bg_color:
        col_obj = _parse_color(bg_color)
        if col_obj:
            grid.SetCellBackgroundColour(r, c, col_obj)


def set_cell_font(grid, row, col, face="Arial", size=10, bold=False, italic=False):
    """Set cell font properties."""
    if not _is_alive(grid):
        return
    weight = wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL
    style = wx.FONTSTYLE_ITALIC if italic else wx.FONTSTYLE_NORMAL
    font = wx.Font(int(size), wx.FONTFAMILY_DEFAULT, style, weight,
                   faceName=str(face))
    grid.SetCellFont(int(row), int(col), font)


def set_cell_readonly(grid, row, col, readonly=True):
    """Set a cell to read-only."""
    if _is_alive(grid):
        grid.SetReadOnly(int(row), int(col), bool(readonly))


def set_col_readonly(grid, col, readonly=True):
    """Set an entire column to read-only."""
    if not _is_alive(grid):
        return
    for r in range(grid.GetNumberRows()):
        grid.SetReadOnly(r, int(col), bool(readonly))


def _parse_color(color_str):
    """Parse a color string into wx.Colour."""
    if color_str is None:
        return None
    if isinstance(color_str, wx.Colour):
        return color_str
    s = str(color_str).strip()
    if not s:
        return None
    sl = s.lower()
    named = {
        "black": "#000000", "white": "#FFFFFF", "red": "#FF0000",
        "green": "#008000", "blue": "#0000FF", "yellow": "#FFFF00",
        "cyan": "#00FFFF", "magenta": "#FF00FF", "gray": "#808080",
        "grey": "#808080", "orange": "#FFA500",
        "lightgray": "#D3D3D3", "darkgray": "#404040",
        "lightblue": "#ADD8E6", "lightgreen": "#90EE90",
        "lightyellow": "#FFFFE0",
    }
    if sl in named:
        s = named[sl]
        sl = s.lower()
    body = s[1:] if s.startswith("#") else s
    body = body.lower()
    if len(body) == 6 and all(ch in "0123456789abcdef" for ch in body):
        try:
            return wx.Colour(int(body[0:2], 16),
                             int(body[2:4], 16),
                             int(body[4:6], 16))
        except (ValueError, TypeError):
            return None
    try:
        c = wx.Colour(sl)
        if c.IsOk():
            return c
    except Exception:
        pass
    return None


# ================================================================
# Data access (bulk operations)
# ================================================================

def get_column_data(grid, col, start_row=0, end_row=None):
    """Return all values in a column as a list (strings)."""
    if not _is_alive(grid):
        return []
    c = int(col)
    n_rows = grid.GetNumberRows()
    sr = int(start_row)
    er = int(end_row) if end_row is not None else n_rows
    if er > n_rows:
        er = n_rows
    return [grid.GetCellValue(r, c) for r in range(sr, er)]


def get_column_numeric(grid, col, start_row=0, end_row=None):
    """Return numeric values from a column as a list of floats.
    Non-numeric cells are skipped.
    """
    if not _is_alive(grid):
        return []
    raw = get_column_data(grid, col, start_row, end_row)
    result = []
    for val in raw:
        try:
            result.append(float(val))
        except (ValueError, TypeError):
            pass
    return result


def get_row_data(grid, row, start_col=0, end_col=None):
    """Return all values in a row as a list (strings)."""
    if not _is_alive(grid):
        return []
    r = int(row)
    n_cols = grid.GetNumberCols()
    sc = int(start_col)
    ec = int(end_col) if end_col is not None else n_cols
    if ec > n_cols:
        ec = n_cols
    return [grid.GetCellValue(r, c) for c in range(sc, ec)]


def set_column_data(grid, col, values, start_row=0):
    """Set a column's values from a list."""
    if not _is_alive(grid):
        return
    c = int(col)
    for i, val in enumerate(values):
        r = int(start_row) + i
        if r >= grid.GetNumberRows():
            grid.AppendRows(r - grid.GetNumberRows() + 1)
        grid.SetCellValue(r, c, str(val))


def get_all_data(grid):
    """Return all cell data as a 2D list (list of lists)."""
    if not _is_alive(grid):
        return []
    n_rows = grid.GetNumberRows()
    n_cols = grid.GetNumberCols()
    data = []
    for r in range(n_rows):
        row = []
        for c in range(n_cols):
            row.append(grid.GetCellValue(r, c))
        data.append(row)
    return data


def set_all_data(grid, data, has_header=False):
    """Replace all grid contents from a 2D list."""
    if not _is_alive(grid):
        return
    clear_all(grid)
    if not data:
        return
    max_cols = max(len(row) for row in data)
    n_rows = len(data)
    if grid.GetNumberRows() < n_rows:
        grid.AppendRows(n_rows - grid.GetNumberRows())
    if grid.GetNumberCols() < max_cols:
        grid.AppendCols(max_cols - grid.GetNumberCols())
    start = 0
    if has_header and n_rows > 0:
        for c, val in enumerate(data[0]):
            if c < grid.GetNumberCols():
                grid.SetColLabelValue(c, str(val))
        start = 1
    for r in range(start, n_rows):
        for c, val in enumerate(data[r]):
            if c < grid.GetNumberCols():
                grid.SetCellValue(r - start, c, str(val))


# ================================================================
# Find & Replace
# ================================================================

def find_text(grid, needle, match_case=False, start_row=0, start_col=0):
    """Find the next cell containing `needle`.

    Returns (row, col) or None if not found.
    """
    if not _is_alive(grid) or not needle:
        return None
    n_rows = grid.GetNumberRows()
    n_cols = grid.GetNumberCols()
    search = str(needle) if match_case else str(needle).lower()
    for r in range(int(start_row), n_rows):
        c_start = int(start_col) if r == int(start_row) else 0
        for c in range(c_start, n_cols):
            val = grid.GetCellValue(r, c)
            val_cmp = val if match_case else val.lower()
            if search in val_cmp:
                return (r, c)
    # Wrap around
    for r in range(0, int(start_row)):
        for c in range(n_cols):
            val = grid.GetCellValue(r, c)
            val_cmp = val if match_case else val.lower()
            if search in val_cmp:
                return (r, c)
    return None


def find_replace(grid, needle, replacement, match_case=False, replace_all=False):
    """Find and optionally replace text in cells.

    Args:
        replace_all: If True, replace all occurrences. If False, only replace
                     in the currently selected cell if it matches.

    Returns:
        Number of replacements made.
    """
    if not _is_alive(grid) or not needle:
        return 0
    n_rows = grid.GetNumberRows()
    n_cols = grid.GetNumberCols()
    count = 0
    for r in range(n_rows):
        for c in range(n_cols):
            val = grid.GetCellValue(r, c)
            if match_case:
                if str(needle) in val:
                    new_val = val.replace(str(needle), str(replacement))
                    if new_val != val:
                        grid.SetCellValue(r, c, new_val)
                        count += 1
                        if not replace_all:
                            return count
            else:
                if str(needle).lower() in val.lower():
                    # Case-insensitive replace
                    pattern = re.compile(re.escape(str(needle)), re.IGNORECASE)
                    new_val = pattern.sub(str(replacement), val)
                    if new_val != val:
                        grid.SetCellValue(r, c, new_val)
                        count += 1
                        if not replace_all:
                            return count
    return count


# ================================================================
# Events
# ================================================================

def on_cell_change(grid, callback):
    """Bind a callback for cell value changes.

    Callback signature: callback(grid, row, col)
    """
    if not _is_alive(grid) or not callable(callback):
        return
    def handler(evt, _g=grid, _cb=callback):
        if _is_alive(_g):
            try:
                _cb(_g, evt.GetRow(), evt.GetCol())
            except Exception as e:
                _log.debug("Cell change callback error: %s", e)
        _recalc_if_needed(_g)
        evt.Skip()
    grid.Bind(gridlib.EVT_GRID_CELL_CHANGED, handler)


def on_cell_select(grid, callback):
    """Bind a callback for cell selection changes.

    Callback signature: callback(grid, row, col)
    """
    if not _is_alive(grid) or not callable(callback):
        return
    def handler(evt, _g=grid, _cb=callback):
        if _is_alive(_g):
            try:
                _cb(_g, evt.GetRow(), evt.GetCol())
            except Exception as e:
                _log.debug("Cell select callback error: %s", e)
        evt.Skip()
    grid.Bind(gridlib.EVT_GRID_SELECT_CELL, handler)


def on_cell_double_click(grid, callback):
    """Bind a callback for cell double-click.

    Callback signature: callback(grid, row, col)
    """
    if not _is_alive(grid) or not callable(callback):
        return
    def handler(evt, _g=grid, _cb=callback):
        if _is_alive(_g):
            try:
                _cb(_g, evt.GetRow(), evt.GetCol())
            except Exception as e:
                _log.debug("Cell double-click callback error: %s", e)
        evt.Skip()
    grid.Bind(gridlib.EVT_GRID_CELL_LEFT_DCLICK, handler)


def on_col_header_click(grid, callback):
    """Bind a callback for column header clicks (for sorting).

    Callback signature: callback(grid, col)
    """
    if not _is_alive(grid) or not callable(callback):
        return
    def handler(evt, _g=grid, _cb=callback):
        if _is_alive(_g):
            try:
                _cb(_g, evt.GetCol())
            except Exception as e:
                _log.debug("Col header click callback error: %s", e)
        evt.Skip()
    grid.Bind(gridlib.EVT_GRID_COL_SORT, handler)


# ================================================================
# Formulas (basic spreadsheet engine)
# ================================================================

_CELL_REF_RE = re.compile(r'([A-Z]+)(\d+)')


def col_letter_to_num(letter):
    """Convert column letter (A, B, ..., Z, AA, AB, ...) to 0-indexed number."""
    num = 0
    for ch in letter:
        num = num * 26 + (ord(ch.upper()) - ord('A') + 1)
    return num - 1


def col_num_to_letter(num):
    """Convert 0-indexed column number to letter (A, B, ..., Z, AA, ...)."""
    letter = ""
    num += 1
    while num > 0:
        num -= 1
        letter = chr(ord('A') + (num % 26)) + letter
        num //= 26
    return letter


def parse_range(range_str):
    """Parse a range like 'A1:B10' into (row1, col1, row2, col2)."""
    parts = range_str.split(":")
    if len(parts) == 1:
        parts = [parts[0], parts[0]]
    r1, c1 = _parse_cell_ref(parts[0])
    r2, c2 = _parse_cell_ref(parts[1])
    return (min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))


def _parse_cell_ref(ref):
    """Parse a cell reference like 'A1' into (row, col) (0-indexed)."""
    m = _CELL_REF_RE.match(ref.upper().strip())
    if m:
        col = col_letter_to_num(m.group(1))
        row = int(m.group(2)) - 1
        return (row, col)
    return (0, 0)


def set_formula(grid, row, col, formula):
    """Set a formula for a cell.

    The formula should start with '=' (e.g., '=A1+B2', '=SUM(A1:A10)').
    The formula is stored and the cell's value is computed immediately.
    """
    if not _is_alive(grid):
        return
    if not hasattr(grid, "_pylua_formulas"):
        grid._pylua_formulas = {}
    key = (int(row), int(col))
    grid._pylua_formulas[key] = str(formula)
    _recalc_cell(grid, row, col)


def get_formula(grid, row, col):
    """Return the formula for a cell, or empty string if none."""
    if not _is_alive(grid):
        return ""
    if not hasattr(grid, "_pylua_formulas"):
        return ""
    return grid._pylua_formulas.get((int(row), int(col)), "")


def recalculate(grid):
    """Recalculate all formula cells."""
    if not _is_alive(grid):
        return
    if not hasattr(grid, "_pylua_formulas"):
        return
    for (row, col) in list(grid._pylua_formulas.keys()):
        _recalc_cell(grid, row, col)


def set_auto_recalc(grid, enabled):
    """Enable or disable automatic recalculation on cell changes."""
    if _is_alive(grid) and hasattr(grid, "_pylua_auto_recalc"):
        grid._pylua_auto_recalc = bool(enabled)


def _recalc_if_needed(grid):
    """Recalculate all formulas if auto-recalc is on."""
    if _is_alive(grid) and hasattr(grid, "_pylua_auto_recalc"):
        if grid._pylua_auto_recalc:
            recalculate(grid)


def _recalc_cell(grid, row, col):
    """Evaluate the formula for a single cell and set its value."""
    if not _is_alive(grid):
        return
    if not hasattr(grid, "_pylua_formulas"):
        return
    key = (int(row), int(col))
    formula = grid._pylua_formulas.get(key, "")
    if not formula:
        return
    result = _eval_formula(grid, formula)
    if result is not None:
        grid.SetCellValue(int(row), int(col), str(result))


def _eval_formula(grid, formula):
    """Evaluate a formula string and return the result."""
    expr = formula.strip()
    if expr.startswith("="):
        expr = expr[1:]

    # Built-in functions
    expr_upper = expr.upper().strip()

    # SUM(range)
    m = re.match(r'SUM\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        return _sum_range(grid, m.group(1))

    # AVG / AVERAGE(range)
    m = re.match(r'(?:AVG|AVERAGE)\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        vals = _get_range_values(grid, m.group(1))
        nums = _to_floats(vals)
        return sum(nums) / len(nums) if nums else 0

    # MIN(range)
    m = re.match(r'MIN\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        vals = _get_range_values(grid, m.group(1))
        nums = _to_floats(vals)
        return min(nums) if nums else 0

    # MAX(range)
    m = re.match(r'MAX\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        vals = _get_range_values(grid, m.group(1))
        nums = _to_floats(vals)
        return max(nums) if nums else 0

    # COUNT(range)
    m = re.match(r'COUNT\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        vals = _get_range_values(grid, m.group(1))
        nums = _to_floats(vals)
        return len(nums)

    # STDEV(range)
    m = re.match(r'(?:STDEV|STD)\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        vals = _get_range_values(grid, m.group(1))
        nums = _to_floats(vals)
        if len(nums) < 2:
            return 0
        mean = sum(nums) / len(nums)
        variance = sum((x - mean) ** 2 for x in nums) / (len(nums) - 1)
        return math.sqrt(variance) if hasattr(math, 'sqrt') else variance ** 0.5

    # VAR(range)
    m = re.match(r'VAR\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        vals = _get_range_values(grid, m.group(1))
        nums = _to_floats(vals)
        if len(nums) < 2:
            return 0
        mean = sum(nums) / len(nums)
        return sum((x - mean) ** 2 for x in nums) / (len(nums) - 1)

    # MEDIAN(range)
    m = re.match(r'MEDIAN\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        vals = _get_range_values(grid, m.group(1))
        nums = sorted(_to_floats(vals))
        if not nums:
            return 0
        n = len(nums)
        if n % 2 == 0:
            return (nums[n // 2 - 1] + nums[n // 2]) / 2
        return nums[n // 2]

    # ABS(value)
    m = re.match(r'ABS\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        val = _eval_expr_or_ref(grid, m.group(1))
        try:
            return abs(float(val))
        except (ValueError, TypeError):
            return 0

    # ROUND(value, decimals)
    m = re.match(r'ROUND\(([^,]+),\s*(\d+)\)', expr_upper, re.IGNORECASE)
    if m:
        val = _eval_expr_or_ref(grid, m.group(1))
        try:
            return round(float(val), int(m.group(2)))
        except (ValueError, TypeError):
            return 0

    # POWER(base, exp)
    m = re.match(r'POWER\(([^,]+),\s*(.+)\)', expr_upper, re.IGNORECASE)
    if m:
        base = _eval_expr_or_ref(grid, m.group(1))
        exp = _eval_expr_or_ref(grid, m.group(2))
        try:
            return float(base) ** float(exp)
        except (ValueError, TypeError):
            return 0

    # SQRT(value)
    m = re.match(r'SQRT\(([^)]+)\)', expr_upper, re.IGNORECASE)
    if m:
        val = _eval_expr_or_ref(grid, m.group(1))
        try:
            v = float(val)
            return v ** 0.5 if v >= 0 else 0
        except (ValueError, TypeError):
            return 0

    # Cell reference arithmetic: A1+B2, A1*3, (A1+B2)/2, etc.
    return _eval_arithmetic(grid, expr)


def _eval_expr_or_ref(grid, expr):
    """Evaluate a single expression (cell ref or literal number)."""
    expr = expr.strip()
    # Check if it's a cell reference
    if _CELL_REF_RE.match(expr.upper()):
        row, col = _parse_cell_ref(expr)
        return get_cell(grid, row, col)
    # Otherwise it's a literal
    return expr


def _eval_arithmetic(grid, expr):
    """Evaluate an arithmetic expression with cell references."""
    # Replace cell references with their values
    def replace_ref(m):
        row, col = _parse_cell_ref(m.group(0))
        val = get_cell(grid, row, col)
        try:
            return str(float(val))
        except (ValueError, TypeError):
            return "0"

    # Replace all cell references
    result_expr = _CELL_REF_RE.sub(replace_ref, expr.upper())

    # Safe evaluation (only allow numbers and basic operators)
    if re.match(r'^[\d\+\-\*\/\(\)\.\s]+$', result_expr):
        try:
            result = eval(result_expr)
            # Format nicely
            if isinstance(result, float) and result == int(result):
                return int(result)
            return result
        except Exception:
            return "#ERROR"
    return "#ERROR"


def _sum_range(grid, range_str):
    """Sum all numeric values in a range."""
    vals = _get_range_values(grid, range_str)
    nums = _to_floats(vals)
    return sum(nums)


def _get_range_values(grid, range_str):
    """Get all cell values from a range like 'A1:B10' or 'A1'."""
    try:
        r1, c1, r2, c2 = parse_range(range_str)
    except Exception:
        return []
    values = []
    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            values.append(get_cell(grid, r, c))
    return values


def _to_floats(values):
    """Convert string values to floats, skipping non-numeric."""
    result = []
    for v in values:
        try:
            result.append(float(v))
        except (ValueError, TypeError):
            pass
    return result


# ================================================================
# Grid appearance
# ================================================================

def set_grid_color(grid, color):
    """Set the grid line color."""
    if _is_alive(grid):
        c = _parse_color(color)
        if c:
            grid.SetGridLineColour(c)


def set_label_bg(grid, color):
    """Set the background color of row/column labels."""
    if _is_alive(grid):
        c = _parse_color(color)
        if c:
            grid.SetLabelBackgroundColour(c)


def set_default_cell_bg(grid, color):
    """Set default cell background color."""
    if _is_alive(grid):
        c = _parse_color(color)
        if c:
            grid.SetDefaultCellBackgroundColour(c)


def set_default_cell_fg(grid, color):
    """Set default cell text color."""
    if _is_alive(grid):
        c = _parse_color(color)
        if c:
            grid.SetDefaultCellTextColour(c)


def set_default_cell_font(grid, face="Consolas", size=10):
    """Set default cell font."""
    if _is_alive(grid):
        font = wx.Font(int(size), wx.FONTFAMILY_MODERN,
                       wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL,
                       faceName=str(face))
        grid.SetDefaultCellFont(font)


def set_label_font(grid, face="Arial", size=10, bold=True):
    """Set the font for row/column labels."""
    if _is_alive(grid):
        weight = wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL
        font = wx.Font(int(size), wx.FONTFAMILY_DEFAULT,
                       wx.FONTSTYLE_NORMAL, weight, faceName=str(face))
        grid.SetLabelFont(font)


def set_row_label_width(grid, width):
    """Set the width of the row label column."""
    if _is_alive(grid):
        grid.SetRowLabelSize(int(width))


def set_col_label_height(grid, height):
    """Set the height of the column label row."""
    if _is_alive(grid):
        grid.SetColLabelSize(int(height))


def enable_grid_lines(grid, enabled=True):
    """Show or hide grid lines."""
    if _is_alive(grid):
        grid.EnableGridLines(bool(enabled))


def enable_editing(grid, enabled=True):
    """Enable or disable cell editing."""
    if _is_alive(grid):
        grid.EnableEditing(bool(enabled))


# ================================================================
# Utility
# ================================================================

def import_math():
    """Import math module for formula evaluation."""
    import math as _m
    globals()["math"] = _m


def get_version():
    return "1.0.0"


# Initialize
import_math()
