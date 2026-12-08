"""Pure-python xlsx builder for labor export.

build_xlsx(context: ExportContext, buckets: list[MonthBucket]) -> bytes

Sheet layout
------------
Sheet 1 "Summary"   — aggregated per-worker rows across all months + footer totals
Sheets 2..N+1 "MMM YYYY" — per-worker monthly summary (top) + daily detail (bottom)

Currency rule (LOCKED)
-----------------------
All currency cells carry RAW float values so Excel can sort/sum them.
The cell.number_format is set to EUR_FR_FORMAT which renders the value as
  200,00 € in fr-FR locales — matching FE Intl.NumberFormat("fr-FR", {currency:"EUR"}).
Never write pre-formatted strings to currency cells.

"Total (priced + bonus)" column (reviewer HIGH-3 carry-forward)
---------------------------------------------------------------
The last column of every summary table is explicitly labelled
"Total (priced + bonus)" — never just "Total" — to avoid the
inflation-ambiguity flagged in the original code review.

No aggregated misleading Total: Priced cost + Bonus cost are
separate columns so readers can distinguish the two cost components.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from typing import List

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.domain.labor.export.format import format_generated_at
from app.domain.labor.export.labels import month_label as month_name
from app.domain.labor.export.labels import shift_label, t, worker_rate_line
from app.domain.labor.export.models import ExportContext, MonthBucket
from app.domain.services.xlsx_safe_cell import safe_cell, strip_formula_lead

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

EUR_FR_FORMAT = "_-* #,##0.00\\ [$€-fr-FR]_-;" "-* #,##0.00\\ [$€-fr-FR]_-;" '_-* "-"?? [$€-fr-FR]_-;' "_-@_-"

# Column headers — label keys, see labels.py
_SUMMARY_HEADERS = [
    "worker",
    "days",
    "banked_hrs",
    "bonus_full",
    "bonus_half",
    "priced_cost",
    "bonus_cost",
    "total_priced_bonus",
    # S3-BE-7 (B9): appended LAST, so every earlier column keeps its place and value.
    "col_paid",
    "col_still_owed",
]

_DETAIL_HEADERS = [
    "date",
    "worker",
    "shift",
    "supplement_hrs",
    "override",
    "effective_cost",
    "note",
]

# Column widths per section header label
_SUMMARY_COL_WIDTHS = [30, 12, 12, 12, 12, 15, 15, 22, 15, 15]
_DETAIL_COL_WIDTHS = [12, 30, 18, 26, 15, 15, 30]

# Openpyxl column letters for summary / detail
_SUMMARY_COLS = [get_column_letter(i + 1) for i in range(len(_SUMMARY_HEADERS))]
_DETAIL_COLS = [get_column_letter(i + 1) for i in range(len(_DETAIL_HEADERS))]

# Currency column indices (0-based) in summary table: Priced cost=5, Bonus cost=6, Total=7,
# Đã trả (paid)=8, Còn nợ (still owed)=9
_SUMMARY_CURRENCY_COLS = {5, 6, 7, 8, 9}
# Currency column index in detail table: Effective cost=5
_DETAIL_CURRENCY_COLS = {5}


# ---------------------------------------------------------------------------
# Internal aggregation dataclass
# ---------------------------------------------------------------------------


@dataclass
class _AggRow:
    worker_id: str
    worker_name: str
    days_worked: float
    banked_hours: int
    bonus_full_days: int
    bonus_half_days: int
    priced_cost: float  # total_cost - bonus_cost
    bonus_cost: float
    total_cost: float  # priced_cost + bonus_cost
    # "Đã trả" / "Còn nợ" (S3-BE-7): sums of the per-month figures, each month on its own.
    paid: Decimal = Decimal("0")
    owed: Decimal = Decimal("0")


# ---------------------------------------------------------------------------
# Style helpers
# ---------------------------------------------------------------------------


def _bold_font(size: int = 11) -> Font:
    return Font(bold=True, size=size)


def _thin_border() -> Border:
    thin = Side(style="thin")
    return Border(left=thin, right=thin, top=thin, bottom=thin)


def _thick_top_border() -> Border:
    thick = Side(style="medium")
    return Border(top=thick)


def _header_fill() -> PatternFill:
    return PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


def _aggregate_across_buckets(buckets: List[MonthBucket]) -> List[_AggRow]:
    """Sum per-worker fields across all buckets, keyed by worker_id.

    Worker names may differ across buckets only in pathological cases; we use
    the name from the FIRST bucket encounter to stay deterministic.
    Worker rows are sorted by worker_name (Unicode-stable, no locale dependency).
    """
    agg: dict[str, _AggRow] = {}
    for bucket in buckets:
        for row in bucket.summary.rows:
            priced = row.total_cost - row.bonus_cost
            pay = bucket.pay_of(row.worker_id)
            if row.worker_id not in agg:
                agg[row.worker_id] = _AggRow(
                    worker_id=row.worker_id,
                    worker_name=row.worker_name,
                    days_worked=row.days_worked,
                    banked_hours=row.banked_hours,
                    bonus_full_days=row.bonus_full_days,
                    bonus_half_days=row.bonus_half_days,
                    priced_cost=priced,
                    bonus_cost=row.bonus_cost,
                    total_cost=row.total_cost,
                    paid=pay.paid,
                    owed=pay.owed,
                )
            else:
                a = agg[row.worker_id]
                a.days_worked += row.days_worked
                a.banked_hours += row.banked_hours
                a.bonus_full_days += row.bonus_full_days
                a.bonus_half_days += row.bonus_half_days
                a.priced_cost += priced
                a.bonus_cost += row.bonus_cost
                a.total_cost += row.total_cost
                a.paid += pay.paid
                a.owed += pay.owed

    return sorted(agg.values(), key=lambda r: r.worker_name)


def _month_agg_rows(bucket: MonthBucket) -> List[_AggRow]:
    """Per-worker rows for a single bucket (no cross-bucket summing needed)."""
    rows: List[_AggRow] = []
    for r in bucket.summary.rows:
        priced = r.total_cost - r.bonus_cost
        pay = bucket.pay_of(r.worker_id)
        rows.append(
            _AggRow(
                worker_id=r.worker_id,
                worker_name=r.worker_name,
                days_worked=r.days_worked,
                banked_hours=r.banked_hours,
                bonus_full_days=r.bonus_full_days,
                bonus_half_days=r.bonus_half_days,
                priced_cost=priced,
                bonus_cost=r.bonus_cost,
                total_cost=r.total_cost,
                paid=pay.paid,
                owed=pay.owed,
            )
        )
    return sorted(rows, key=lambda r: r.worker_name)


# ---------------------------------------------------------------------------
# Sheet-writing helpers
# ---------------------------------------------------------------------------


def _write_header_block(ws: Worksheet, context: ExportContext, month_label: str | None = None) -> int:
    """Write rows 1-4 (project header). Returns next_row (5)."""
    locale = context.locale
    from_label = month_name(context.range.from_month, locale)
    to_label = month_name(context.range.to_month, locale)

    safe_cell(ws, 1, 1, t(locale, "title")).font = Font(bold=True, size=14)

    safe_cell(ws, 2, 1, t(locale, "project", name=context.project_name))

    if month_label:
        safe_cell(ws, 3, 1, t(locale, "month", month=month_label))
    else:
        safe_cell(ws, 3, 1, t(locale, "range", start=from_label, end=to_label))

    safe_cell(
        ws, 4, 1, t(locale, "generated", at=format_generated_at(context.generated_at), email=context.generated_by_email)
    )

    # Row 5 blank
    return 5


def _write_summary_table(
    ws: Worksheet,
    start_row: int,
    agg_rows: List[_AggRow],
    locale: str = "en",
) -> int:
    """Write summary header + per-worker rows + footer totals.

    Returns the row number AFTER the footer row.
    """
    thin = _thin_border()
    thick = _thick_top_border()
    fill = _header_fill()

    # Header row
    hdr_row = start_row
    for i, key in enumerate(_SUMMARY_HEADERS):
        cell = safe_cell(ws, hdr_row, i + 1, t(locale, key))
        cell.font = _bold_font()
        cell.border = thin
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center")

    # Per-worker rows
    data_start = hdr_row + 1
    for row_idx, agg in enumerate(agg_rows):
        r = data_start + row_idx
        values = [
            agg.worker_name,
            agg.days_worked,
            agg.banked_hours,
            agg.bonus_full_days,
            agg.bonus_half_days,
            agg.priced_cost,
            agg.bonus_cost,
            agg.total_cost,
            agg.paid,
            agg.owed,
        ]
        for col_idx, val in enumerate(values):
            cell = safe_cell(ws, r, col_idx + 1, val)
            cell.border = thin
            if col_idx in _SUMMARY_CURRENCY_COLS:
                cell.number_format = EUR_FR_FORMAT
                cell.value = _money(val)  # a float for openpyxl, not a Decimal
            elif col_idx == 0:
                cell.alignment = Alignment(horizontal="left")
            else:
                cell.alignment = Alignment(horizontal="center")

    # Footer totals row
    footer_row = data_start + len(agg_rows)
    totals = [
        t(locale, "total_row"),
        sum(r.days_worked for r in agg_rows),
        sum(r.banked_hours for r in agg_rows),
        sum(r.bonus_full_days for r in agg_rows),
        sum(r.bonus_half_days for r in agg_rows),
        sum(r.priced_cost for r in agg_rows),
        sum(r.bonus_cost for r in agg_rows),
        sum(r.total_cost for r in agg_rows),
        sum((r.paid for r in agg_rows), Decimal("0")),
        sum((r.owed for r in agg_rows), Decimal("0")),
    ]
    for col_idx, val in enumerate(totals):
        cell = safe_cell(ws, footer_row, col_idx + 1, val)
        cell.font = _bold_font()
        cell.border = thick
        if col_idx in _SUMMARY_CURRENCY_COLS:
            cell.number_format = EUR_FR_FORMAT
            cell.value = _money(val)

    return footer_row + 1  # next available row


def _money(value) -> float:
    """A money cell's value: rounded half-up to the cent (float sums drift, e.g. 830.3049999)."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _write_daily_detail(
    ws: Worksheet,
    start_row: int,
    entries: list,
    locale: str = "en",
) -> int:
    """Write 'Daily detail' section header + table. Returns next row after last data row."""
    thin = _thin_border()
    fill = _header_fill()

    # Section label
    section_cell = safe_cell(ws, start_row, 1, t(locale, "daily_detail"))
    section_cell.font = _bold_font()

    # Table header row
    hdr_row = start_row + 1
    for i, key in enumerate(_DETAIL_HEADERS):
        cell = safe_cell(ws, hdr_row, i + 1, t(locale, key))
        cell.font = _bold_font()
        cell.border = thin
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center")

    # Sort entries: date asc, worker_name asc
    sorted_entries = sorted(
        entries,
        key=lambda e: (e.date, e.worker_name),
    )

    data_row = hdr_row + 1
    for entry in sorted_entries:
        override_val = entry.amount_override if entry.amount_override is not None else ""
        values = [
            date.fromisoformat(entry.date),
            entry.worker_name,
            shift_label(locale, entry.shift_type),
            entry.supplement_hours,
            override_val,
            entry.effective_cost,
            entry.note or "",
        ]
        for col_idx, val in enumerate(values):
            cell = safe_cell(ws, data_row, col_idx + 1, val)
            cell.border = thin
            if col_idx == 0:  # a real Excel date, so the column sorts and filters as dates
                cell.number_format = "DD/MM/YYYY"
            elif col_idx in _DETAIL_CURRENCY_COLS:
                cell.number_format = EUR_FR_FORMAT
                cell.value = _money(val) if val != "" else 0.0
            elif col_idx == 4 and val != "":  # Override column (currency if present)
                cell.number_format = EUR_FR_FORMAT
                cell.value = _money(val)
        data_row += 1

    return data_row


