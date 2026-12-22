"""Strategy& look for every workbook the tool writes (taken from the firm's Excel model template).

Arial 10 body, Georgia titles, burgundy header row with white bold text, light-grey hairlines between rows, no
gridlines, accounting number formats. Colours: burgundy A32020, pale pink E6D0D2 (sub-titles), greys 464646 /
DEDEDE. Applied after pandas has written a sheet; the data itself is not changed."""
from __future__ import annotations

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BURG, PALE, GREY, HAIR = "A32020", "E6D0D2", "464646", "DEDEDE"
HEADER_FILL = PatternFill("solid", fgColor=BURG)
SUB_FILL = PatternFill("solid", fgColor=PALE)
HAIRLINE = Border(bottom=Side(style="thin", color=HAIR))
FMT_INT = '_(* #,##0_);_(* (#,##0);_(* "-"??_);_(@_)'
FMT_DEC = '_(* #,##0.0_);_(* (#,##0.0);_(* "-"??_);_(@_)'
FMT_PCT = '0.0%;(0.0%);"-"'


def number_format(col: str, values) -> str | None:
    name = str(col).lower()
    if any(k in name for k in ("pct", "share", "utilisation", "utilization", "%", "rate")):
        return FMT_PCT
    nums = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if not nums:
        return None
    return FMT_INT if max(abs(v) for v in nums) >= 1000 else FMT_DEC


def style_table(ws, header_row: int = 1, widths: dict | None = None, max_width: int = 60):
    """Header row burgundy/white, Arial 10 body, hairlines, number formats, widths, no gridlines, frozen header."""
    ws.sheet_view.showGridLines = False
    last_row, last_col = ws.max_row, ws.max_column
    for j in range(1, last_col + 1):
        h = ws.cell(header_row, j)
        h.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
        h.fill = HEADER_FILL
        h.alignment = Alignment(vertical="center", wrap_text=True)
        col_vals = [ws.cell(i, j).value for i in range(header_row + 1, min(last_row, header_row + 300) + 1)]
        fmt = number_format(h.value, col_vals)
        for i in range(header_row + 1, last_row + 1):
            c = ws.cell(i, j)
            c.font = Font(name="Arial", size=10, color=GREY)
            c.border = HAIRLINE
            if fmt and isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                c.number_format = fmt
        w = (widths or {}).get(h.value)
        if w is None:
            w = min(max_width, max([len(str(h.value or ""))] + [len(str(v)) for v in col_vals if v is not None]) + 2)
        ws.column_dimensions[get_column_letter(j)].width = max(9, w)
    ws.row_dimensions[header_row].height = 30
    ws.freeze_panes = ws.cell(header_row + 1, 1)
    if last_row > header_row:
        ws.auto_filter.ref = f"A{header_row}:{get_column_letter(last_col)}{last_row}"


def title_block(ws, title: str, subtitle: str = ""):
    """Rows 1–2: Georgia title + grey subtitle (the table starts on row 4)."""
    ws["A1"].value = title
    ws["A1"].font = Font(name="Georgia", size=16, bold=True, color="000000")
    if subtitle:
        ws["A2"].value = subtitle
        ws["A2"].font = Font(name="Arial", size=9, italic=True, color=GREY)
