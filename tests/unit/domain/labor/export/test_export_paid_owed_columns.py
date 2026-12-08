"""S3-BE-7 (B9): "Đã trả" and "Còn nợ", the two last columns of the labor export.

Owner, Part B line 9 = A; PO note 1 of wave 6. Per worker and month, "Đã trả" = the labor
payments tagged with that worker and month and "Còn nợ" = max(0, earned − paid) of that
month alone: a range adds the months' own figures, an overpaid month owes 0,00 and is never
netted against another month. The figures come from GetOwedWorkersUseCase (S3-BE-1); the
builders only lay them out. Today's columns keep their place, names and values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from typing import List
from uuid import UUID, uuid4

import openpyxl
import pytest
from pypdf import PdfReader

from app.application.labor.export_labor_usecase import ExportLaborRequest, ExportLaborUseCase
from app.application.labor.get_labor_summary import LaborSummaryResponse, WorkerCostSummary
from app.application.labor.owed_workers_usecase import OwedMonth, OwedWorker, OwedWorkersResult
from app.domain.labor.export.labels import SUPPORTED_LOCALES, t
from app.domain.labor.export.models import ExportContext, ExportRange, MonthBucket, WorkerMonthPay
from app.domain.labor.export.pdf_builder import build_pdf
from app.domain.labor.export.xlsx_builder import EUR_FR_FORMAT, build_xlsx

# Today's header keys of the per-worker tables, in order (before S3-BE-7).
_OLD_SUMMARY_KEYS = [
    "worker",
    "days",
    "banked_hrs",
    "bonus_full",
    "bonus_half",
    "priced_cost",
    "bonus_cost",
    "total_priced_bonus",
]

W1, W2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


def _row(worker_id: str, name: str, total: float) -> WorkerCostSummary:
    return WorkerCostSummary(
        worker_id=worker_id,
        worker_name=name,
        days_worked=10,
        total_cost=total,
        banked_hours=0,
        bonus_full_days=0,
        bonus_half_days=0,
        bonus_cost=0.0,
    )


def _summary(*rows: WorkerCostSummary) -> LaborSummaryResponse:
    return LaborSummaryResponse(
        rows=list(rows),
        total_days=sum(r.days_worked for r in rows),
        total_cost=sum(r.total_cost for r in rows),
        total_banked_hours=0,
        total_bonus_days=0.0,
        total_bonus_cost=0.0,
    )


def _ctx(locale: str = "vi", worker_name: str | None = None) -> ExportContext:
    return ExportContext(
        project_name="Nhà 5 – Vitry",
        project_id=uuid4(),
        range=ExportRange(from_month=date(2026, 10, 1), to_month=date(2026, 11, 1)),
        generated_at=datetime(2026, 12, 8, 16, 0),
        generated_by_email="admin@example.com",
        worker_name=worker_name,
        locale=locale,
    )


def _pay(paid: str, owed: str) -> WorkerMonthPay:
    return WorkerMonthPay(paid=Decimal(paid), owed=Decimal(owed))


def _buckets() -> List[MonthBucket]:
    """October: Sơn overpaid (earned 3 690, paid 3 890 → owes 0,00), Tâm settled.
    November: Sơn owes 1 200,00 (nothing paid), Tâm owes 575,00 of 2 875,00."""
    return [
        MonthBucket(
            month=date(2026, 10, 1),
            summary=_summary(_row(W1, "Hoàng Văn Sơn", 3690.0), _row(W2, "Nguyễn Văn Tâm", 2300.0)),
            daily_entries=[],
            pay={W1: _pay("3890.00", "0"), W2: _pay("2300.00", "0")},
        ),
        MonthBucket(
            month=date(2026, 11, 1),
            summary=_summary(_row(W1, "Hoàng Văn Sơn", 1200.0), _row(W2, "Nguyễn Văn Tâm", 2875.0)),
            daily_entries=[],
            pay={W1: _pay("0", "1200.00"), W2: _pay("2300.00", "575.00")},
        ),
    ]


def _sheet_rows(wb, index: int) -> list:
    return list(wb[wb.sheetnames[index]].iter_rows(values_only=True))


def _header_row(rows: list, first: str) -> int:
    return next(i for i, r in enumerate(rows) if r and r[0] == first)


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_xlsx_old_header_is_a_strict_prefix_and_the_two_columns_come_last(locale):
    wb = openpyxl.load_workbook(BytesIO(build_xlsx(_ctx(locale), _buckets())))
    old = [t(locale, k) for k in _OLD_SUMMARY_KEYS]
    for index in range(len(wb.sheetnames)):  # Summary and each month
        rows = _sheet_rows(wb, index)
        header = list(rows[_header_row(rows, old[0])])
        assert header[: len(old)] == old
        assert header[len(old) :] == [t(locale, "col_paid"), t(locale, "col_still_owed")]


def test_xlsx_vietnamese_headers_letter_for_letter():
    rows = _sheet_rows(openpyxl.load_workbook(BytesIO(build_xlsx(_ctx("vi"), _buckets()))), 0)
    assert list(rows[_header_row(rows, "Nhân công")])[-2:] == ["Đã trả", "Còn nợ"]


def test_xlsx_each_month_stands_alone_and_the_summary_adds_the_months_own_figures():
    wb = openpyxl.load_workbook(BytesIO(build_xlsx(_ctx("vi"), _buckets())))
    summary = _sheet_rows(wb, 0)
    by_name = {r[0]: r for r in summary[_header_row(summary, "Nhân công") + 1 :] if r and r[0]}
    # Sơn: October overpaid by 200 owes 0, November owes 1 200 → 1 200, never 1 000.
    assert by_name["Hoàng Văn Sơn"][8:10] == (3890, 1200)
    assert by_name["Nguyễn Văn Tâm"][8:10] == (4600, 575)
    assert by_name["TỔNG"][8:10] == (8490, 1775)

    october, november = _sheet_rows(wb, 1), _sheet_rows(wb, 2)
    oct_rows = {r[0]: r for r in october[_header_row(october, "Nhân công") + 1 :] if r and r[0]}
    nov_rows = {r[0]: r for r in november[_header_row(november, "Nhân công") + 1 :] if r and r[0]}
    assert oct_rows["Hoàng Văn Sơn"][8:10] == (3890, 0)
    assert nov_rows["Hoàng Văn Sơn"][8:10] == (0, 1200)
    assert nov_rows["TỔNG"][8:10] == (2300, 1775)


def test_xlsx_zero_is_a_written_amount_in_the_money_format():
    wb = openpyxl.load_workbook(BytesIO(build_xlsx(_ctx("vi"), _buckets())))
    ws = wb[wb.sheetnames[1]]  # October: both owe 0,00
    rows = list(ws.iter_rows())
    hdr = next(i for i, r in enumerate(rows) if r[0].value == "Nhân công")
    for row in rows[hdr + 1 : hdr + 4]:
        for cell in row[8:10]:
            assert cell.value is not None and cell.number_format == EUR_FR_FORMAT
    assert rows[hdr + 1][9].value == 0


def test_xlsx_without_figures_the_columns_read_zero():
    """An older caller that passes no `pay` (MonthBucket default) gets 0,00, never a crash."""
    buckets = [MonthBucket(month=b.month, summary=b.summary, daily_entries=[]) for b in _buckets()]
    rows = _sheet_rows(openpyxl.load_workbook(BytesIO(build_xlsx(_ctx("en"), buckets))), 0)
    body = [r for r in rows[_header_row(rows, "Worker") + 1 :] if r and r[0]]
    assert all(r[8:10] == (0, 0) for r in body)


def test_xlsx_single_worker_months_carry_the_two_columns():
    buckets = [
        MonthBucket(month=b.month, summary=_summary(b.summary.rows[0]), daily_entries=[], pay=b.pay) for b in _buckets()
    ]
    rows = _sheet_rows(openpyxl.load_workbook(BytesIO(build_xlsx(_ctx("vi", "Hoàng Văn Sơn"), buckets))), 0)
    headers = [i for i, r in enumerate(rows) if r and r[0] == "Nhân công"]
    assert len(headers) == 2  # one summary table per month
    assert [list(rows[i])[8:10] for i in headers] == [["Đã trả", "Còn nợ"]] * 2
    assert [rows[i + 1][8:10] for i in headers] == [(3890, 0), (0, 1200)]


def test_xlsx_daily_table_gets_no_new_column():
    rows = _sheet_rows(openpyxl.load_workbook(BytesIO(build_xlsx(_ctx("en"), _buckets()))), 1)
    daily = next(r for r in rows if r and r[0] == "Date")
    assert "Paid" not in daily and "Still owed" not in daily


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def _pdf_text(data: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(BytesIO(data)).pages)


def test_pdf_breakdown_and_by_month_tables_carry_the_two_columns():
    text = _pdf_text(build_pdf(_ctx("vi"), _buckets()))
    assert "Đã trả" in text and "Còn nợ" in text
    # Breakdown TOTAL: … 6 990,00 + 5 175,00 → paid 8 490,00, still owed 1 775,00.
    assert "8 490,00 €" in text and "1 775,00 €" in text
    # By-month rows: October 6 190,00 paid… owed 0,00; November paid 2 300,00, owed 1 775,00.
    assert "6 190,00 €" in text and "0,00 €" in text


@pytest.mark.parametrize("table", ["_BY_MONTH", "_BREAKDOWN"])
@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_pdf_every_header_word_fits_its_column(table, locale):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth

    from app.domain.labor.export import pdf_builder

    headers = getattr(pdf_builder, f"{table}_HEADERS")
    weights = getattr(pdf_builder, f"{table}_COL_WEIGHTS")
    assert len(headers) == len(weights)
    th = pdf_builder._make_styles()["th"]
    usable = A4[0] - 2 * 15 * mm
    for key, weight in zip(headers, weights):
        room = usable * weight / sum(weights) - 8
        widest = max(stringWidth(word, th.fontName, th.fontSize) for word in t(locale, key).split())
        assert widest <= room, (key, locale)


def test_pdf_an_amount_of_six_digits_fits_its_column():
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth

    from app.domain.labor.export import pdf_builder

    weights = pdf_builder._BREAKDOWN_COL_WEIGHTS
    cell = (A4[0] - 2 * 15 * mm) * weights[-1] / sum(weights)
    # Right-aligned: the text may use the left padding, never cross the cell's border.
    assert stringWidth("123 456,78 €", "DejaVu", 8) + 4 <= cell


# ---------------------------------------------------------------------------
# Use case: the figures are S3-BE-1's, per month, filtered to the worker asked for
# ---------------------------------------------------------------------------


@dataclass
class _FakeOwed:
    workers: List[OwedWorker]
    calls: list = field(default_factory=list)

    def execute(self, request):
        self.calls.append(request)
        return OwedWorkersResult(as_of=date(2026, 12, 8), workers=self.workers)


def _owed_worker(worker_id: str, months: list[tuple[str, str, str]]) -> OwedWorker:
    return OwedWorker(
        worker_id=UUID(worker_id),
        name="x",
        is_active=True,
        owed=Decimal("0"),
        overpaid=Decimal("0"),
        unassigned_paid=Decimal("0"),
        months=[OwedMonth(month=m, earned=Decimal(e), paid=Decimal(p)) for m, e, p in months],
    )


def _use_case(owed) -> tuple:
    project_id = uuid4()

    class _Repo:
        def find_by_id(self, _id):
            from types import SimpleNamespace

            if _id == project_id:
                return SimpleNamespace(id=project_id, name="Vitry", address=None, code=None)
            return SimpleNamespace(id=_id, project_id=project_id, person_name="Sơn", name="Sơn", daily_rate=None)

    class _Summary:
        def execute(self, req):
            return _summary(_row(W1, "Hoàng Văn Sơn", 1.0))

    class _Entries:
        def execute(self, req):
            return []

    uc = ExportLaborUseCase(
        worker_repo=_Repo(),
        entry_repo=None,
        summary_usecase=_Summary(),
        list_entries_usecase=_Entries(),
        project_repo=_Repo(),
        owed_workers_usecase=owed,
    )
    return uc, project_id


def test_use_case_reads_the_per_month_figures_of_s3_be_1(monkeypatch):
    owed = _FakeOwed(
        [
            _owed_worker(W1, [("2026-11", "1200.00", "0.00"), ("2026-10", "3690.00", "3890.00")]),
            _owed_worker(W2, [("2026-11", "2875.00", "2300.00")]),
        ]
    )
    uc, project_id = _use_case(owed)
    seen: list = []
    monkeypatch.setattr(
        "app.domain.labor.export.xlsx_builder.build_xlsx", lambda ctx, buckets: seen.extend(buckets) or b"x"
    )
    uc.execute(
        ExportLaborRequest(
            project_id=project_id, from_month="2026-10", to_month="2026-12", format="xlsx", acting_user_email="a"
        )
    )
    assert owed.calls[0].include_settled is True and owed.calls[0].month is None
    by_month = {b.month: b for b in seen}
    assert by_month[date(2026, 10, 1)].pay_of(W1) == WorkerMonthPay(Decimal("3890.00"), Decimal("0"))
    assert by_month[date(2026, 11, 1)].pay_of(W1) == WorkerMonthPay(Decimal("0.00"), Decimal("1200.00"))
    assert by_month[date(2026, 11, 1)].pay_of(W2) == WorkerMonthPay(Decimal("2300.00"), Decimal("575.00"))
    # A month with nothing earned or paid reads zeros.
    assert by_month[date(2026, 12, 1)].pay_of(W1) == WorkerMonthPay(Decimal("0"), Decimal("0"))


def test_use_case_single_worker_keeps_only_that_worker(monkeypatch):
    owed = _FakeOwed(
        [_owed_worker(W1, [("2026-11", "1200.00", "0.00")]), _owed_worker(W2, [("2026-11", "2875.00", "2300.00")])]
    )
    uc, project_id = _use_case(owed)
    seen: list = []
    monkeypatch.setattr(
        "app.domain.labor.export.xlsx_builder.build_xlsx", lambda ctx, buckets: seen.extend(buckets) or b"x"
    )
    uc.execute(
        ExportLaborRequest(
            project_id=project_id,
            worker_id=UUID(W1),
            from_month="2026-11",
            to_month="2026-11",
            format="xlsx",
            acting_user_email="a",
        )
    )
    assert set(seen[0].pay) == {W1}