def _set_summary_col_widths(ws: Worksheet) -> None:
    for i, width in enumerate(_SUMMARY_COL_WIDTHS):
        ws.column_dimensions[get_column_letter(i + 1)].width = width


def _set_detail_col_widths(ws: Worksheet) -> None:
    for i, width in enumerate(_DETAIL_COL_WIDTHS):
        ws.column_dimensions[get_column_letter(i + 1)].width = width


def _sanitize_sheet_name(name: str, fallback: str) -> str:
    """Return a valid Excel sheet name (≤31 chars, no forbidden chars).

    Excel forbids: [ ] : * ? / \\
    If the sanitized name is empty, fall back to the first 8 chars of fallback.
    """
    import re

    sanitized = re.sub(r"[\[\]:*?/\\]", "", name).strip()
    if not sanitized:
        sanitized = fallback[:8] or "Worker"
    return strip_formula_lead(sanitized)[:31] or "Worker"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _build_xlsx_single_worker(
    context: ExportContext,
    buckets: List[MonthBucket],
    wb: openpyxl.Workbook,
) -> None:
    """Render a single-worker export into wb: one sheet with header + per-month tables.

    Sheet name: sanitized worker name (≤31 chars, Excel-safe).
    Layout per bucket (month):
      - Section label "MMM YYYY"
      - Monthly summary table (single worker row)
      - Blank separator
      - Daily detail table
    Empty-range: single "No labor entries…" message cell, no tables.
    """
    worker_name = context.worker_name or "Worker"
    sheet_title = _sanitize_sheet_name(worker_name, worker_name[:8])

    ws = wb.active
    ws.title = sheet_title

    next_row = _write_header_block(ws, context, month_label=None)

    # Add worker-specific sub-header (row 5 used by blank; write into row 5)
    locale = context.locale
    # "100,56 €" as in the PDF; each rate with its dates when it changed in the range.
    line = worker_rate_line(worker_name, context.worker_daily_rate, context.worker_rate_periods, locale)
    safe_cell(ws, next_row, 1, line).font = Font(italic=True)
    next_row += 1  # advance past worker sub-header (row 6 is now available for data)

    all_empty = all(not bucket.summary.rows and not bucket.daily_entries for bucket in buckets) if buckets else True

    if all_empty:
        from_label = month_name(context.range.from_month, locale)
        to_label = month_name(context.range.to_month, locale)
        safe_cell(ws, next_row, 1, t(locale, "no_entries_range", start=from_label, end=to_label)).font = Font(
            italic=True
        )
        _set_summary_col_widths(ws)
        _set_detail_col_widths(ws)
        return

    for bucket in sorted(buckets, key=lambda b: b.month):
        month_label = month_name(bucket.month, locale)

        # Month section label
        label_cell = safe_cell(ws, next_row, 1, month_label)
        label_cell.font = Font(bold=True, size=12)
        next_row += 1

        # Per-worker monthly summary table (may be empty if worker had no entries this month)
        month_rows = _month_agg_rows(bucket)
        if month_rows:
            next_row = _write_summary_table(ws, start_row=next_row, agg_rows=month_rows, locale=locale)
        else:
            safe_cell(ws, next_row, 1, t(locale, "no_entries_month")).font = Font(italic=True)
            next_row += 1

        _set_summary_col_widths(ws)

        # Blank separator
        next_row += 1

        # Daily detail for this month
        next_row = _write_daily_detail(ws, start_row=next_row, entries=bucket.daily_entries, locale=locale)
        _set_detail_col_widths(ws)

        # Extra blank row between months
        next_row += 1


