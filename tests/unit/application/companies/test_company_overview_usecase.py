"""The company overview use case (S3-BE-11) on a fake reader: rules of po §17.2 and TL review.

Three sites: "A" (budget 1 000), "B" (budget 500), "C" (no budget). The figures are small on
purpose so every expectation can be added by hand.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D
from typing import Optional
from uuid import UUID, uuid4

from app.application.companies.overview import (
    CompanyOverviewReaderPort,
    GetCompanyOverviewUseCase,
    OverviewSite,
    PurseSums,
)
from app.application.projects.ports import ProjectSpent
from app.domain.invoice.refund_channels import RefundLanes

TODAY = date(2026, 12, 8)
A, B, C = uuid4(), uuid4(), uuid4()


@dataclass
class Doc:
    kind: str
    status: str
    payment_due_date: Optional[date]
    total_ttc: D


def _spent(invoiced, personal="0", unpaid_by_month=None) -> ProjectSpent:
    by_month = {m: D(v) for m, v in (unpaid_by_month or {}).items()}
    unpaid = sum(by_month.values(), D("0"))
    return ProjectSpent(
        total=D(invoiced),
        invoiced=D(invoiced),
        by_credits=D("0"),
        personal=D(personal),
        labor_accrued=unpaid,
        labor_paid=D("0"),
        labor_unpaid=unpaid,
        personal_by_type={},
        labor_unpaid_by_month=by_month,
    )


class FakeReader(CompanyOverviewReaderPort):
    def __init__(self, fail_on: Optional[UUID] = None) -> None:
        self.fail_on = fail_on
        self.resets = 0

    def _check(self, ids):
        if self.fail_on in ids:
            raise RuntimeError("cannot read this site")

    def sites(self, company_id):
        return [
            OverviewSite(C, "c site", None),
            OverviewSite(A, "A site", D("1000")),
            OverviewSite(B, "b site", D("500")),
        ]

    def spend(self, ids):
        self._check(ids)
        data = {
            A: _spent("600", "40", {"2026-11": "100", "2026-10": "50"}),
            B: _spent("550", "0", {"2026-11": "25"}),
            C: _spent("200", "10"),
        }
        return {i: data[i] for i in ids}

    def purses(self, ids):
        data = {
            # company = 900 − 600 − 100 = 200 ; personal = 0 − 40 = −40
            A: PurseSums(D("900"), D("0"), D("100"), D("600"), D("40")),
            # company = 100 − 550 − 0 = −450 ; personal = 30 − 0 = 30
            B: PurseSums(D("100"), D("30"), D("0"), D("550"), D("0")),
            # company = 0 ; personal = 0 − 10 = −10
            C: PurseSums(D("0"), D("0"), D("0"), D("0"), D("10")),
        }
        return {i: data[i] for i in ids}

    def refunds(self, ids):
        data = {
            A: RefundLanes(D("40"), 1, D("40"), 1),
            B: RefundLanes(D("0"), 0, D("0"), 0),
            C: RefundLanes(D("10"), 1, D("0"), 0),
        }
        return {i: data[i] for i in ids}

    def documents(self, ids):
        data = {
            A: [
                Doc("devis", "accepted", None, D("1200")),
                Doc("facture", "sent", date(2026, 11, 30), D("300")),  # overdue 8 days
                Doc("facture", "overdue", date(2026, 12, 10), D("70")),  # marked by hand, not yet due
                Doc("facture", "sent", None, D("5")),  # no due date: not due, never overdue
                Doc("facture", "paid", date(2026, 10, 1), D("400")),
            ],
            B: [
                Doc("devis", "sent", None, D("999")),  # not accepted: no step
                Doc("facture", "overdue", date(2026, 12, 1), D("20")),  # overdue 7 days
                Doc("facture", "draft", None, D("15")),
                Doc("facture", "cancelled", None, D("8")),
            ],
            C: [],
        }
        return {i: data[i] for i in ids}

    def reset(self):
        self.resets += 1


def _run(reader=None):
    return GetCompanyOverviewUseCase(reader or FakeReader(), today=lambda: TODAY).execute(uuid4())


def test_sites_sorted_by_name_and_all_ok():
    ov = _run()
    assert [s["name"] for s in ov.sites] == ["A site", "b site", "c site"]
    assert all(s["status"] == "ok" for s in ov.sites) and ov.failed_sites == []
    assert ov.as_of == TODAY


def test_budget_c1_remaining_is_total_minus_spent_on_budgeted():
    budget = _run().totals["budget"]
    assert budget["total"] == D("1500")
    assert budget["spent"] == D("1350")  # every site, the one without a budget included
    assert budget["spent_on_budgeted"] == D("1150")
    assert budget["remaining"] == budget["total"] - budget["spent_on_budgeted"] == D("350")
    assert budget["used_pct"] == D("76.67")  # 1 150 / 1 500, half up
    assert (budget["site_count"], budget["budgeted_site_count"]) == (3, 2)


def test_site_without_budget_has_no_budget_figures():
    c_row = _run().sites[2]
    assert c_row["budget"] == {"total": None, "spent": D("200"), "remaining": None, "used_pct": None}


def test_labor_unpaid_by_month_adds_up_oldest_first():
    ov = _run()
    a_row = ov.sites[0]
    assert [m["month"] for m in a_row["labor_unpaid"]["by_month"]] == ["2026-10", "2026-11"]
    total = ov.totals["labor_unpaid"]
    assert total["by_month"] == [{"month": "2026-10", "amount": D("50")}, {"month": "2026-11", "amount": D("125")}]
    assert total["total"] == D("175") == sum(s["labor_unpaid"]["total"] for s in ov.sites)


def test_client_owed_b12_rule_and_c2_site_all():
    ov = _run()
    a_owed = ov.sites[0]["client_owed"]
    assert a_owed["overdue"] == {"count": 1, "total": D("300"), "max_days": 8}
    assert a_owed["not_due"] == {"count": 2, "total": D("75")}
    assert a_owed["all"] == {"count": 3, "total": D("375")}
    owed = ov.totals["client_owed"]
    assert owed["all"] == {"count": 4, "total": D("395")}
    assert sum(s["client_owed"]["all"]["total"] for s in ov.sites) == owed["all"]["total"]


def test_documents_steps_match_client_owed():
    ov = _run()
    docs, owed = ov.totals["documents"], ov.totals["client_owed"]
    assert docs["accepted_quotes"] == {"count": 1, "total": D("1200")}  # status accepted only
    assert docs["draft"] == {"count": 1, "total": D("15")}
    assert docs["paid"] == {"count": 1, "total": D("400")}
    assert docs["cancelled"] == {"count": 1, "total": D("8")}
    assert docs["sent_not_due"]["count"] + docs["overdue"]["count"] == owed["all"]["count"]
    assert docs["sent_not_due"]["total"] + docs["overdue"]["total"] == owed["all"]["total"]


def test_refund_lanes_never_added():
    refunds = _run().totals["refunds"]
    assert refunds["company_owes"] == {"total": D("50"), "count": 2, "site_count": 2}
    assert refunds["bank_owes"] == {"total": D("40"), "count": 1, "site_count": 1}
    assert set(refunds) == {"company_owes", "bank_owes"}


def test_fund_balances_split_above_and_below_zero_never_net():
    ov = _run()
    assert [s["purses"] for s in ov.sites] == [
        {"company": D("200"), "personal": D("-40")},
        {"company": D("-450"), "personal": D("30")},
        {"company": D("0"), "personal": D("-10")},
    ]
    funds = ov.totals["fund_balances"]
    assert funds["company_purse"] == {
        "above_zero": {"total": D("200"), "site_count": 1},
        "below_zero": {"total": D("-450"), "site_count": 1},  # the zero site is in neither
    }
    assert funds["personal_purse"] == {
        "above_zero": {"total": D("30"), "site_count": 1},
        "below_zero": {"total": D("-50"), "site_count": 2},
    }
    assert set(funds["company_purse"]) == {"above_zero", "below_zero"}


def test_no_not_yet_invoiced_on_the_company_answer():
    assert all("not_yet_invoiced" not in s for s in _run().sites)


def test_personal_spent_counts_sites_with_spend():
    assert _run().totals["personal_spent"] == {"total": D("50"), "site_count": 2}


def test_failed_site_is_named_never_zero_and_totals_withheld():
    reader = FakeReader(fail_on=B)
    ov = _run(reader)
    assert ov.failed_sites == [{"id": str(B), "name": "b site"}]
    b_row = ov.sites[1]
    assert b_row["status"] == "failed" and b_row["budget"] is None and b_row["purses"] is None
    assert [s["status"] for s in ov.sites] == ["ok", "failed", "ok"]
    assert ov.sites[0]["budget"]["spent"] == D("600")  # the others are still computed
    assert ov.totals is None
    assert reader.resets >= 2  # a rollback after the grouped read and after the site's own read


def test_purse_sums_use_the_domain_rule():
    from app.domain.invoice.purses import company_purse_balance, personal_purse_balance

    s = PurseSums(D("10"), D("5"), D("2"), D("3"), D("7"))
    assert s.company_balance == company_purse_balance(D("10"), D("3"), D("2")) == D("5")
    assert s.personal_balance == personal_purse_balance(D("5"), D("7")) == D("-2")
