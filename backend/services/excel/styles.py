"""One styling stack for every workbook this application writes.

There were two. ``builder.py`` declared a palette for the candidate database and
``compare_export.py`` declared another for the comparison report, so the two
files a recruiter downloads on the same afternoon disagreed: three different
blues for a heading, two greys for the same cell border, and a green that meant
"excellent" in one file and "matched" in the other. Nothing was wrong with
either, and that is the trouble with duplicated style - it drifts quietly, and
the drift is only visible when somebody opens both files side by side.

Each colour is now named once, for what it *says* rather than for what it is,
so a change of mind about the house blue happens in one line. Two names may
share a colour where they mean different things; that is deliberate and keeps
them free to diverge later.

The four things both workbooks do - write a cell safely, style a header row,
style a data cell, size the columns - are written once below.
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet

from backend.core.security import neutralise_formula

# ---------------------------------------------------------------------------
# The palette
# ---------------------------------------------------------------------------

INK = "1F3864"          # the house blue: titles, section headings, header fills
PAPER = "FFFFFF"        # text on the house blue
MUTED = "595959"        # a subtitle
QUIET = "666666"        # secondary detail beside a heading
FAINT = "999999"        # a note, or the absence of something
RULE = "D0D0D0"         # cell borders
BANDING = "F2F2F2"      # every other row, so a wide sheet stays readable

GREEN = "C6EFCE"        # the best of something
PALE_GREEN = "E2EFDA"   # met, or best in its row
BLUE = "DDEBF7"         # good, or asked for but not required
AMBER = "FFEB9C"        # middling
PINK = "FFC7CE"         # poor
PALE_PINK = "F8D7DA"    # not evidenced
PEACH = "FCE4D6"        # required

GOOD_TEXT = "006100"    # dark green, readable as text
BAD_TEXT = "CC0000"     # dark red, readable as text

# Sheet tabs, so a workbook is navigable before anything is read.
TAB_PRIMARY = "2E75B6"
TAB_MATRIX = "ED7D31"
TAB_SKILLS = "70AD47"
TAB_GAPS = "FFC000"

# Excel's own three-colour scale for a 0-100 score.
SCALE_LOW = "F8696B"
SCALE_MID = "FFEB84"
SCALE_HIGH = "63BE7B"

# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------

TITLE_FONT = Font(bold=True, size=16, color=INK)
SUBTITLE_FONT = Font(italic=True, size=9, color=MUTED)
SECTION_FONT = Font(bold=True, size=12, color=INK)
HEADER_FONT = Font(color=PAPER, bold=True, size=10)
KPI_LABEL_FONT = Font(bold=True, size=10, color=INK)
KPI_VALUE_FONT = Font(bold=True, size=20, color=INK)

LABEL_FONT = Font(bold=True)                        # a row's own label
NAME_FONT = Font(bold=True, size=12, color=INK)     # a candidate's name
SUBHEADING_FONT = Font(bold=True, size=11)          # a name inside a list
NOTE_FONT = Font(italic=True, color=QUIET)          # "Job: Senior Engineer"
ABSENT_FONT = Font(italic=True, color=FAINT)        # "Nothing missing."
FOOTNOTE_FONT = Font(italic=True, size=9, color=FAINT)
HIGHLIGHT_FONT = Font(bold=True, size=11, color=GOOD_TEXT)
MET_FONT = Font(color=GOOD_TEXT)                    # a requirement matched
GAP_FONT = Font(color=BAD_TEXT)                     # a requirement not met

# ---------------------------------------------------------------------------
# Fills
# ---------------------------------------------------------------------------

HEADER_FILL = PatternFill("solid", fgColor=INK)
BANDING_FILL = PatternFill("solid", fgColor=BANDING)

STRONGEST_FILL = PatternFill("solid", fgColor=GREEN)     # the leading candidate
BEST_FILL = PatternFill("solid", fgColor=PALE_GREEN)     # best value in its row
MATCHED_FILL = PatternFill("solid", fgColor=PALE_GREEN)  # requirement evidenced
MISSING_FILL = PatternFill("solid", fgColor=PALE_PINK)   # requirement not evidenced
REQUIRED_FILL = PatternFill("solid", fgColor=PEACH)      # the job requires it
PREFERRED_FILL = PatternFill("solid", fgColor=BLUE)      # the job would like it

# Paired with the text band in the next column, so the workbook is readable
# without relying on colour at all.
BAND_FILLS = {
    "Excellent": PatternFill("solid", fgColor=GREEN),
    "Strong": PatternFill("solid", fgColor=BLUE),
    "Moderate": PatternFill("solid", fgColor=AMBER),
    "Low": PatternFill("solid", fgColor=PINK),
}

# ---------------------------------------------------------------------------
# Borders and alignment
# ---------------------------------------------------------------------------

THIN = Side(style="thin", color=RULE)
CELL_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

HEADER_ALIGNMENT = Alignment(horizontal="center", vertical="center", wrap_text=True)
WRAP = Alignment(wrap_text=True, vertical="center")
WRAP_TOP = Alignment(wrap_text=True, vertical="top")

HEADER_ROW_HEIGHT = 30


def score_colour_scale() -> ColorScaleRule:
    """Red through amber to green across 0-100.

    A fresh rule each time: openpyxl attaches a rule to the sheet it is added
    to, and the same object on two sheets has bitten people.
    """
    return ColorScaleRule(
        start_type="num", start_value=0, start_color=SCALE_LOW,
        mid_type="num", mid_value=70, mid_color=SCALE_MID,
        end_type="num", end_value=100, end_color=SCALE_HIGH,
    )


# ---------------------------------------------------------------------------
# The four things both workbooks do
# ---------------------------------------------------------------------------

def safe_cell(sheet: Worksheet, *, row: int, column: int, value: Any = None):
    """Write a cell with formula injection neutralised.

    Every value on these sheets came off a CV, so nothing is written to a
    workbook directly - a skill such as "=cmd|' /c calc'!A1" would otherwise be
    a live formula when the recruiter opens the file.
    """
    return sheet.cell(row=row, column=column, value=neutralise_formula(value))


def style_header_row(sheet: Worksheet, row: int, first: int, last: int) -> None:
    """Style a header row whose text has already been written."""
    for column in range(first, last + 1):
        cell = sheet.cell(row=row, column=column)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.border = CELL_BORDER
        cell.alignment = HEADER_ALIGNMENT


def write_header_row(
    sheet: Worksheet, headers: Sequence[str], row: int = 1, *, height: Optional[int] = HEADER_ROW_HEIGHT
) -> None:
    """Write a header row and style it."""
    for index, header in enumerate(headers, start=1):
        safe_cell(sheet, row=row, column=index, value=header)
    style_header_row(sheet, row, 1, len(headers))
    if height is not None:
        sheet.row_dimensions[row].height = height


def style_data_cell(sheet: Worksheet, row: int, column: int) -> None:
    """Border, wrap, and the banding fill on every other row."""
    cell = sheet.cell(row=row, column=column)
    cell.border = CELL_BORDER
    cell.alignment = WRAP
    if row % 2 == 0:
        cell.fill = BANDING_FILL


def section_title(sheet: Worksheet, row: int, text: str) -> int:
    """Write a section heading; return the row after it."""
    safe_cell(sheet, row=row, column=1, value=text).font = SECTION_FONT
    return row + 1


def autosize(
    sheet: Worksheet, headers: Sequence[str], rows: Sequence[Sequence[Any]], cap: int = 46
) -> None:
    """Width from the widest value in each column, capped so the sheet stays usable."""
    for index, header in enumerate(headers):
        widest = len(str(header))
        # Sampling the first 300 rows is enough and keeps large exports fast.
        for row in rows[:300]:
            if index < len(row) and row[index] is not None:
                widest = max(widest, min(len(str(row[index])), cap + 20))
        sheet.column_dimensions[get_column_letter(index + 1)].width = max(10, min(widest + 3, cap))


def add_table(sheet: Worksheet, name: str, headers: Sequence[str], row_count: int) -> None:
    """Attach a real Excel table so the recruiter gets filter and sort controls."""
    if row_count <= 0:
        return
    reference = f"A1:{get_column_letter(len(headers))}{row_count + 1}"
    # Table names must be unique, alphanumeric, and cannot look like a reference.
    table = Table(displayName=name, ref=reference)
    table.tableStyleInfo = TableStyleInfo(
        name="TableStyleMedium2", showRowStripes=True, showColumnStripes=False
    )
    sheet.add_table(table)
