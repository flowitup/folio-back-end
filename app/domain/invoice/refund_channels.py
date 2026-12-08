"""The two refund lanes of a tracked expense: "Chờ công ty hoàn" and "Chờ ngân hàng hoàn" (§6).

One rule for the "Hoàn tiền" summary and the company overview (S3-BE-11). An expense is
tracked when its ``refundable_status`` is set (materials and services only).

- The company still owes the payer while the status is ``refundable`` or ``refund_pending``,
  and also when the expense was refunded by the bank alone (``refunded`` with
  ``refunded_by == "bank"``): the bank's refund settles only the bank lane.
- The bank still owes while ``refunded_by`` is neither ``bank`` nor ``both``.

The two lanes overlap on purpose (one expense can wait in both); their amounts are never
added together.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

COMPANY_OWES_STATUSES = frozenset({"refundable", "refund_pending"})


def company_still_owes(refundable_status: Optional[str], refunded_by: Optional[str]) -> bool:
    """True while the company has not refunded the payer of a tracked expense."""
    if refundable_status in COMPANY_OWES_STATUSES:
        return True
    return refundable_status == "refunded" and refunded_by == "bank"


def bank_still_owes(refundable_status: Optional[str], refunded_by: Optional[str]) -> bool:
    """True while the bank has not refunded a tracked expense."""
    return refundable_status is not None and refunded_by not in ("bank", "both")


@dataclass
class RefundLanes:
    """What waits in each lane for a set of tracked expenses: amount and count, kept apart."""

    company_owes: Decimal = Decimal("0")
    company_count: int = 0
    bank_owes: Decimal = Decimal("0")
    bank_count: int = 0

    def add(self, refundable_status: Optional[str], refunded_by: Optional[str], amount: Decimal) -> None:
        """Count one tracked expense in the lane(s) that still owe it."""
        self.add_to_lanes(
            company_still_owes(refundable_status, refunded_by), bank_still_owes(refundable_status, refunded_by), amount
        )

    def add_to_lanes(self, owes_company: bool, owes_bank: bool, amount: Decimal) -> None:
        """Count one tracked expense already classified (by the list filter's SQL clause)."""
        if owes_company:
            self.company_owes += amount
            self.company_count += 1
        if owes_bank:
            self.bank_owes += amount
            self.bank_count += 1
