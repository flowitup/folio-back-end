"""Golden cases of the money flow (gate C6): block 3 and the money-flow diagram.

Vitry is ``sprint-3/po.md`` §17.4 and §17.6 to the cent: "98 246,28 € vào quỹ + 1 861,20 € chi
không thuộc quỹ nào = 94 724,30 € đã chi + 900,00 € tiền mặt ứng trước + 4 483,18 € còn trong
quỹ công ty". The other cases are the kinds of site ``sprint-4/po.md`` §6 names: a company purse
below zero (Montreuil – Boulangerie: −22 682,68 €, personal −757,60 €) and a personal purse
above zero (Boulogne – Duplex: +2 039,68 €).
"""

from __future__ import annotations

from decimal import Decimal as D

from app.domain.invoice.money_flow import Inflow, money_flow
from app.domain.invoice.purses import company_purse_balance, personal_purse_balance


def _spend(company, personal, unassigned):
    return {"company": D(company), "personal": D(personal), "unassigned": D(unassigned)}


def test_vitry_is_the_approved_identity_line():
    flow = money_flow(
        {("client_payments", "company"): (D("93061.68"), 2), ("releases", "personal"): (D("1500.00"), 1)},
        cash_advanced=D("900.00"),
        spent_company=D("87678.50"),
        spent_personal=D("5184.60"),
        purse_spend=_spend("87678.50", "5184.60", "1861.20"),
    )
    assert flow.inflows == (
        Inflow("client_payments", "company", D("93061.68"), 2),
        Inflow("releases", "personal", D("1500.00"), 1),
        Inflow("personal_added", "personal", D("3684.60"), None),
    )
    assert flow.in_total == D("98246.28")
    assert (flow.unassigned, flow.company_below_zero) == (D("1861.20"), D("0.00"))
    assert (flow.spent, flow.cash_advanced, flow.company_left, flow.personal_left) == (
        D("94724.30"),
        D("900.00"),
        D("4483.18"),
        D("0.00"),
    )
    assert (flow.company_balance, flow.personal_balance) == (D("4483.18"), D("-3684.60"))
    assert flow.balanced is True


def test_the_balances_are_the_overview_purse_rule():
    released = {("client_payments", "company"): (D("93061.68"), 2), ("releases", "personal"): (D("1500.00"), 1)}
    flow = money_flow(released, D("900.00"), D("87678.50"), D("5184.60"), _spend("87678.50", "5184.60", "1861.20"))
    assert flow.company_balance == company_purse_balance(D("93061.68"), D("87678.50"), D("900.00"))
    assert flow.personal_balance == personal_purse_balance(D("1500.00"), D("5184.60"))


def test_a_company_purse_below_zero_goes_on_the_left_and_leaves_nothing_in_it():
    # Montreuil's two balances: company −22 682,68, personal −757,60.
    flow = money_flow(
        {("client_payments", "company"): (D("27600.00"), 1)},
        cash_advanced=D("0"),
        spent_company=D("50282.68"),
        spent_personal=D("757.60"),
        purse_spend=_spend("50282.68", "757.60", "120.00"),
    )
    assert flow.company_balance == D("-22682.68") and flow.personal_balance == D("-757.60")
    assert flow.company_below_zero == D("22682.68") and flow.company_left == D("0.00")
    assert [row.source for row in flow.inflows] == ["client_payments", "personal_added"]
    assert flow.in_total == D("28357.60")
    # 28 357,60 + 120,00 + 22 682,68 = 51 160,28 = 51 160,28 + 0,00 + 0,00 + 0,00
    assert flow.spent == D("51160.28")
    assert flow.balanced is True


def test_a_personal_purse_above_zero_has_no_added_row_and_is_left_on_the_right():
    # Boulogne: personal +2 039,68.
    flow = money_flow(
        {("client_payments", "company"): (D("50000.00"), 2), ("releases", "personal"): (D("3000.00"), 2)},
        cash_advanced=D("500.00"),
        spent_company=D("41000.00"),
        spent_personal=D("960.32"),
        purse_spend=_spend("41000.00", "960.32", "0"),
    )
    assert flow.personal_balance == D("2039.68") and flow.personal_left == D("2039.68")
    assert [row.source for row in flow.inflows] == ["client_payments", "releases"]
    assert flow.in_total == D("53000.00")
    assert flow.company_left == D("8500.00")
    assert flow.balanced is True


