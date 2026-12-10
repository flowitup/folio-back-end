"""ListProjectBillingDocumentsUseCase.execute_list: the facture due date on each item, and Q3
("Chưa lập hóa đơn" with its two parts) for an administrator of the site's company only
(S3-BE-11 wave 2, tl-review-wave1 choice 4, design gate C4)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.application.billing.list_project_billing_documents_usecase import ListProjectBillingDocumentsUseCase
from app.domain.billing.enums import BillingDocumentKind, BillingDocumentStatus
from tests.unit.application.billing.conftest import make_access, make_doc, make_item

DEVIS, FACTURE = BillingDocumentKind.DEVIS, BillingDocumentKind.FACTURE
S = BillingDocumentStatus


class _Docs:
    def __init__(self, docs):
        self._docs = docs

    def list_by_project(self, project_id):
        return list(self._docs)


class _Projects:
    def __init__(self, project):
        self._project = project

    def find_by_id(self, project_id):
        return self._project if project_id == self._project.id else None


class _Access:
    def __init__(self, rows):
        self._rows = {(r.user_id, r.company_id): r for r in rows}

    def find(self, user_id, company_id):
        return self._rows.get((user_id, company_id))


def _ttc(amount: str):
    """One line without VAT, so the TTC is the amount itself."""
    return (make_item(price=amount, vat="0"),)


@pytest.fixture
def site():
    company_id = uuid4()
    admin, manager, member = uuid4(), uuid4(), uuid4()
    project = SimpleNamespace(id=uuid4(), owner_id=admin, user_ids=[manager, member], company_id=company_id)
    docs = [
        make_doc(admin, DEVIS, S.ACCEPTED, "DEV-1", items=_ttc("120000.00"), company_id=company_id),
        make_doc(admin, DEVIS, S.ACCEPTED, "DEV-2", items=_ttc("65000.00"), company_id=company_id),
        make_doc(admin, DEVIS, S.SENT, "DEV-3", items=_ttc("9999.99"), company_id=company_id),
        make_doc(
            admin,
            FACTURE,
            S.PAID,
            "FAC-1",
            items=_ttc("100000.00"),
            company_id=company_id,
            payment_due_date=date(2026, 11, 30),
        ),
        make_doc(
            manager,
            FACTURE,
            S.SENT,
            "FAC-2",
            items=_ttc("57933.64"),
            company_id=company_id,
            payment_due_date=date(2027, 1, 1),
        ),
        make_doc(admin, FACTURE, S.CANCELLED, "FAC-3", items=_ttc("5000.00"), company_id=company_id),
    ]
    access = _Access(
        [
            make_access(admin, company_id, role="admin"),
            make_access(manager, company_id, role="manager"),
            make_access(member, company_id, role="member"),
        ]
    )
    return SimpleNamespace(project=project, docs=docs, access=access, admin=admin, manager=manager, member=member)


def _usecase(site, docs=None, today=date(2026, 12, 8)):
    return ListProjectBillingDocumentsUseCase(
        _Docs(site.docs if docs is None else docs), _Projects(site.project), site.access, today=lambda: today
    )


def test_admin_gets_q3_with_its_two_parts(site):
    result = _usecase(site).execute_list(site.project.id, site.admin)
    assert result.shows_receivables is True
    assert len(result.documents) == 6
    parts = result.not_yet_invoiced
    # Vitry's rule line: 185 000,00 € − 157 933,64 € = 27 066,36 €; a sent devis and a
    # cancelled facture count for nothing.
    assert parts.accepted_quotes == Decimal("185000.00")
    assert parts.invoiced == Decimal("157933.64")
    assert parts.amount == Decimal("27066.36")


def test_manager_lists_his_own_documents_and_gets_no_receivable_figure(site):
    result = _usecase(site).execute_list(site.project.id, site.manager)
    assert [d.document_number for d in result.documents] == ["FAC-2"]
    assert result.shows_receivables is False
    assert result.not_yet_invoiced is None


def test_member_gets_no_receivable_figure(site):
    result = _usecase(site).execute_list(site.project.id, site.member)
    assert result.documents == []
    assert result.shows_receivables is False
    assert result.not_yet_invoiced is None


def test_platform_ops_gets_every_document_and_q3(site):
    """Ops still need read access to the site (here: assigned as a member)."""
    result = _usecase(site).execute_list(site.project.id, site.member, is_platform_ops=True)
    assert len(result.documents) == 6
    assert result.shows_receivables is True
    assert result.not_yet_invoiced.amount == Decimal("27066.36")


def test_without_an_accepted_devis_q3_is_none_for_the_admin(site):
    docs = [d for d in site.docs if not (d.kind == DEVIS and d.status == S.ACCEPTED)]
    result = _usecase(site, docs).execute_list(site.project.id, site.admin)
    assert result.shows_receivables is True
    assert result.not_yet_invoiced is None


def test_invoiced_above_the_accepted_quotes_is_floored_at_zero(site):
    docs = site.docs + [
        make_doc(
            site.admin,
            FACTURE,
            S.DRAFT,
            "FAC-4",
            items=_ttc("30000.00"),
            company_id=site.project.company_id,
        )
    ]
    parts = _usecase(site, docs).execute_list(site.project.id, site.admin).not_yet_invoiced
    assert parts.invoiced == Decimal("187933.64")
    assert parts.amount == Decimal("0")


def test_each_item_carries_the_facture_due_date(site):
    documents = {d.document_number: d for d in _usecase(site).execute_list(site.project.id, site.admin).documents}
    assert documents["FAC-2"].payment_due_date == date(2027, 1, 1)
    assert documents["DEV-1"].payment_due_date is None
    assert documents["FAC-3"].payment_due_date is None


def test_execute_still_returns_the_plain_list(site):
    assert [d.document_number for d in _usecase(site).execute(site.project.id, site.manager)] == ["FAC-2"]


def test_each_item_carries_the_server_overdue_days(site):
    """Rule B12 on the business day: FAC-2 (sent, due 01/01/2027) is 9 days late on 10/01/2027;
    paid, cancelled factures and devis are never overdue."""
    late = {
        d.document_number: d.overdue_days
        for d in _usecase(site, today=date(2027, 1, 10)).execute_list(site.project.id, site.admin).documents
    }
    assert late == {"DEV-1": None, "DEV-2": None, "DEV-3": None, "FAC-1": None, "FAC-2": 9, "FAC-3": None}


def test_not_overdue_on_or_before_the_due_date(site):
    for day in (date(2026, 12, 8), date(2027, 1, 1)):
        docs = {
            d.document_number: d for d in _usecase(site, today=day).execute_list(site.project.id, site.admin).documents
        }
        assert docs["FAC-2"].overdue_days is None


def _steps(summary):
    return {name: (str(total), count) for name, (total, count) in summary.items()}


def test_admin_gets_the_documents_by_step_on_the_business_day(site):
    """Design gate C5, the overview's ``totals.documents`` for one site: a sent devis is no step."""
    before = _usecase(site).execute_list(site.project.id, site.admin).summary
    assert _steps(before) == {
        "accepted_quotes": ("185000.00", 2),
        "draft": ("0", 0),
        "sent_not_due": ("57933.64", 1),
        "overdue": ("0", 0),
        "paid": ("100000.00", 1),
        "cancelled": ("5000.00", 1),
    }
    late = _usecase(site, today=date(2027, 1, 10)).execute_list(site.project.id, site.admin).summary
    assert _steps(late)["overdue"] == ("57933.64", 1) and _steps(late)["sent_not_due"] == ("0", 0)


