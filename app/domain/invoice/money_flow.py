"""Money in and out of a site's two purses: block 3 and the money-flow diagram (gate C6).

``sprint-3/po.md`` §17.6 and §17.7, ``sprint-4/po.md`` §6 (question 5b). The identity line:

    {in_total} vào quỹ + {unassigned} chi không thuộc quỹ nào [+ {company_below_zero} quỹ công
    ty đang âm] = {spent} đã chi + {cash_advanced} tiền mặt ứng trước [+ {company_left} còn
    trong quỹ công ty] [+ {personal_left} còn trong quỹ cá nhân]

- "Tiền vào quỹ": the releases that reached each purse, one row per source and purse (client
  payments, "Giải ngân" releases typed by a user, the same flagged "Không phải tiền NH", bank-
  refund releases; the source is the row's bank-credit kind and flag), then "Tiền cá nhân bỏ
  thêm": the part of the personal purse below zero, a plain amount, absent when that purse is at
  or above zero. ``in_total`` is their sum. A flagged "Giải ngân" reached its purse, so it stays
  in "Tiền vào quỹ" and in ``in_total``, but never under "Giải ngân", whose count is the bank
  card's releases (``sprint-4/po.md`` §11.5 W3-6): it is the split of one row, so the balances,
  ``in_total`` and the identity do not change.
- The two balances are the company overview's: ``company_purse_balance`` and
  ``personal_purse_balance`` on the same inputs (released per purse, the purse spend of the
  invoice-list meta, cash advanced), so ``purses`` here equals ``sites[].purses`` there.
- ``spent`` ("đã chi") is the three purse totals of ``spent_by_purse_and_type`` (the column
  "Chi qua quỹ nào"), read apart from the spend the balances use.
- ``balanced``: both sides equal to the cent with every term rounded half up to the cent first,
  as printed. Clients print the line only when it is true; otherwise the block shows its error
  state. No term is ever made on screen.
- The diagram's node labels are served too (TL ruling of 00:02Z, wave 4), so no client adds
  terms: ``company_in`` / ``personal_in`` ("vào" of each purse) are the inflow rows of that
  purse added (``personal_added`` included), and add up to ``in_total``; ``cash_advanced_count``
  is the number of cash advances behind ``cash_advanced`` (every row counted, as the inflow
  counts); ``company_spent_with_cash`` is the company purse's spending plus ``cash_advanced``
  ("Quỹ công ty 88 578,50 € (gồm 900,00 € tiền mặt ứng trước)", block 3), each part to the
  cent first, so it equals the two parts as served; ``as_of`` is the business day the
  request read, once (the billing documents' ``as_of``, one server day on the three blocks).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Mapping, Optional, Tuple

from app.domain.invoice.purses import company_purse_balance, personal_purse_balance

ZERO = Decimal("0")
CENT = Decimal("0.01")

# Sources of the releases, in the order of the column "Tiền vào quỹ".
CLIENT_PAYMENTS = "client_payments"
RELEASES = "releases"
# A "Giải ngân" typed by a user and flagged "Không phải tiền NH" (W3-6): money in the purse,
# not a release of the bank.
RELEASES_NOT_BANK_MONEY = "releases_not_bank_money"
BANK_REFUNDS = "bank_refunds"
RELEASE_SOURCES = (CLIENT_PAYMENTS, RELEASES, RELEASES_NOT_BANK_MONEY, BANK_REFUNDS)
# "Tiền cá nhân bỏ thêm": not a release, the part of the personal purse below zero.
PERSONAL_ADDED = "personal_added"
COMPANY = "company"
PERSONAL = "personal"
PURSES = (COMPANY, PERSONAL)


def cents(value: Decimal) -> Decimal:
    """Round half up to the cent, as every money string of the API (never "-0.00")."""
    out = value.quantize(CENT, rounding=ROUND_HALF_UP)
    return out if out != ZERO else ZERO.quantize(CENT)


def _above_zero(value: Decimal) -> Decimal:
    return value if value > ZERO else ZERO


@dataclass(frozen=True)
class Inflow:
    """One row of "Tiền vào quỹ": a source into a purse. ``count`` is None for personal_added."""

    source: str
    purse: str
    total: Decimal
    count: Optional[int]


@dataclass(frozen=True)
class MoneyFlow:
    """Every term of the identity line, rounded to the cent, and whether the two sides agree."""

    inflows: Tuple[Inflow, ...]
    in_total: Decimal
    unassigned: Decimal
    company_below_zero: Decimal
    spent: Decimal
    cash_advanced: Decimal
    company_left: Decimal
    personal_left: Decimal
    company_balance: Decimal
    personal_balance: Decimal
    balanced: bool
    company_in: Decimal = ZERO
    personal_in: Decimal = ZERO
    cash_advanced_count: int = 0
    company_spent_with_cash: Decimal = ZERO
    as_of: Optional[date] = None


def money_flow(
    released: Mapping[Tuple[str, str], Tuple[Decimal, int]],
    cash_advanced: Decimal,
    spent_company: Decimal,
    spent_personal: Decimal,
    purse_spend: Mapping[str, Decimal],
    cash_advanced_count: int = 0,
    as_of: Optional[date] = None,
) -> MoneyFlow:
    """Build the money flow of one site.

    ``released``: ``(source, purse) -> (total, count)`` of the release rows (cash advances
    excluded). ``cash_advanced``: the cash-advance rows. ``spent_company`` / ``spent_personal``:
    the purse spend of the balances (``company_spent_total`` / ``personal_spent_total``).
    ``purse_spend``: ``company`` / ``personal`` / ``unassigned`` totals of
    ``spent_by_purse_and_type`` ("đã chi" by purse, floored at 0 as served).
    ``cash_advanced_count``: the cash-advance rows behind ``cash_advanced``. ``as_of``: the
    business day the caller read once for the whole answer (``app.domain.time.business_today``).
    """
    released_company = sum((released.get((source, COMPANY), (ZERO, 0))[0] for source in RELEASE_SOURCES), ZERO)
    released_personal = sum((released.get((source, PERSONAL), (ZERO, 0))[0] for source in RELEASE_SOURCES), ZERO)
    company_balance = company_purse_balance(released_company, spent_company, cash_advanced)
    personal_balance = personal_purse_balance(released_personal, spent_personal)

    rows = []
    for source in RELEASE_SOURCES:
        for purse in PURSES:
            total, count = released.get((source, purse), (ZERO, 0))
            if count:
                rows.append(Inflow(source, purse, cents(total), count))
    personal_added = cents(_above_zero(-personal_balance))
    if personal_added > ZERO:
        rows.append(Inflow(PERSONAL_ADDED, PERSONAL, personal_added, None))

    in_total = cents(sum((row.total for row in rows), ZERO))
    unassigned = cents(purse_spend.get("unassigned", ZERO))
    spent = cents(sum((cents(purse_spend.get(p, ZERO)) for p in ("company", "personal", "unassigned")), ZERO))
    cash = cents(cash_advanced)
    company_left = cents(_above_zero(company_balance))
    company_below_zero = cents(_above_zero(-company_balance))
    personal_left = cents(_above_zero(personal_balance))
    left = in_total + unassigned + company_below_zero
    right = spent + cash + company_left + personal_left
    return MoneyFlow(
        inflows=tuple(rows),
        in_total=in_total,
        unassigned=unassigned,
        company_below_zero=company_below_zero,
        spent=spent,
        cash_advanced=cash,
        company_left=company_left,
        personal_left=personal_left,
        company_balance=cents(company_balance),
        personal_balance=cents(personal_balance),
        balanced=left == right,
        company_in=cents(sum((row.total for row in rows if row.purse == COMPANY), ZERO)),
        personal_in=cents(sum((row.total for row in rows if row.purse == PERSONAL), ZERO)),
        cash_advanced_count=cash_advanced_count,
        company_spent_with_cash=cents(cents(spent_company) + cash),
        as_of=as_of,
    )