def test_bank_refund_releases_are_their_own_row_and_count():
    flow = money_flow(
        {
            ("releases", "company"): (D("5000.00"), 1),
            ("bank_refunds", "personal"): (D("40.00"), 1),
        },
        cash_advanced=D("300.00"),
        spent_company=D("1315.00"),
        spent_personal=D("240.00"),
        purse_spend=_spend("1315.00", "240.00", "50.00"),
    )
    assert flow.inflows == (
        Inflow("releases", "company", D("5000.00"), 1),
        Inflow("bank_refunds", "personal", D("40.00"), 1),
        Inflow("personal_added", "personal", D("200.00"), None),
    )
    assert flow.in_total == D("5240.00") and flow.company_left == D("3385.00")
    assert flow.balanced is True


def test_spend_read_two_ways_that_disagree_is_not_balanced():
    # The balances' spend (sum_spent_split) and the printed purse totals differ by a cent.
    flow = money_flow(
        {("client_payments", "company"): (D("93061.68"), 2), ("releases", "personal"): (D("1500.00"), 1)},
        cash_advanced=D("900.00"),
        spent_company=D("87678.50"),
        spent_personal=D("5184.60"),
        purse_spend=_spend("87678.51", "5184.60", "1861.20"),
    )
    assert flow.balanced is False


def test_terms_that_round_apart_are_not_balanced():
    # 10,005 in → 10,01 printed; spent 5,004 → 5,00 printed; left in the purse 5,001 → 5,00.
    flow = money_flow(
        {("client_payments", "company"): (D("10.005"), 1)},
        cash_advanced=D("0"),
        spent_company=D("5.004"),
        spent_personal=D("0"),
        purse_spend=_spend("5.004", "0", "0"),
    )
    assert (flow.in_total, flow.spent, flow.company_left) == (D("10.01"), D("5.00"), D("5.00"))
    assert flow.balanced is False


def test_an_empty_site_balances_on_zeros_and_never_prints_minus_zero():
    flow = money_flow({}, D("0"), D("0"), D("0"), _spend("0", "0", "0"))
    assert flow.inflows == ()
    assert str(flow.in_total) == "0.00" and str(flow.company_balance) == "0.00"
    assert str(flow.personal_balance) == "0.00" and str(flow.company_below_zero) == "0.00"
    assert flow.balanced is True


def test_g11_a_flagged_release_is_its_own_row_in_the_same_purse_and_the_line_holds():
    """W3-6 on G11 (Vitry with its 1 500,00 € "Giải ngân" flagged "Không phải tiền NH"): the
    money reached the personal purse, so it stays in "Tiền vào quỹ" and in in_total, under its
    own source and never under "Giải ngân"; balances, in_total and the identity are Vitry's."""
    vitry = {("client_payments", "company"): (D("93061.68"), 2), ("releases", "personal"): (D("1500.00"), 1)}
    g11 = {
        ("client_payments", "company"): (D("93061.68"), 2),
        ("releases_not_bank_money", "personal"): (D("1500.00"), 1),
    }
    common = dict(
        cash_advanced=D("900.00"),
        spent_company=D("87678.50"),
        spent_personal=D("5184.60"),
        purse_spend=_spend("87678.50", "5184.60", "1861.20"),
    )
    plain, flagged = money_flow(vitry, **common), money_flow(g11, **common)
    assert flagged.inflows == (
        Inflow("client_payments", "company", D("93061.68"), 2),
        Inflow("releases_not_bank_money", "personal", D("1500.00"), 1),
        Inflow("personal_added", "personal", D("3684.60"), None),
    )
    assert all(row.source != "releases" for row in flagged.inflows)
    assert flagged.in_total == sum((row.total for row in flagged.inflows), D("0"))
    assert (flagged.in_total, flagged.personal_balance, flagged.company_balance) == (
        D("98246.28"),
        D("-3684.60"),
        D("4483.18"),
    )
    assert {k: v for k, v in vars(flagged).items() if k != "inflows"} == {
        k: v for k, v in vars(plain).items() if k != "inflows"
    }
    assert flagged.balanced is True


def test_a_flagged_and_a_plain_release_in_one_purse_are_two_rows():
    flow = money_flow(
        {
            ("releases", "company"): (D("4000.00"), 2),
            ("releases_not_bank_money", "company"): (D("1000.00"), 1),
        },
        cash_advanced=D("0"),
        spent_company=D("4500.00"),
        spent_personal=D("0"),
        purse_spend=_spend("4500.00", "0", "0"),
    )
    assert flow.inflows == (
        Inflow("releases", "company", D("4000.00"), 2),
        Inflow("releases_not_bank_money", "company", D("1000.00"), 1),
    )
    assert (flow.in_total, flow.company_left, flow.balanced) == (D("5000.00"), D("500.00"), True)