def test_no_summary_for_a_manager_or_member(site):
    assert _usecase(site).execute_list(site.project.id, site.manager).summary is None
    assert _usecase(site).execute_list(site.project.id, site.member).summary is None


def test_as_of_is_the_business_day_the_steps_and_overdue_days_are_read_on(site):
    """TL 23:39Z: the day "overdue" is read on comes with the summary, so block 2 prints the
    server's day ("đến {ngày}") and never the reader's clock; one ``today`` for both."""
    late = _usecase(site, today=date(2027, 1, 10)).execute_list(site.project.id, site.admin)
    assert late.as_of == date(2027, 1, 10)
    assert _steps(late.summary)["overdue"] == ("57933.64", 1)
    assert [d.overdue_days for d in late.documents if d.overdue_days is not None] == [9]
    ops = _usecase(site).execute_list(site.project.id, site.admin, is_platform_ops=True)
    assert ops.as_of == date(2026, 12, 8)


def test_no_as_of_for_a_manager_or_member(site):
    assert _usecase(site).execute_list(site.project.id, site.manager).as_of is None
    assert _usecase(site).execute_list(site.project.id, site.member).as_of is None


def test_one_day_per_request_at_23_30_utc_is_the_paris_day(site):
    """PO W3-9 (4), TL 23:49Z: at 23:30Z on 08/12/2026 it is already 09/12/2026 in Paris. The
    one business day read for the request gives as_of, each item's overdue_days and the step."""
    from datetime import datetime, timezone

    from app.domain.time import business_today

    late_evening = datetime(2026, 12, 8, 23, 30, tzinfo=timezone.utc)
    due_on_the_8th = [d for d in site.docs if d.document_number != "FAC-2"] + [
        make_doc(
            site.manager,
            FACTURE,
            S.SENT,
            "FAC-2",
            items=_ttc("57933.64"),
            company_id=site.project.company_id,
            payment_due_date=date(2026, 12, 8),
        )
    ]
    uc = ListProjectBillingDocumentsUseCase(
        _Docs(due_on_the_8th), _Projects(site.project), site.access, today=lambda: business_today(late_evening)
    )
    result = uc.execute_list(site.project.id, site.admin)
    assert result.as_of == date(2026, 12, 9)
    assert {d.document_number: d.overdue_days for d in result.documents}["FAC-2"] == 1
    assert _steps(result.summary)["overdue"] == ("57933.64", 1)
