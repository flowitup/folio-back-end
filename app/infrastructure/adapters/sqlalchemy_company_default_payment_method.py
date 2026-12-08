"""The company's default payment method for wages ("Mặc định khi trả lương", S3-BE-2, po.md §2.2).

One nullable column, ``companies.default_payment_method_id``. The rule:

- it must name an ACTIVE method of the SAME company (else the write is refused);
- an inactive or deleted default counts as none (a read never returns it);
- archiving or deleting the default clears it.

Nothing here commits: the caller's transaction does.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.infrastructure.database.models.company import CompanyModel
from app.infrastructure.database.models.payment_method import PaymentMethodModel


class InvalidDefaultPaymentMethodError(ValueError):
    """The method is not an active payment method of this company (400)."""


class SQLAlchemyCompanyDefaultPaymentMethod:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, company_id: UUID) -> Optional[UUID]:
        """The default, or None when unset or when the method is no longer active."""
        row = (
            self._session.query(PaymentMethodModel.id)
            .join(CompanyModel, CompanyModel.default_payment_method_id == PaymentMethodModel.id)
            .filter(CompanyModel.id == company_id, PaymentMethodModel.is_active.is_(True))
            .first()
        )
        return row[0] if row else None

    def set(self, company_id: UUID, method_id: Optional[UUID]) -> None:
        """Set (or clear, with None) the default; refuses a method that is not active here."""
        if method_id is not None:
            ok = (
                self._session.query(PaymentMethodModel.id)
                .filter(
                    PaymentMethodModel.id == method_id,
                    PaymentMethodModel.company_id == company_id,
                    PaymentMethodModel.is_active.is_(True),
                )
                .first()
            )
            if ok is None:
                raise InvalidDefaultPaymentMethodError(
                    "default_payment_method_id must be an active payment method of this company"
                )
        self._session.query(CompanyModel).filter(CompanyModel.id == company_id).update(
            {CompanyModel.default_payment_method_id: method_id}, synchronize_session=False
        )

    def clear_if(self, company_id: UUID, method_id: UUID) -> None:
        """Archiving or deleting the default clears it; any other method leaves it alone."""
        self._session.query(CompanyModel).filter(
            CompanyModel.id == company_id, CompanyModel.default_payment_method_id == method_id
        ).update({CompanyModel.default_payment_method_id: None}, synchronize_session=False)