def test_vitry_purse_in_and_cash_advances_are_served_node_labels():
    """TL ruling of 00:02Z (wave 4): "vào" of each purse is its inflow rows added, so the
    personal purse reads 5 184,60 € (1 500,00 Giải ngân + 3 684,60 bỏ thêm) with no client sum;
    Vitry's 900,00 € of cash advances are 2 rows ("2 lần")."""
    flow = money_flow(
        {("client_payments", "company"): (D("93061.68"), 2), ("releases", "personal"): (D("1500.00"), 1)},
        cash_advanced=D("900.00"),
        spent_company=D("87678.50"),
        spent_personal=D("5184.60"),
        purse_spend=_spend("87678.50", "5184.60", "1861.20"),
        cash_advanced_count=2,
    )
    assert (flow.company_in, flow.personal_in) == (D("93061.68"), D("5184.60"))
    assert flow.company_in + flow.personal_in == flow.in_total == D("98246.28")
    assert (flow.cash_advanced, flow.cash_advanced_count) == (D("900.00"), 2)


def test_golden_ivry_company_below_zero_and_a_bank_refund():
    """Ivry (27 rue Marat), live on :5100 on 2026-12-09: 33 600,00 € Giải ngân into the company
    purse, 273,00 € Ngân hàng hoàn chi phí and 5 972,13 € bỏ thêm into the personal purse;
    39 845,13 + 1 817,52 + 53 878,77 = 95 541,42 đã chi; no cash advance."""
    flow = money_flow(
        {("releases", "company"): (D("33600.00"), 1), ("bank_refunds", "personal"): (D("273.00"), 1)},
        cash_advanced=D("0"),
        spent_company=D("87478.77"),
        spent_personal=D("6245.13"),
        purse_spend=_spend("87478.77", "6245.13", "1817.52"),
    )
    assert flow.inflows == (
        Inflow("releases", "company", D("33600.00"), 1),
        Inflow("bank_refunds", "personal", D("273.00"), 1),
        Inflow("personal_added", "personal", D("5972.13"), None),
    )
    assert (flow.in_total, flow.company_below_zero, flow.spent) == (D("39845.13"), D("53878.77"), D("95541.42"))
    assert (flow.company_in, flow.personal_in) == (D("33600.00"), D("6245.13"))
    assert flow.company_in + flow.personal_in == flow.in_total
    assert (flow.cash_advanced, flow.cash_advanced_count) == (D("0.00"), 0)
    assert flow.balanced is True


def test_an_empty_site_has_zero_node_labels():
    flow = money_flow({}, D("0"), D("0"), D("0"), _spend("0", "0", "0"))
    assert (str(flow.company_in), str(flow.personal_in), flow.cash_advanced_count) == ("0.00", "0.00", 0)


def test_company_spent_with_cash_is_its_two_parts_golden_vitry_and_montreuil():
    """Block 3's "Quỹ công ty 88 578,50 € (gồm 900,00 € tiền mặt ứng trước)": the company purse's
    spending plus the cash advanced, each to the cent. Montreuil has no cash advance: 50 282,68."""
    vitry = money_flow(
        {("client_payments", "company"): (D("93061.68"), 2), ("releases", "personal"): (D("1500.00"), 1)},
        cash_advanced=D("900.00"),
        spent_company=D("87678.50"),
        spent_personal=D("5184.60"),
        purse_spend=_spend("87678.50", "5184.60", "1861.20"),
        cash_advanced_count=2,
    )
    assert vitry.company_spent_with_cash == D("87678.50") + vitry.cash_advanced == D("88578.50")
    montreuil = money_flow(
        {("client_payments", "company"): (D("27600.00"), 1)},
        cash_advanced=D("0"),
        spent_company=D("50282.68"),
        spent_personal=D("757.60"),
        purse_spend=_spend("50282.68", "757.60", "120.00"),
    )
    assert montreuil.company_spent_with_cash == D("50282.68")
    assert str(money_flow({}, D("0"), D("0"), D("0"), _spend("0", "0", "0")).company_spent_with_cash) == "0.00"


def test_as_of_is_the_day_handed_in_the_paris_day_at_23_30_utc():
    from datetime import date, datetime, timezone

    from app.domain.time import business_today

    day = business_today(datetime(2026, 12, 8, 23, 30, tzinfo=timezone.utc))
    flow = money_flow({}, D("0"), D("0"), D("0"), _spend("0", "0", "0"), as_of=day)
    assert flow.as_of == date(2026, 12, 9)
    assert money_flow({}, D("0"), D("0"), D("0"), _spend("0", "0", "0")).as_of is None
