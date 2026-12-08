"""S3-BE-2 (C2, "Trả cả tháng"): the preview check, with the owner's untick (po.md §2.1)."""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.labor.month_payment import (
    DuplicateWorkerInPreviewError,
    ExpectedPayment,
    MonthPreviewVerdict,
    check_month_preview,
    owed_this_month,
)

SON, BINH, CUONG = uuid4(), uuid4(), uuid4()
BALANCES = {SON: Decimal("1200.00"), BINH: Decimal("500.00"), CUONG: Decimal("0.00")}


def lines(*pairs):
    return [ExpectedPayment(worker_id=w, amount=Decimal(a)) for w, a in pairs]


def test_every_owed_worker_kept_pays():
    assert check_month_preview(lines((SON, "1200.00"), (BINH, "500.00")), BALANCES) == MonthPreviewVerdict.PAY


def test_an_unticked_worker_is_not_compared_and_stays_owed():
    # Bình was unticked; his balance changed meanwhile: that does not matter.
    fresh = {**BALANCES, BINH: Decimal("250.00")}
    assert check_month_preview(lines((SON, "1200.00")), fresh) == MonthPreviewVerdict.PAY


@pytest.mark.parametrize("balance", [Decimal("0.00"), Decimal("-40.00"), None])
def test_a_kept_worker_no_longer_owed_is_stale(balance):
    fresh = {SON: Decimal("1200.00")}
    if balance is not None:
        fresh[BINH] = balance
    assert check_month_preview(lines((SON, "1200.00"), (BINH, "500.00")), fresh) == MonthPreviewVerdict.STALE_PREVIEW


def test_a_kept_amount_one_cent_off_is_stale():
    fresh = {**BALANCES, SON: Decimal("1199.99")}
    assert check_month_preview(lines((SON, "1200.00")), fresh) == MonthPreviewVerdict.STALE_PREVIEW


def test_an_empty_list_while_someone_is_owed_is_stale():
    assert check_month_preview([], BALANCES) == MonthPreviewVerdict.STALE_PREVIEW


@pytest.mark.parametrize("expected", [[], lines((SON, "1200.00"))])
def test_nobody_owed_is_nothing_to_pay(expected):
    settled = {SON: Decimal("0.00"), BINH: Decimal("-10.00")}
    assert check_month_preview(expected, settled) == MonthPreviewVerdict.NOTHING_TO_PAY
    assert check_month_preview(expected, {}) == MonthPreviewVerdict.NOTHING_TO_PAY


def test_a_worker_listed_twice_is_a_bad_request():
    with pytest.raises(DuplicateWorkerInPreviewError):
        check_month_preview(lines((SON, "1200.00"), (SON, "1200.00")), BALANCES)
    with pytest.raises(DuplicateWorkerInPreviewError):
        check_month_preview(lines((SON, "1.00"), (SON, "1.00")), {})


def test_amounts_compare_on_the_cent_and_are_never_rounded_to_match():
    assert check_month_preview(lines((SON, "1200")), BALANCES) == MonthPreviewVerdict.PAY
    assert check_month_preview(lines((SON, "1200.004")), BALANCES) == MonthPreviewVerdict.STALE_PREVIEW


def test_owed_this_month_keeps_positive_balances_on_the_cent():
    raw = {SON: Decimal("1199.995"), BINH: Decimal("0.004"), CUONG: Decimal(-3)}
    assert owed_this_month(raw) == {SON: Decimal("1200.00")}
    assert check_month_preview(lines((SON, "1200.00")), raw) == MonthPreviewVerdict.PAY
