"""S3-BE-7 (B9), expense export: the four new XLSX columns and the two lines of the PDF.

PO note 1 and Q2 (wave 6, ``dev/po-check-wave6.md``):
- XLSX: "Chưa thuế (HT)", "Thuế (TVA)", "Quỹ", "Tình trạng hoàn" after today's last column
  of every list of expense rows (the summary list and each type sheet); totals as today.
- PDF: the list of page 1 keeps its six columns; an expense's own page gets "Quỹ: …" and
  "Tình trạng hoàn: …" under its totals, each only when its XLSX cell is not empty.

The ``*_BEFORE`` texts were printed by the export of ``e26bc1e`` (before S3-BE-7) for the
same bundle, so "unchanged" here means letter for letter what was printed before.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import UUID

import openpyxl
import pytest
from pypdf import PdfReader

from app.domain.entities.invoice import InvoiceType
from app.domain.invoice.export.models import InvoiceBundle, TypeSubtotal
from app.domain.invoice.export.pdf_builder import build_pdf
from app.domain.invoice.export.xlsx_builder import EUR_FR_FORMAT, build_xlsx
from app.domain.value_objects.invoice_item import InvoiceItem
from tests.unit.invoice_export.test_pdf_builder import _make_bundle, _make_context, _make_invoice

COMPANY_METHOD = UUID("00000000-0000-0000-0000-0000000000c0")
PERSONAL_METHOD = UUID("00000000-0000-0000-0000-0000000000e0")

OLD_LIST_HEADERS = {
    "vi": ("Số HĐ", "Ngày", "Loại", "Người nhận", "Phương thức thanh toán", "Số dòng", "Tổng"),
    "fr": ("N°", "Date", "Type", "Destinataire", "Moyen de paiement", "Lignes", "Total"),
    "en": ("No.", "Date", "Type", "Recipient", "Payment method", "Items", "Total"),
}
OLD_TYPE_SHEET_HEADERS = {
    "vi": ("Số HĐ", "Ngày", "Người nhận", "Phương thức thanh toán", "Số dòng", "Tổng"),
    "fr": ("N°", "Date", "Destinataire", "Moyen de paiement", "Lignes", "Total"),
    "en": ("No.", "Date", "Recipient", "Payment method", "Items", "Total"),
}
OLD_LABOR_SHEET_HEADERS = {
    "vi": ("Số HĐ", "Ngày", "Người nhận", "Phương thức thanh toán", "Số dòng", "Tháng lương", "Tổng"),
    "fr": ("N°", "Date", "Destinataire", "Moyen de paiement", "Lignes", "Mois de paie", "Total"),
    "en": ("No.", "Date", "Recipient", "Payment method", "Items", "Payment month", "Total"),
}
NEW_HEADERS = {
    "vi": ("Chưa thuế (HT)", "Thuế (TVA)", "Quỹ", "Tình trạng hoàn"),
    "fr": ("HT", "TVA", "Caisse", "Statut du remboursement"),
    "en": ("Excl. VAT", "VAT", "Purse", "Refund status"),
}
REFUND_WORDS = {
    "vi": ("Chờ công ty hoàn", "Chờ ngân hàng hoàn", "Đã hoàn"),
    "fr": ("À rembourser par l'entreprise", "À rembourser par la banque", "Remboursé"),
    "en": ("Awaiting company refund", "Awaiting bank refund", "Refunded"),
}


def _ctx(locale: str, with_methods: bool = True):
    ctx = dataclasses.replace(_make_context(), locale=locale)
    if with_methods:
        ctx = dataclasses.replace(
            ctx,
            company_payment_method_ids=frozenset({COMPANY_METHOD}),
            personal_payment_method_ids=frozenset({PERSONAL_METHOD}),
        )
    return ctx


def _expense(number: str, day: int, amount: str = "80.00", **updates):
    inv = _make_invoice(
        invoice_type=InvoiceType.MATERIALS_SERVICES,
        amount=Decimal(amount),
        recipient=f"Fournisseur {number}",
        issue_date=date(2026, 1, day),
        invoice_number=number,
    )
    return inv.with_updates(**updates) if updates else inv


def _pdf_invoices():
    """The bundle the ``*_BEFORE`` texts were printed from (E-001 page 2, E-002 page 3, E-003 page 4)."""
    e1 = _make_invoice(
        invoice_type=InvoiceType.MATERIALS_SERVICES,
        amount=Decimal("120.00"),
        recipient="Cửa hàng A",
        issue_date=date(2026, 1, 5),
        invoice_number="E-001",
    )
    e2 = _make_invoice(
        invoice_type=InvoiceType.MATERIALS_SERVICES,
        recipient="Brico",
        issue_date=date(2026, 1, 6),
        invoice_number="E-002",
    ).with_updates(
        items=[InvoiceItem(description="Vis", quantity=Decimal("2"), unit_price=Decimal("50.00"), vat_rate=20)],
        payment_method_id=PERSONAL_METHOD,
        refundable_status="refundable",
    )
    e3 = _make_invoice(
        invoice_type=InvoiceType.MATERIALS_SERVICES,
        amount=Decimal("80.00"),
        recipient="Leroy",
        issue_date=date(2026, 1, 7),
        invoice_number="E-003",
    ).with_updates(payment_method_id=COMPANY_METHOD, refundable_status="refund_pending")
    return [e1, e2, e3]


def _pdf_pages(locale: str) -> list[str]:
    pdf = build_pdf(_ctx(locale), _make_bundle(_pdf_invoices()))
    return [" ".join((p.extract_text() or "").split()) for p in PdfReader(BytesIO(pdf)).pages]


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------


def _xlsx_invoices():
    """One row per case of the four columns (PO note 1.2 and Q13)."""
    vat_line = InvoiceItem(description="Vis", quantity=Decimal("3"), unit_price=Decimal("1.50"), vat_rate=20)
    reduced_line = InvoiceItem(
        description="Colle", quantity=Decimal("1"), unit_price=Decimal("0.123"), vat_rate=Decimal("5.5")
    )
    plain_line = InvoiceItem(description="Sable", quantity=Decimal("1"), unit_price=Decimal("10.00"))
    return [
        # no rate, no method, never tracked: four empty cells
        _expense("E-001", 5),
        # with VAT (one line of two), personal purse, marked refundable: both words
        _expense(
            "E-002",
            6,
            items=[vat_line, reduced_line, plain_line],
            payment_method_id=PERSONAL_METHOD,
            refundable_status="refundable",
        ),
        # company purse, refund requested: the bank only
        _expense("E-003", 7, payment_method_id=COMPANY_METHOD, refundable_status="refund_pending"),
        # personal purse refunded by the bank alone: the company still owes it
        _expense("E-004", 8, payment_method_id=PERSONAL_METHOD, refundable_status="refunded", refunded_by="bank"),
        # personal method, refunded by the company: company purse, the bank is still awaited (B-126)
        _expense("E-005", 9, payment_method_id=PERSONAL_METHOD, refundable_status="refunded", refunded_by="company"),
        # refunded by both: done
        _expense("E-006", 10, payment_method_id=COMPANY_METHOD, refundable_status="refunded", refunded_by="both"),
        # a funds release with a VAT line: funding, so no HT / TVA, no purse, no refund state
        _make_invoice(
            invoice_type=InvoiceType.RELEASED_FUNDS,
            recipient="Banque",
            issue_date=date(2026, 1, 11),
            invoice_number="R-001",
        ).with_updates(items=[vat_line]),
        # a labor row, no method
        _make_invoice(
            invoice_type=InvoiceType.LABOR,
            amount=Decimal("300.00"),
            recipient="Equipe",
            issue_date=date(2026, 1, 12),
            invoice_number="L-001",
        ),
    ]


def _workbook(locale: str):
    return openpyxl.load_workbook(BytesIO(build_xlsx(_ctx(locale), _make_bundle(_xlsx_invoices()))))


def _header_rows(ws, locale: str) -> list[tuple]:
    first = OLD_LIST_HEADERS[locale][0]
    return [tuple(c for c in row if c is not None) for row in ws.iter_rows(values_only=True) if row[0] == first]


def _rows_by_number(ws) -> dict:
    """{invoice number: (row cells, row index)} for the expense rows of a sheet."""
    numbers = {inv.invoice_number for inv in _xlsx_invoices()}
    return {row[0].value: row for row in ws.iter_rows() if isinstance(row[0].value, str) and row[0].value in numbers}


@pytest.mark.parametrize("locale", ["vi", "fr", "en"])
def test_xlsx_old_header_rows_are_a_strict_prefix_and_the_four_come_last(locale):
    wb = _workbook(locale)
    summary, *type_sheets = wb.worksheets
    list_headers = _header_rows(summary, locale)
    assert list_headers, "the summary has its list of expense rows"
    for header in list_headers:
        assert header == OLD_LIST_HEADERS[locale] + NEW_HEADERS[locale]
    assert len(type_sheets) == 3
    for ws in type_sheets:
        (header,) = _header_rows(ws, locale)
        old = OLD_LABOR_SHEET_HEADERS[locale] if len(header) == 11 else OLD_TYPE_SHEET_HEADERS[locale]
        assert header == old + NEW_HEADERS[locale], ws.title


def test_xlsx_vietnamese_headers_letter_for_letter():
    wb = _workbook("vi")
    (header, *_) = _header_rows(wb.worksheets[0], "vi")
    assert header[-4:] == ("Chưa thuế (HT)", "Thuế (TVA)", "Quỹ", "Tình trạng hoàn")


def _four(row, first_new_col: int) -> tuple:
    return tuple(c.value for c in row[first_new_col : first_new_col + 4])


def test_xlsx_summary_cells_follow_the_rules_of_note_1():
    ws = _workbook("vi").worksheets[0]
    rows = _rows_by_number(ws)
    first_new = len(OLD_LIST_HEADERS["vi"])
    assert _four(rows["E-001"], first_new) == (None, None, None, None)
    ht, tva, purse, refund = _four(rows["E-002"], first_new)
    # HT = Σ line HT, each to the cent; TVA = Total − HT: they add up to the Total cell.
    assert (ht, tva) == (14.62, 0.91)
    assert Decimal(str(ht)) + Decimal(str(tva)) == Decimal(str(rows["E-002"][first_new - 1].value))
    assert (purse, refund) == ("Quỹ cá nhân", "Chờ công ty hoàn; Chờ ngân hàng hoàn")
    assert _four(rows["E-003"], first_new) == (None, None, "Quỹ công ty", "Chờ ngân hàng hoàn")
    assert _four(rows["E-004"], first_new) == (None, None, "Quỹ cá nhân", "Chờ công ty hoàn")
    assert _four(rows["E-005"], first_new) == (None, None, "Quỹ công ty", "Chờ ngân hàng hoàn")
    assert _four(rows["E-006"], first_new) == (None, None, "Quỹ công ty", "Đã hoàn")
    assert _four(rows["R-001"], first_new) == (None, None, None, None)
    assert _four(rows["L-001"], first_new) == (None, None, None, None)
    for cell in rows["E-002"][first_new : first_new + 2]:
        assert cell.number_format == EUR_FR_FORMAT


def test_xlsx_type_sheets_carry_the_same_four_cells_as_the_summary():
    wb = _workbook("vi")
    summary = _rows_by_number(wb.worksheets[0])
    first_new = len(OLD_LIST_HEADERS["vi"])
    seen = set()
    for ws in wb.worksheets[1:]:
        header = _header_rows(ws, "vi")[0]
        sheet_first_new = len(header) - 4
        for number, row in _rows_by_number(ws).items():
            assert _four(row, sheet_first_new) == _four(summary[number], first_new), (ws.title, number)
            seen.add(number)
    assert seen == set(summary)


@pytest.mark.parametrize("locale", ["vi", "fr", "en"])
def test_xlsx_refund_cells_hold_words_only_never_an_amount(locale):
    company, bank, done = REFUND_WORDS[locale]
    allowed = {None, company, bank, done, f"{company}; {bank}"}
    wb = _workbook(locale)
    for ws in wb.worksheets:
        for header in _header_rows(ws, locale):
            refund_col = len(header) - 1
            for row in _rows_by_number(ws).values():
                value = row[refund_col].value
                assert value in allowed, (ws.title, value)
                assert value is None or not any(ch.isdigit() for ch in value)
    summary = _rows_by_number(wb.worksheets[0])
    assert summary["E-002"][len(OLD_LIST_HEADERS[locale]) + 3].value == f"{company}; {bank}"


def test_xlsx_total_rows_leave_the_four_cells_empty():
    wb = _workbook("vi")
    for ws in wb.worksheets:
        width = max(len(h) for h in _header_rows(ws, "vi"))
        for row in ws.iter_rows(values_only=True):
            label = row[0]
            if isinstance(label, str) and label.startswith("TỔNG"):
                assert all(c is None for c in row[width - 4 : width]), (ws.title, row)


def test_xlsx_without_the_company_methods_the_purse_cells_are_empty():
    """An older caller that passes no purse methods: "Quỹ" empty, the refund words still by status."""
    wb = openpyxl.load_workbook(BytesIO(build_xlsx(_ctx("vi", with_methods=False), _make_bundle(_xlsx_invoices()))))
    rows = _rows_by_number(wb.worksheets[0])
    first_new = len(OLD_LIST_HEADERS["vi"])
    assert {rows[n][first_new + 2].value for n in rows} == {None, "Quỹ công ty"}  # E-005: company-refunded
    assert rows["E-003"][first_new + 3].value == "Chờ ngân hàng hoàn"


def test_xlsx_cash_advance_is_company_money():
    advance = _make_invoice(amount=Decimal("300.00"), recipient="Chef", invoice_number="A-001").with_updates(
        is_cash_advance=True
    )
    bundle = InvoiceBundle(
        invoices=[advance],
        subtotals_by_type=[
            TypeSubtotal(type=InvoiceType.OTHERS, invoice_count=1, total_amount=Decimal("300.00"), is_cash_advance=True)
        ],
        grand_total=Decimal("0"),
        invoice_count=1,
    )
    wb = openpyxl.load_workbook(BytesIO(build_xlsx(_ctx("vi"), bundle)))
    (row,) = [r for r in wb.worksheets[0].iter_rows(values_only=True) if r[0] == "A-001"]
    assert row[len(OLD_LIST_HEADERS["vi"]) :] == (None, None, "Quỹ công ty", None)


# ---------------------------------------------------------------------------
# PDF (PO Q2, way 1)
# ---------------------------------------------------------------------------

LIST_PAGE_BEFORE = {
    "vi": (
        "Tạo bởi admin@example.com · 31/03/2026 14:00 Trang 1 Grand Canal Tower XUẤT CHI PHÍ Khoảng thời gian: "
        "Tháng 1 năm 2026 đến Tháng 3 năm 2026 · Tạo lúc 31/03/2026 14:00 bởi admin@example.com Số mục "
        "Tổng chi phí Vốn đã giải ngân Từ Đến 3 320,00 € 0,00 € Tháng 1 năm 2026 Tháng 3 năm 2026 Tổng theo loại "
        "Loại Số lượng Tổng Vật tư & dịch vụ 3 320,00 € TỔNG CHI PHÍ 320,00 € Chi phí Số HĐ Ngày Loại Người nhận "
        "Phương thức thanh toán Tổng E-001 05/01/2026 Vật tư & dịch vụ Cửa hàng A 120,00 € E-002 06/01/2026 "
        "Vật tư & dịch vụ Brico 120,00 € E-003 07/01/2026 Vật tư & dịch vụ Leroy 80,00 € TỔNG CHI PHÍ 320,00 €"
    ),
    "fr": (
        "Généré par admin@example.com · 31/03/2026 14:00 Page 1 Grand Canal Tower EXPORT DES DÉPENSES Période : "
        "janv. 2026 à mars 2026 · Généré le 31/03/2026 14:00 par admin@example.com Nombre d'écritures "
        "Total des dépenses Fonds débloqués Du Au 3 320,00 € 0,00 € janv. 2026 mars 2026 Sous-totaux par type "
        "Type Nombre Total Achats & prestations 3 320,00 € TOTAL DES DÉPENSES 320,00 € Dépenses N° Date Type "
        "Destinataire Moyen de paiement Total E-001 05/01/2026 Achats & prestations Cửa hàng A 120,00 € E-002 "
        "06/01/2026 Achats & prestations Brico 120,00 € E-003 07/01/2026 Achats & prestations Leroy 80,00 € "
        "TOTAL DES DÉPENSES 320,00 €"
    ),
    "en": (
        "Generated by admin@example.com · 31/03/2026 14:00 Page 1 Grand Canal Tower INVOICE EXPORT Range: "
        "Jan 2026 to Mar 2026 · Generated 31/03/2026 14:00 by admin@example.com Number of entries Total expenses "
        "Released funds From To 3 320,00 € 0,00 € Jan 2026 Mar 2026 Subtotals by type Type Count Total "
        "Materials & Services 3 320,00 € TOTAL EXPENSES 320,00 € Expenses No. Date Type Recipient Payment method "
        "Total E-001 05/01/2026 Materials & Services Cửa hàng A 120,00 € E-002 06/01/2026 Materials & Services "
        "Brico 120,00 € E-003 07/01/2026 Materials & Services Leroy 80,00 € TOTAL EXPENSES 320,00 €"
    ),
}

PLAIN_PAGE_BEFORE = {
    "vi": (
        "Tạo bởi admin@example.com · 31/03/2026 14:00 Trang 2 Grand Canal Tower HÓA ĐƠN Số hóa đơn E-001 Loại "
        "Vật tư & dịch vụ Ngày lập 05/01/2026 Người nhận Cửa hàng A Mô tả SL Đơn giá Tổng Consulting 1 "
        "120,00 € 120,00 € TỔNG 120,00 €"
    ),
    "fr": (
        "Généré par admin@example.com · 31/03/2026 14:00 Page 2 Grand Canal Tower FACTURE N° de facture E-001 "
        "Type Achats & prestations Date d'émission 05/01/2026 Destinataire Cửa hàng A Description Qté "
        "Prix unitaire Total Consulting 1 120,00 € 120,00 € TOTAL 120,00 €"
    ),
    "en": (
        "Generated by admin@example.com · 31/03/2026 14:00 Page 2 Grand Canal Tower INVOICE Invoice # E-001 Type "
        "Materials & Services Issue date 05/01/2026 Recipient Cửa hàng A Description Qty Unit price Total "
        "Consulting 1 120,00 € 120,00 € TOTAL 120,00 €"
    ),
}

COMPANY_PAGE_BEFORE = {
    "vi": (
        "Tạo bởi admin@example.com · 31/03/2026 14:00 Trang 4 Grand Canal Tower HÓA ĐƠN Số hóa đơn E-003 Loại "
        "Vật tư & dịch vụ Ngày lập 07/01/2026 Người nhận Leroy Mô tả SL Đơn giá Tổng Consulting 1 80,00 € "
        "80,00 € TỔNG 80,00 €"
    ),
    "fr": (
        "Généré par admin@example.com · 31/03/2026 14:00 Page 4 Grand Canal Tower FACTURE N° de facture E-003 "
        "Type Achats & prestations Date d'émission 07/01/2026 Destinataire Leroy Description Qté Prix unitaire "
        "Total Consulting 1 80,00 € 80,00 € TOTAL 80,00 €"
    ),
    "en": (
        "Generated by admin@example.com · 31/03/2026 14:00 Page 4 Grand Canal Tower INVOICE Invoice # E-003 Type "
        "Materials & Services Issue date 07/01/2026 Recipient Leroy Description Qty Unit price Total "
        "Consulting 1 80,00 € 80,00 € TOTAL 80,00 €"
    ),
}

COMPANY_PAGE_LINES = {
    "vi": ("Quỹ: Quỹ công ty", "Tình trạng hoàn: Chờ ngân hàng hoàn"),
    "fr": ("Caisse : Caisse entreprise", "Statut du remboursement : À rembourser par la banque"),
    "en": ("Purse: Company purse", "Refund status: Awaiting bank refund"),
}


@pytest.mark.parametrize("locale", ["vi", "fr", "en"])
def test_pdf_list_is_exactly_today_s(locale):
    assert _pdf_pages(locale)[0] == LIST_PAGE_BEFORE[locale]


@pytest.mark.parametrize("locale", ["vi", "fr", "en"])
def test_pdf_page_of_an_expense_without_purse_never_tracked_is_unchanged(locale):
    assert _pdf_pages(locale)[1] == PLAIN_PAGE_BEFORE[locale]


@pytest.mark.parametrize("locale", ["vi", "fr", "en"])
def test_pdf_page_of_a_company_expense_awaiting_the_bank_gets_the_two_lines_once(locale):
    page = _pdf_pages(locale)[3]
    purse_line, refund_line = COMPANY_PAGE_LINES[locale]
    # Today's page, then the two lines under the totals, in this order.
    assert page == f"{COMPANY_PAGE_BEFORE[locale]} {purse_line} {refund_line}"
    assert page.count(purse_line) == 1 and page.count(refund_line) == 1


def test_pdf_both_words_on_one_line_after_the_vat_totals():
    page = _pdf_pages("vi")[2]
    assert page.endswith(
        "Tổng chưa thuế 100,00 € VAT 20,00 € Tổng gồm thuế 120,00 € "
        "Quỹ: Quỹ cá nhân Tình trạng hoàn: Chờ công ty hoàn; Chờ ngân hàng hoàn"
    )


def test_pdf_a_refund_line_without_a_purse_line():
    """Tracked but paid by an unknown method: only "Tình trạng hoàn", no "Quỹ" line alone or empty."""
    inv = _expense("E-009", 5, refundable_status="refund_pending")
    pdf = build_pdf(_ctx("vi"), _make_bundle([inv]))
    page = " ".join((PdfReader(BytesIO(pdf)).pages[1].extract_text() or "").split())
    assert page.endswith("TỔNG 80,00 € Tình trạng hoàn: Chờ ngân hàng hoàn")
    assert "Quỹ" not in page
