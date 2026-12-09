"""The company overview use case (S3-BE-11) on a fake reader: rules of po §17.2 and TL review.

Three sites: "A" (budget 1 000), "B" (budget 500), "C" (no budget). The figures are small on
purpose so every expectation can be added by hand.

Wages still owed, per worker row (the reader's (worker, month) shortfalls):

| Row | Site | Person | Name | 2026-10 | 2026-11 |
|---|---|---|---|---|---|
| MA | A | P1 | Minh | 50 | 60 |
| MB | B | P1 | Minh | | 15 |
| LA | A | none | Lan | | 40 |
| LB | B | none | Lan | | 10 |

So by month: A 50 + 100, B 25 (175 in all); by person (PO W7-2): Minh 125 on A and B (one
person), then Lan 50 on A and B (two rows without a person, joined by the name because no
person of the company is called Lan).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D
from typing import Optional
from uuid import UUID, uuid4

import pytest

from app.application.companies.overview import (
    CompanyOverviewReaderPort,
    GetCompanyOverviewUseCase,
    OverviewSite,
    OverviewWorker,
    PurseSums,
    person_key,
)
from app.application.projects.ports import ProjectSpent
from app.domain.invoice.refund_channels import RefundLanes

TODAY = date(2026, 12, 8)
A, B, C = uuid4(), uuid4(), uuid4()
P1 = uuid4()  # one person with a worker row on A and one on B
MA, MB, LA, LB = uuid4(), uuid4(), uuid4(), uuid4()


@dataclass
class Doc:
    kind: str
    status: str
    payment_due_date: Optional[date]
    total_ttc: D


def _spent(invoiced, personal="0", unpaid_by_worker=None) -> ProjectSpent:
    by_worker = {w: {m: D(v) for m, v in months.items()} for w, months in (unpaid_by_worker or {}).items()}
    by_month = {}
    for months in by_worker.values():
        for m, v in months.items():
            by_month[m] = by_month.get(m, D("0")) + v
    by_month = dict(sorted(by_month.items()))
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
        labor_unpaid_by_worker=by_worker,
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
            A: _spent("600", "40", {MA: {"2026-10": "50", "2026-11": "60"}, LA: {"2026-11": "40"}}),
            B: _spent("550", "0", {MB: {"2026-11": "15"}, LB: {"2026-11": "10"}}),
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

    def workers(self, ids):
        data = {
            A: {MA: OverviewWorker(str(MA), str(P1), "Minh"), LA: OverviewWorker(str(LA), None, "Lan")},
            B: {MB: OverviewWorker(str(MB), str(P1), "Minh"), LB: OverviewWorker(str(LB), None, " lan ")},
            C: {},
        }
        return {i: data[i] for i in ids}

    def company_persons(self, company_id):
        return [(str(P1), "Minh")]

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


def test_workers_still_owed_add_up_to_the_total_to_the_cent():
    owed = _run().totals["labor_unpaid"]
    assert owed["total"] == D("175")
    assert sum((w["amount"] for w in owed["workers"]), D("0")) == owed["total"]
    assert owed["worker_count"] == len(owed["workers"]) == 2


def test_one_person_over_two_sites_is_one_row_largest_first():
    workers = _run().totals["labor_unpaid"]["workers"]
    assert workers[0] == {
        "key": str(P1),
        "name": "Minh",
        "site_ids": [str(A), str(B)],  # the order of sites[]
        "months": ["2026-10", "2026-11"],  # oldest first
        "amount": D("125"),  # 50 + 60 on A, 15 on B: site by site, month by month
    }
    assert [w["amount"] for w in workers] == [D("125"), D("50")]


def test_b_rows_without_a_person_are_one_row_by_name():
    """PO W7-2 (b): "Lan" and " lan " have no person and no person of the company is called Lan."""
    lan = _run().totals["labor_unpaid"]["workers"][1]
    assert lan == {
        "key": "name:lan",
        "name": "Lan",  # the first row's name, trimmed (sites in the order of sites[])
        "site_ids": [str(A), str(B)],
        "months": ["2026-11"],
        "amount": D("50"),
    }


def test_c_a_row_without_a_person_joins_the_one_person_of_that_name():
    """PO W7-2 (c): the row " MINH  " on C has no person; Minh is the only person so named."""
    W = uuid4()

    class Reader(FakeReader):
        def spend(self, ids):
            data = super().spend(ids)
            if C in data:
                data[C] = _spent("200", "10", {W: {"2026-12": "7.5"}})
            return data

        def workers(self, ids):
            data = super().workers(ids)
            if C in data:
                data[C] = {W: OverviewWorker(str(W), None, " MINH  ")}
            return data

    owed = _run(Reader()).totals["labor_unpaid"]
    minh = owed["workers"][0]
    assert (minh["key"], minh["name"]) == (str(P1), "Minh")
    assert minh["site_ids"] == [str(A), str(B), str(C)]
    assert minh["months"] == ["2026-10", "2026-11", "2026-12"] and minh["amount"] == D("132.5")
    assert owed["worker_count"] == 2 and sum(w["amount"] for w in owed["workers"]) == owed["total"]


def test_c_two_persons_of_that_name_the_row_stands_alone():
    P2 = uuid4()

    class Reader(FakeReader):
        def company_persons(self, company_id):
            return [(str(P1), "Minh"), (str(P2), "Lan"), (str(uuid4()), "LAN")]

    workers = _run(Reader()).totals["labor_unpaid"]["workers"]
    assert [(w["key"], w["site_ids"], w["amount"]) for w in workers] == [
        (str(P1), [str(A), str(B)], D("125")),
        ("row:" + str(LA), [str(A)], D("40")),
        ("row:" + str(LB), [str(B)], D("10")),
    ]


def test_two_different_persons_are_never_joined_by_name():
    P2 = uuid4()

    class Reader(FakeReader):
        def workers(self, ids):
            data = super().workers(ids)
            if B in data:
                data[B] = {MB: OverviewWorker(str(MB), str(P2), "Minh"), LB: OverviewWorker(str(LB), None, "Lan")}
            return data

    workers = _run(Reader()).totals["labor_unpaid"]["workers"]
    minh = [w for w in workers if w["name"] == "Minh"]
    assert [(w["key"], w["site_ids"], w["amount"]) for w in minh] == [
        (str(P1), [str(A)], D("110")),
        (str(P2), [str(B)], D("15")),
    ]


def test_a_site_paid_in_full_leaves_the_person_row():
    class Reader(FakeReader):
        def spend(self, ids):
            data = super().spend(ids)
            if B in data:  # the reader keeps only the months still owed: B is paid in full
                data[B] = _spent("550", "0")
            return data

    owed = _run(Reader()).totals["labor_unpaid"]
    assert [(w["name"], w["site_ids"], w["amount"]) for w in owed["workers"]] == [
        ("Minh", [str(A)], D("110")),
        ("Lan", [str(A)], D("40")),
    ]
    assert owed["worker_count"] == 2 and owed["total"] == D("150")


def test_equal_amounts_by_name_then_key():
    class Reader(FakeReader):
        def spend(self, ids):
            data = super().spend(ids)
            if A in data:
                data[A] = _spent("600", "40", {MA: {"2026-11": "40"}, LA: {"2026-11": "40"}})
            if B in data:
                data[B] = _spent("550", "0")
            return data

    workers = _run(Reader()).totals["labor_unpaid"]["workers"]
    assert [w["name"] for w in workers] == ["Lan", "Minh"]


def test_a_shortfall_without_its_worker_row_fails_the_site_never_a_nameless_row():
    class Reader(FakeReader):
        def workers(self, ids):
            data = super().workers(ids)
            if B in data:
                data[B] = {}
            return data

    ov = _run(Reader())
    assert ov.failed_sites == [{"id": str(B), "name": "b site"}]
    assert ov.totals is None  # the list goes with the totals


def test_no_wages_owed_no_workers():
    class Reader(FakeReader):
        def spend(self, ids):
            return {i: _spent("1") for i in ids}

    owed = _run(Reader()).totals["labor_unpaid"]
    assert owed == {"total": D("0"), "by_month": [], "worker_count": 0, "workers": []}


@pytest.mark.parametrize(
    "name, key",
    [
        ("  Nguyễn   Văn\tAn ", "nguyễn văn an"),
        ("Nguye\u0302\u0303n", "nguyễn"),  # decomposed letters: NFC first
        ("\ufeffLan\u00a0\u3000Thị\u2028", "lan thị"),  # the web trims U+FEFF, U+00A0, U+3000, U+2028
        ("Lan\x85", "lan\x85"),  # U+0085 is no space to the web (Python's strip() would take it)
        ("Lan\x1fB", "lan\x1fb"),
        ("ĐỨC", "đức"),
    ],
)
def test_person_key_is_the_web_person_key(name, key):
    assert person_key(name) == key
