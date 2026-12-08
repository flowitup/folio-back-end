"""Domain rules behind the company overview (S3-BE-11): purses, refund lanes, B12, question 3."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D
from typing import Optional

import pytest

from app.domain.billing.receivables import document_step, not_yet_invoiced, overdue_days
from app.domain.invoice.purses import company_purse_balance, personal_purse_balance
from app.domain.invoice.refund_channels import RefundLanes, bank_still_owes, company_still_owes

TODAY = date(2026, 12, 8)


def test_purses_pinned_to_the_vitry_invoice_list_meta():
    """``funds_released_company_total`` 93 061,68 − ``company_spent_total`` 87 678,50 −
    ``company_cash_advanced_total`` 900,00; ``funds_released_personal_total`` 1 500,00 −
    ``personal_spent_total`` 5 184,60 (shared seed, 2026-12-08)."""
    assert company_purse_balance(D("93061.68"), D("87678.50"), D("900.00")) == D("4483.18")
    assert personal_purse_balance(D("1500.00"), D("5184.60")) == D("-3684.60")


@pytest.mark.parametrize(
    "status,refunded_by,company,bank",
    [
        ("refundable", None, True, True),
        ("refund_pending", None, True, True),
        ("refund_pending", "bank", True, False),
        ("refunded", "company", False, True),
        ("refunded", "bank", True, False),  # the bank paid the person: the company still owes
        ("refunded", "both", False, False),
        ("refundable", "both", True, False),
    ],
)
def test_refund_lanes_follow_the_list_filter(status, refunded_by, company, bank):
    """Same truth table as ``_refund_channel_clause`` (the ``channel=company|bank`` filter)."""
    assert company_still_owes(status, refunded_by) is company
    assert bank_still_owes(status, refunded_by) is bank
    lanes = RefundLanes()
    lanes.add(status, refunded_by, D("10"))
    assert (lanes.company_count, lanes.bank_count) == (int(company), int(bank))


@dataclass
class Doc:
    kind: str
    status: str
    payment_due_date: Optional[date]
    total_ttc: D


@pytest.mark.parametrize(
    "doc,step",
    [
        (Doc("facture", "sent", date(2026, 12, 7), D("1")), "overdue"),
        (Doc("facture", "sent", date(2026, 12, 8), D("1")), "sent_not_due"),  # due today: not yet
        (Doc("facture", "overdue", date(2026, 12, 20), D("1")), "sent_not_due"),  # stored status not read
        (Doc("facture", "sent", None, D("1")), "sent_not_due"),  # no due date: never overdue
        (Doc("facture", "draft", None, D("1")), "draft"),
        (Doc("facture", "paid", date(2026, 1, 1), D("1")), "paid"),
        (Doc("facture", "cancelled", None, D("1")), "cancelled"),
        (Doc("devis", "accepted", None, D("1")), "accepted_quotes"),
        (Doc("devis", "sent", None, D("1")), None),
    ],
)
def test_document_steps(doc, step):
    assert document_step(doc, TODAY) == step


def test_overdue_days_counts_paris_days():
    assert overdue_days("facture", "sent", date(2026, 11, 14), TODAY) == 24
    assert overdue_days("facture", "paid", date(2026, 11, 14), TODAY) is None


def test_not_yet_invoiced_question_3():
    vitry = [
        Doc("devis", "accepted", None, D("29600.00")),
        Doc("devis", "accepted", None, D("155400.00")),
        Doc("facture", "paid", None, D("93061.68")),
        Doc("facture", "sent", date(2027, 1, 1), D("37069.69")),
        Doc("facture", "draft", None, D("27802.27")),
        Doc("facture", "cancelled", None, D("48000.00")),  # never counted
    ]
    assert not_yet_invoiced(vitry) == D("27066.36")
    assert not_yet_invoiced([Doc("devis", "accepted", None, D("10")), Doc("facture", "paid", None, D("15"))]) == D("0")
    assert not_yet_invoiced([Doc("facture", "paid", None, D("15"))]) is None  # no accepted quote
