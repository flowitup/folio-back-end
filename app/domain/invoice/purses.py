"""The two purses of a site, one rule (S3-BE-11, Tech Lead review S2).

Company purse = money released to the company − spent by the company − cash advanced to
people. Personal purse = money released to the personal purse − spent personally. The inputs
are the invoice-list meta fields (``funds_released_company``, ``company_spent_total``,
``cash_advanced``, ``funds_released_personal``, ``personal_spent_total``); the web's
``buildPurseViews`` applies the same two subtractions. A balance is signed: below zero means
the purse paid out more than it received. The two purses are never added together.
"""

from __future__ import annotations

from decimal import Decimal


def company_purse_balance(released_company: Decimal, spent_company: Decimal, cash_advanced: Decimal) -> Decimal:
    return released_company - spent_company - cash_advanced


def personal_purse_balance(released_personal: Decimal, spent_personal: Decimal) -> Decimal:
    return released_personal - spent_personal