def build_xlsx(context: ExportContext, buckets: List[MonthBucket]) -> bytes:
    """Generate an xlsx workbook and return its raw bytes.

    Single-worker mode (context.worker_name is set):
    - ONE sheet named after the worker
    - Layout: header block, worker sub-header, then per-month: summary table + daily detail

    Project-wide mode (context.worker_name is None):
    - Sheet 1 "Summary": aggregated per-worker across all months
    - Sheets 2..N+1 "MMM YYYY": per-worker monthly summary + daily detail

    Empty-range case: all buckets have empty summary.rows AND empty daily_entries.
    → Only the relevant sheet is written with a single "No labor entries" message cell.

    Currency cells store raw float values; number_format renders as fr-FR EUR in Excel.
    """
    wb = openpyxl.Workbook()

    # --- Single-worker mode ---
    if context.worker_name is not None:
        _build_xlsx_single_worker(context, buckets, wb)
        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()

    # --- Project-wide mode ---

    # Check empty-range case
    all_empty = all(not bucket.summary.rows and not bucket.daily_entries for bucket in buckets) if buckets else True

    # --- Sheet 1: Summary ---
    ws_summary = wb.active
    locale = context.locale
    ws_summary.title = t(locale, "summary_sheet")

    _write_header_block(ws_summary, context, month_label=None)

    if all_empty:
        from_label = month_name(context.range.from_month, locale)
        to_label = month_name(context.range.to_month, locale)
        safe_cell(ws_summary, 6, 1, t(locale, "no_entries_range", start=from_label, end=to_label)).font = Font(
            italic=True
        )
        _set_summary_col_widths(ws_summary)
        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()

    agg_rows = _aggregate_across_buckets(buckets)
    _write_summary_table(ws_summary, start_row=6, agg_rows=agg_rows, locale=locale)
    _set_summary_col_widths(ws_summary)

    # --- Sheets 2..N+1: per month ---
    for bucket in sorted(buckets, key=lambda b: b.month):
        month_label = month_name(bucket.month, locale)
        ws = wb.create_sheet(title=_sanitize_sheet_name(month_label, month_label))

        _write_header_block(ws, context, month_label=month_label)

        # Per-worker monthly summary (top section)
        month_rows = _month_agg_rows(bucket)
        next_month_row = _write_summary_table(ws, start_row=6, agg_rows=month_rows, locale=locale)
        _set_summary_col_widths(ws)

        # Blank row separator
        blank_row = next_month_row
        next_month_row = blank_row + 1

        # Daily detail section
        _write_daily_detail(ws, start_row=next_month_row, entries=bucket.daily_entries, locale=locale)
        _set_detail_col_widths(ws)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
