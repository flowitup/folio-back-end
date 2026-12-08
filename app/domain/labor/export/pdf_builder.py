"""Pure-python PDF builder for labor export.

build_pdf(context: ExportContext, buckets: list[MonthBucket]) -> bytes

Layout (A4 portrait, 15mm margins)
-----------------------------------
  1. Header block — project name, range, generated_at, generated_by
  2. KPI mini-table — Total cost | Worker-days | Bonus cost | Bonus days | Banked hours
  3. Per-worker breakdown table — aggregated across all months
     Columns: Worker | Days | Banked hrs | Bonus full | Bonus half |
              Priced cost | Bonus cost | Total (priced + bonus)
  4. Day log section — one block per month that has activities OR day descriptions
     Columns: Date | Activity | Description
     For each date in the sorted union of (activity dates ∪ day-description dates)
     within the bucket one row is emitted. Either column may be empty when that
     date only has the other kind of data.
     (independent of labor entries — rendered even when summary.rows is empty)
  5. Page-X footer on every page (Page X only — two-pass X/Y is future work)

Currency rule (LOCKED)
-----------------------
All monetary values formatted via format_eur_fr(Decimal) → "200,00 €"
(matches xlsx number_format + FE Intl.NumberFormat fr-FR).

No daily per-charge-row detail — individual attendance rows live only in xlsx (locked
decision). The project day log (date · activity · description) IS included in the PDF
(see step 4 above). One activity and/or description per (project, date).

Empty-range case
-----------------
If all buckets have empty summary.rows AND no bucket has activities or day descriptions:
  header + "No labor entries in range …" paragraph, no KPI table, no breakdown table.
If day-log data exists but summary.rows are empty, the day-log section still renders
(day-log is independent of labor charge data).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import List
from xml.sax.saxutils import escape as _xml_escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .format import format_eur_fr, format_generated_at
from .labels import month_label, range_label, t, worker_rate_line
from .models import ExportContext, MonthBucket


def _format_fr_float(v: float, decimals: int = 1) -> str:
    """Format a float using fr-FR decimal notation (comma separator).

    Used for non-currency float KPIs such as ``total_bonus_days`` so they
    render consistently with other fr-FR formatted values on the page.
    Integer values (days, banked hours) should use ``str()`` directly.
    """
    return f"{v:.{decimals}f}".replace(".", ",")


def _format_days(v: float) -> str:
    """Format a fractional day count compactly: ``5`` for 5.0, ``2,5`` for 2.5.

    Drops trailing zeros after the comma so whole-day totals don't show
    a redundant decimal. Uses fr-FR comma notation.
    """
    if float(v).is_integer():
        return str(int(v))
    # Strip trailing zeros from a 2-decimal render: 0.50 -> 0.5, 2.25 -> 2.25.
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_FONTS_DIR = Path(__file__).parent / "fonts"

# Table column headers (8 columns) — label keys, see labels.py
_BREAKDOWN_HEADERS = [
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

# Relative column widths for breakdown table (sum normalised to page width in builder).
# Headers are wrapped Paragraphs (see _header_cells), so a long label breaks onto a
# second line inside its column instead of running into the next one.
# With the two S3-BE-7 columns the ten columns fill A4 portrait: about 60 pt for the name
# and each amount ("123 456,78 €" at 8 pt fits), 30 to 40 pt for the counts, whose
# longest header word still fits (test_export_pdf_header_layout).
_BREAKDOWN_COL_WEIGHTS = [6, 3, 4, 4, 4, 6, 6, 6, 6, 6]

# KPI labels and attribute names for aggregation
_KPI_LABELS = [
    "total_cost",
    "worker_days",
    "bonus_cost",
    "bonus_days",
    "banked_hours",
]

# Indices of right-aligned (numeric/currency) columns in breakdown table (0-based)
_NUMERIC_COLS = {1, 2, 3, 4, 5, 6, 7, 8, 9}


# ---------------------------------------------------------------------------
# Font registration — executed at module import time (M-1 fix)
# ---------------------------------------------------------------------------
# Running registration once at import eliminates the lazy-flag race condition
# where two concurrent requests could both observe _FONT_REGISTERED==False and
# double-register. Module-level code is serialised by the Python import system.
# A try/except guards against missing font files so import never hard-crashes;
# build_pdf() will still fail (via ReportLab) if fonts are absent, which
# surfaces the error at the right call site with a clear traceback.

try:
    pdfmetrics.registerFont(TTFont("DejaVu", str(_FONTS_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(_FONTS_DIR / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFontFamily(
        "DejaVu",
        normal="DejaVu",
        bold="DejaVu-Bold",
        italic="DejaVu",
        boldItalic="DejaVu-Bold",
    )
except Exception as _font_err:  # noqa: BLE001
    import warnings

    warnings.warn(
        f"pdf_builder: DejaVu font registration failed ({_font_err}). "
        "PDF generation will fail if fonts are unavailable.",
        stacklevel=1,
    )


# ---------------------------------------------------------------------------
# Stylesheet
# ---------------------------------------------------------------------------


def _make_styles() -> dict:
    """Return a dict of ParagraphStyle objects keyed by logical name.

    All styles use the DejaVu family — never Helvetica — so Unicode characters
    (Vietnamese diacritics, accented French) render correctly.
    """
    base = getSampleStyleSheet()
    # Suppress unused variable; we build from scratch to guarantee DejaVu
    _ = base

    h1 = ParagraphStyle(
        "h1",
        fontName="DejaVu-Bold",
        fontSize=16,
        leading=20,
        spaceAfter=4,
    )
    h2 = ParagraphStyle(
        "h2",
        fontName="DejaVu",
        fontSize=10,
        leading=14,
        spaceAfter=2,
    )
    body = ParagraphStyle(
        "body",
        fontName="DejaVu",
        fontSize=9,
        leading=12,
    )
    body_italic = ParagraphStyle(
        "body_italic",
        fontName="DejaVu",
        fontSize=14,
        leading=18,
        textColor=colors.grey,
    )
    kpi_label = ParagraphStyle(
        "kpi_label",
        fontName="DejaVu",
        fontSize=7,
        leading=9,
        textColor=colors.grey,
        alignment=1,  # centre
    )
    kpi_value = ParagraphStyle(
        "kpi_value",
        fontName="DejaVu-Bold",
        fontSize=10,
        leading=13,
        alignment=1,  # centre
    )
    footer_style = ParagraphStyle(
        "footer_style",
        fontName="DejaVu",
        fontSize=8,
        leading=10,
    )
    # Table header cells: wrap inside the column, centred, bold.
    th = ParagraphStyle(
        "th",
        fontName="DejaVu-Bold",
        fontSize=7.5,
        leading=9,
        alignment=1,  # centre
    )
    # Body cell holding free text (worker name) that must wrap.
    cell = ParagraphStyle(
        "cell",
        fontName="DejaVu",
        fontSize=8,
        leading=10,
    )
    return {
        "th": th,
        "cell": cell,
        "h1": h1,
        "h2": h2,
        "body": body,
        "body_italic": body_italic,
        "kpi_label": kpi_label,
        "kpi_value": kpi_value,
        "footer": footer_style,
    }


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


@dataclass
class _AggRow:
    worker_id: str
    worker_name: str
    days_worked: float
    banked_hours: int
    bonus_full_days: int
    bonus_half_days: int
    priced_cost: float
    bonus_cost: float
    total_cost: float
    # "Đã trả" / "Còn nợ" (S3-BE-7): sums of the per-month figures, each month on its own.
    paid: Decimal = Decimal("0")
    owed: Decimal = Decimal("0")


def _aggregate_across_buckets(buckets: List[MonthBucket]) -> List[_AggRow]:
    """Sum per-worker fields across all buckets.

    Keyed by worker_id. First encounter wins for worker_name.
    Output sorted by worker_name (Unicode-stable).
    """
    agg: dict[str, _AggRow] = {}
    for bucket in buckets:
        for row in bucket.summary.rows:
            priced = float(row.total_cost) - float(row.bonus_cost)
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
                    bonus_cost=float(row.bonus_cost),
                    total_cost=float(row.total_cost),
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
                a.bonus_cost += float(row.bonus_cost)
                a.total_cost += float(row.total_cost)
                a.paid += pay.paid
                a.owed += pay.owed
    return sorted(agg.values(), key=lambda r: r.worker_name)


# ---------------------------------------------------------------------------
# Render helpers
# ---------------------------------------------------------------------------


def _header_cells(keys: List[str], styles: dict, locale: str = "en") -> list:
    """Header labels as Paragraphs, so ReportLab wraps them within their column."""
    return [Paragraph(_xml_escape(t(locale, key)), styles["th"]) for key in keys]


def _render_header(context: ExportContext, styles: dict) -> list:
    """Build header block for the export document.

    Project-wide: 4 paragraphs (title, project, range, generated).
    Single-worker: same 4 + extra worker line with name and daily rate.
    """
    locale = context.locale
    elements = [
        Paragraph(_xml_escape(t(locale, "title")), styles["h1"]),
        Paragraph(_xml_escape(t(locale, "project", name=context.project_name)), styles["h2"]),
        Paragraph(
            _xml_escape(range_label(context.range.from_month, context.range.to_month, locale)),
            styles["h2"],
        ),
        Paragraph(
            _xml_escape(
                t(
                    locale,
                    "generated",
                    at=format_generated_at(context.generated_at),
                    email=context.generated_by_email,
                )
            ),
            styles["h2"],
        ),
    ]

    if context.worker_name is not None:
        # When the rate changed during the range, each rate is printed with its dates
        # so the header does not contradict the day costs priced from the timeline.
        line = worker_rate_line(context.worker_name, context.worker_daily_rate, context.worker_rate_periods, locale)
        elements.append(Paragraph(_xml_escape(line), styles["h2"]))

    return elements


def _render_kpi_table(buckets: List[MonthBucket], styles: dict, locale: str = "en") -> list:
    """Build a 1-row × 5-column KPI mini-table summarising all buckets."""
    total_cost = Decimal("0")
    total_days: float = 0.0
    total_bonus_cost = Decimal("0")
    total_bonus_days: float = 0.0
    total_banked_hours = 0

    for bucket in buckets:
        s = bucket.summary
        total_cost += Decimal(str(s.total_cost))
        total_days += float(s.total_days)
        total_bonus_cost += Decimal(str(s.total_bonus_cost))
        total_bonus_days += float(s.total_bonus_days)
        total_banked_hours += s.total_banked_hours

    kpi_data = [
        # Labels row
        [Paragraph(_xml_escape(t(locale, key)), styles["kpi_label"]) for key in _KPI_LABELS],
        # Values row
        [
            Paragraph(format_eur_fr(total_cost), styles["kpi_value"]),
            Paragraph(_format_days(total_days), styles["kpi_value"]),
            Paragraph(format_eur_fr(total_bonus_cost), styles["kpi_value"]),
            Paragraph(_format_fr_float(total_bonus_days), styles["kpi_value"]),
            Paragraph(str(total_banked_hours), styles["kpi_value"]),
        ],
    ]

    kpi_table = Table(kpi_data, colWidths="*")
    kpi_table.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.5, colors.lightgrey),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F0F4FA")),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    return [kpi_table]


def _render_breakdown_table(buckets: List[MonthBucket], styles: dict, usable_width: float, locale: str = "en") -> list:
    """Build per-worker breakdown table aggregated across all months."""
    agg_rows = _aggregate_across_buckets(buckets)

    # Compute column widths proportionally from weights
    total_weight = sum(_BREAKDOWN_COL_WEIGHTS)
    col_widths = [usable_width * (w / total_weight) for w in _BREAKDOWN_COL_WEIGHTS]

    # Build table data: header row + one row per worker
    table_data = [_header_cells(_BREAKDOWN_HEADERS, styles, locale)]

    for agg in agg_rows:
        table_data.append(
            [
                Paragraph(_xml_escape(agg.worker_name), styles["cell"]),
                _format_days(agg.days_worked),
                str(agg.banked_hours),
                str(agg.bonus_full_days),
                str(agg.bonus_half_days),
                format_eur_fr(Decimal(str(agg.priced_cost))),
                format_eur_fr(Decimal(str(agg.bonus_cost))),
                format_eur_fr(Decimal(str(agg.total_cost))),
                format_eur_fr(agg.paid),
                format_eur_fr(agg.owed),
            ]
        )

    # TOTAL row so the sums can be read straight off the table (and match the KPIs).
    has_total = len(agg_rows) > 1
    if has_total:
        table_data.append(
            [
                Paragraph("<b>" + _xml_escape(t(locale, "total_row")) + "</b>", styles["cell"]),
                _format_days(sum(a.days_worked for a in agg_rows)),
                str(sum(a.banked_hours for a in agg_rows)),
                str(sum(a.bonus_full_days for a in agg_rows)),
                str(sum(a.bonus_half_days for a in agg_rows)),
                format_eur_fr(sum((Decimal(str(a.priced_cost)) for a in agg_rows), Decimal("0"))),
                format_eur_fr(sum((Decimal(str(a.bonus_cost)) for a in agg_rows), Decimal("0"))),
                format_eur_fr(sum((Decimal(str(a.total_cost)) for a in agg_rows), Decimal("0"))),
                format_eur_fr(sum((a.paid for a in agg_rows), Decimal("0"))),
                format_eur_fr(sum((a.owed for a in agg_rows), Decimal("0"))),
            ]
        )

    style_cmds = [
        # Header row styling
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTNAME", (0, 0), (-1, 0), "DejaVu-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 8),
        # Body font
        ("FONTNAME", (0, 1), (-1, -1), "DejaVu"),
        ("FONTSIZE", (0, 1), (-1, -1), 8),
        # Borders
        ("BOX", (0, 0), (-1, -1), 0.5, colors.black),
        ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
        # Padding
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        # Left-align worker name column
        ("ALIGN", (0, 0), (0, -1), "LEFT"),
        # Right-align numeric/currency columns (all except first)
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("ALIGN", (1, 0), (-1, 0), "CENTER"),  # header centred even for numeric
    ]

    # Alternate row shading for body rows
    for i, _ in enumerate(agg_rows):
        if i % 2 == 1:
            style_cmds.append(("BACKGROUND", (0, i + 1), (-1, i + 1), colors.HexColor("#F7F9FC")))

    if has_total:
        style_cmds += [
            ("FONTNAME", (0, -1), (-1, -1), "DejaVu-Bold"),
            ("LINEABOVE", (0, -1), (-1, -1), 0.75, colors.black),
            ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F0F4FA")),
        ]

    table = Table(table_data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle(style_cmds))
    return [table]


# "Đã trả" / "Còn nợ" (S3-BE-7, B9) appended last: per month, the sums over the workers of
# that month's rows, so the TOTAL row equals the one of the breakdown table.
_BY_MONTH_HEADERS = [
    "col_month",
    "days",
    "banked_hrs",
    "bonus_days",
    "bonus_cost",
    "total_cost",
    "col_paid",
    "col_still_owed",
]
_BY_MONTH_COL_WEIGHTS = [2.6, 1.3, 1.3, 1.3, 2.2, 2.4, 2.2, 2.2]


def _render_by_month_table(buckets: List[MonthBucket], styles: dict, usable_width: float, locale: str = "en") -> list:
    """One row per month (days, banked hours, bonus, total) with a TOTAL row.

    The bonus is computed per month, so this is where a reader can check it.
    """
    total_weight = sum(_BY_MONTH_COL_WEIGHTS)
    col_widths = [usable_width * (w / total_weight) for w in _BY_MONTH_COL_WEIGHTS]
    table_data = [_header_cells(_BY_MONTH_HEADERS, styles, locale)]
    tot_days = 0.0
    tot_banked = 0
    tot_bonus_days = 0.0
    tot_bonus = Decimal("0")
    tot_cost = Decimal("0")
    tot_paid = Decimal("0")
    tot_owed = Decimal("0")
    for bucket in buckets:
        s = bucket.summary
        bonus = Decimal(str(s.total_bonus_cost))
        cost = Decimal(str(s.total_cost))
        paid = sum((bucket.pay_of(r.worker_id).paid for r in s.rows), Decimal("0"))
        owed = sum((bucket.pay_of(r.worker_id).owed for r in s.rows), Decimal("0"))
        tot_paid += paid
        tot_owed += owed
        tot_days += float(s.total_days)
        tot_banked += s.total_banked_hours
        tot_bonus_days += float(s.total_bonus_days)
        tot_bonus += bonus
        tot_cost += cost
        table_data.append(
            [
                Paragraph(_xml_escape(month_label(bucket.month, locale)), styles["cell"]),
                _format_days(float(s.total_days)),
                str(s.total_banked_hours),
                _format_days(float(s.total_bonus_days)),
                format_eur_fr(bonus),
                format_eur_fr(cost),
                format_eur_fr(paid),
                format_eur_fr(owed),
            ]
        )
    table_data.append(
        [
            Paragraph("<b>" + _xml_escape(t(locale, "total_row")) + "</b>", styles["cell"]),
            _format_days(tot_days),
            str(tot_banked),
            _format_days(tot_bonus_days),
            format_eur_fr(tot_bonus),
            format_eur_fr(tot_cost),
            format_eur_fr(tot_paid),
            format_eur_fr(tot_owed),
        ]
    )
    table = Table(table_data, colWidths=col_widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("FONTNAME", (0, 1), (-1, -1), "DejaVu"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.black),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                ("FONTNAME", (0, -1), (-1, -1), "DejaVu-Bold"),
                ("LINEABOVE", (0, -1), (-1, -1), 0.75, colors.black),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F0F4FA")),
            ]
        )
    )
    return [Paragraph(_xml_escape(t(locale, "by_month")), styles["h2"]), Spacer(1, 2 * mm), table]


# ---------------------------------------------------------------------------
# Day log section — combined [Date | Activity | Description] per day
# ---------------------------------------------------------------------------

# Column weight ratios: Date (narrow), Activity/title (medium), Description (wide)
_DAY_LOG_COL_WEIGHTS = [2, 4, 6]

# Heading style for each per-month day-log sub-section
_DAY_LOG_SECTION_HEADER_STYLE_NAME = "h2"


def _render_day_log_section(
    buckets: List[MonthBucket],
    styles: dict,
    usable_width: float,
    worker_scoped: bool = False,
    locale: str = "en",
) -> list:
    """Build the combined day-log section — one block per month with activities or descriptions.

    For each bucket that has at least one activity OR day description, renders:
      - A sub-heading: "Day log — <Mon YYYY>"
      - A table [Date | Activity | Description] with one row per date in the
        sorted union of (activity dates ∪ day-description dates). Either the
        Activity or Description column may be empty for a given date.

    Date cells use dd/mm/YYYY format (consistent with generated_at formatting).
    Text cells wrap via Paragraph so long content reflows naturally.

    Styling mirrors _render_breakdown_table: DejaVu-Bold header on light-grey,
    0.5 BOX, 0.25 INNERGRID, alternate row shading #F7F9FC.

    Args:
        buckets: All month buckets (chronological order preserved).
        styles:  Style dict from _make_styles().
        usable_width: Printable page width in points (A4 minus margins).

    Returns:
        List of ReportLab flowable elements to extend onto the story.
    """
    total_weight = sum(_DAY_LOG_COL_WEIGHTS)
    col_widths = [usable_width * (w / total_weight) for w in _DAY_LOG_COL_WEIGHTS]

    elements: list = []

    for bucket in buckets:
        activities = getattr(bucket, "activities", None) or []
        day_descriptions = getattr(bucket, "day_descriptions", None) or []

        if not activities and not day_descriptions:
            continue

        # Build lookup maps keyed by ISO date string for O(1) access
        activity_by_date: dict = {a.date: a for a in activities}
        description_by_date: dict = {d.date: d for d in day_descriptions}

        # Sorted union of all dates that have either kind of data
        all_dates = sorted(set(activity_by_date) | set(description_by_date))

        # Single-worker export: restrict the day log to dates the worker actually
        # worked (has a labor entry that month). Activities/descriptions are
        # project-level, so without this a per-person PDF would list site days the
        # person wasn't on. daily_entries is already worker-scoped by the use-case.
        if worker_scoped:
            worked_dates = {e.date for e in (getattr(bucket, "daily_entries", None) or [])}
            all_dates = [d for d in all_dates if d in worked_dates]

        if not all_dates:
            continue

        # Per-month sub-heading
        elements.append(Spacer(1, 4 * mm))
        elements.append(
            Paragraph(
                _xml_escape(t(locale, "day_log", month=month_label(bucket.month, locale))),
                styles[_DAY_LOG_SECTION_HEADER_STYLE_NAME],
            )
        )

        # Table header + data rows
        table_data = [_header_cells(["date", "activity", "description"], styles, locale)]

        for iso_date in all_dates:
            # Reformat ISO 'YYYY-MM-DD' → 'dd/mm/YYYY' for visual consistency
            try:
                parts = iso_date.split("-")
                formatted_date = f"{parts[2]}/{parts[1]}/{parts[0]}"
            except Exception:
                formatted_date = iso_date

            activity = activity_by_date.get(iso_date)
            description = description_by_date.get(iso_date)

            activity_cell = Paragraph(_xml_escape(activity.title), styles["body"]) if activity else ""
            description_cell = Paragraph(_xml_escape(description.description), styles["body"]) if description else ""

            table_data.append([_xml_escape(formatted_date), activity_cell, description_cell])

        style_cmds = [
            # Header row
            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
            ("FONTNAME", (0, 0), (-1, 0), "DejaVu-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 8),
            # Body font
            ("FONTNAME", (0, 1), (-1, -1), "DejaVu"),
            ("FONTSIZE", (0, 1), (-1, -1), 8),
            # Borders
            ("BOX", (0, 0), (-1, -1), 0.5, colors.black),
            ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
            # Padding
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            # Left-align all columns
            ("ALIGN", (0, 0), (-1, -1), "LEFT"),
            # Centre header row
            ("ALIGN", (0, 0), (-1, 0), "CENTER"),
            # Top-align cell content so multi-line text aligns with the date
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]

        # Alternate row shading for readability
        for i in range(len(all_dates)):
            if i % 2 == 1:
                style_cmds.append(("BACKGROUND", (0, i + 1), (-1, i + 1), colors.HexColor("#F7F9FC")))

        table = Table(table_data, colWidths=col_widths, repeatRows=1)
        table.setStyle(TableStyle(style_cmds))
        elements.append(table)

    return elements


# ---------------------------------------------------------------------------
# Footer callback
# ---------------------------------------------------------------------------


def _make_footer_callback(context: ExportContext):
    """Return a ReportLab canvas callback that draws a page-X footer.

    v1: draws "Page X" only (no X/Y — two-pass total page count is future work).
    """
    date_label = format_generated_at(context.generated_at, with_time=False)
    project_label = context.project_name

    def _footer(canvas, doc) -> None:  # type: ignore[no-untyped-def]
        canvas.saveState()
        canvas.setFont("DejaVu", 8)
        page_text = t(context.locale, "page", n=doc.page)
        right_text = f"{project_label} · {date_label}"

        y = 8 * mm
        canvas.drawString(15 * mm, y, page_text)
        canvas.drawRightString(A4[0] - 15 * mm, y, right_text)
        canvas.restoreState()

    return _footer


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def build_pdf(context: ExportContext, buckets: List[MonthBucket]) -> bytes:
    """Generate a PDF document and return raw bytes.

    Args:
        context: Export metadata (project name, range, generated_at, user email).
                 When context.worker_name is set, renders single-worker view.
        buckets: One MonthBucket per calendar month in the export range.

    Returns:
        Valid PDF bytes beginning with b"%PDF-".

    Empty-range behaviour:
        If all buckets have empty summary.rows, the PDF contains only the
        header + "No labor entries in range …" paragraph (no KPI / no table).

    Single-worker mode (context.worker_name is set):
        Header includes worker name + rate line.
        KPI table and breakdown table show only that worker's aggregated rows.
        (Daily detail is omitted — same as project-wide PDF; lives only in xlsx.)
    """
    buf = BytesIO()
    margin = 15 * mm
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=20 * mm,  # leave room for footer
    )

    # Usable page width (A4 width minus left + right margins)
    usable_width = A4[0] - 2 * margin

    styles = _make_styles()
    footer_cb = _make_footer_callback(context)

    # Determine empty-range case — summary.rows already scoped to worker by use-case
    all_empty = all(not bucket.summary.rows for bucket in buckets) if buckets else True
    # Day-log data (activities and/or day descriptions) is independent of labor charge
    # data — check separately using getattr so this code stays compatible with MonthBucket
    # instances that predate either field.
    has_day_log = any(getattr(b, "activities", None) or getattr(b, "day_descriptions", None) for b in buckets)

    story: list = []
    story.extend(_render_header(context, styles))
    story.append(Spacer(1, 6 * mm))

    if not all_empty:
        # KPI and breakdown tables work identically for both single-worker and
        # project-wide modes because the buckets are already pre-filtered by
        # worker_id in the use-case. The breakdown table will therefore contain
        # exactly one worker row in single-worker mode.
        story.extend(_render_kpi_table(buckets, styles, context.locale))
        story.append(Spacer(1, 6 * mm))
        story.extend(_render_breakdown_table(buckets, styles, usable_width, context.locale))
        story.append(Spacer(1, 2 * mm))
        story.append(Paragraph(_xml_escape(t(context.locale, "bonus_rule")), styles["body_italic"]))
        if len(buckets) > 1:
            story.append(Spacer(1, 6 * mm))
            story.extend(_render_by_month_table(buckets, styles, usable_width, context.locale))

    # Render the day-log first so we can tell whether it actually produced rows.
    # In single-worker mode it is filtered to the worker's worked days, which can
    # legitimately leave it empty even when the project has activities — in that
    # case we must NOT emit a leading spacer (stray gap).
    day_log_elements = (
        _render_day_log_section(
            buckets,
            styles,
            usable_width,
            worker_scoped=context.worker_name is not None,
            locale=context.locale,
        )
        if has_day_log
        else []
    )
    if day_log_elements:
        # A leading spacer separates it from the header (empty-entries case) or
        # from the breakdown table (normal case).
        story.append(Spacer(1, 6 * mm))
        story.extend(day_log_elements)

    if all_empty and not day_log_elements:
        # Nothing meaningful to show — emit a human-readable placeholder instead of
        # leaving the PDF completely blank after the header.
        story.append(
            Paragraph(
                _xml_escape(
                    t(
                        context.locale,
                        "no_entries_range",
                        start=month_label(context.range.from_month, context.locale),
                        end=month_label(context.range.to_month, context.locale),
                    )
                ),
                styles["body_italic"],
            )
        )

    doc.build(story, onFirstPage=footer_cb, onLaterPages=footer_cb)
    return buf.getvalue()
