"""Spend breakdown tests: which spend is credit-funded vs out-of-pocket personal.

``SqlAlchemyProjectSpentReader`` reports ``total`` and ``by_credits`` per project. The
credit share must follow exactly the same rule as the Expense page's "spent by company"
KPI — both go through ``is_company_paid`` — so the projects card and the Expense page can
never disagree. Personal spend is whatever is left over, so labor never lands in credits.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.infrastructure.database.models.company import CompanyModel
from app.infrastructure.database.models.invoice import InvoiceModel
from app.infrastructure.database.models.labor_entry import LaborEntryModel
from app.infrastructure.database.models.payment_method import PaymentMethodModel
from app.infrastructure.database.models.project import ProjectModel
from app.infrastructure.database.models.worker import WorkerModel
from app.infrastructure.database.models.worker_rate_change import WorkerRateChangeModel


def _reader(session):
    from app.infrastructure.database.repositories.sqlalchemy_project_spent_reader import (
        SqlAlchemyProjectSpentReader,
    )

    return SqlAlchemyProjectSpentReader(session)


@pytest.fixture
def credit_project(invitation_app):
    """Project owned by a company with one company-payment method and one regular method."""
    from app import db

    with invitation_app.app_context():
        owner_id = UUID(invitation_app._test_admin_user_id)
        now = datetime.now(timezone.utc)

        company = CompanyModel(
            id=uuid4(),
            legal_name="Credit Split SARL",
            address="1 rue du Credit",
            created_by=owner_id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(company)
        db.session.flush()

        company_pm = PaymentMethodModel(
            id=uuid4(),
            company_id=company.id,
            label="Credit Split SARL",
            is_builtin=True,
            is_active=True,
            is_company_payment=True,
            created_by=owner_id,
            created_at=now,
            updated_at=now,
        )
        regular_pm = PaymentMethodModel(
            id=uuid4(),
            company_id=company.id,
            label="Cash",
            is_builtin=True,
            is_active=True,
            is_company_payment=False,
            is_personal_payment=True,
            created_by=owner_id,
            created_at=now,
            updated_at=now,
        )
        # A method in no purse (neither flag): its spend is "unassigned", never personal.
        unflagged_pm = PaymentMethodModel(
            id=uuid4(),
            company_id=company.id,
            label="Virement",
            is_builtin=False,
            is_active=True,
            is_company_payment=False,
            is_personal_payment=False,
            created_by=owner_id,
            created_at=now,
            updated_at=now,
        )
        db.session.add_all([company_pm, regular_pm, unflagged_pm])
        db.session.flush()

        project = ProjectModel(name="Credit Split Project", owner_id=owner_id, company_id=company.id)
        db.session.add(project)
        db.session.commit()

        yield {
            "project_id": project.id,
            "company_id": company.id,
            "company_pm_id": company_pm.id,
            "regular_pm_id": regular_pm.id,
            "unflagged_pm_id": unflagged_pm.id,
            "owner_id": owner_id,
        }

        db.session.execute(
            __import__("sqlalchemy").text("DELETE FROM invoices WHERE project_id = :id"),
            {"id": str(project.id)},
        )
        db.session.execute(
            __import__("sqlalchemy").text("DELETE FROM projects WHERE id = :id"),
            {"id": str(project.id)},
        )
        db.session.commit()


def _add_invoice(session, project_id, *, number, amount, **kwargs):
    """Add a one-line invoice worth `amount` HT (no VAT unless caller overrides items)."""
    invoice = InvoiceModel(
        id=uuid4(),
        project_id=project_id,
        invoice_number=number,
        type=kwargs.pop("type", "materials_services"),
        issue_date=kwargs.pop("issue_date", date(2025, 5, 1)),
        recipient_name="Supplier",
        items=kwargs.pop("items", [{"quantity": "1", "unit_price": str(amount)}]),
        **kwargs,
    )
    session.add(invoice)
    session.commit()
    return invoice


def test_company_method_counts_as_credit(invitation_app, credit_project):
    """An invoice paid with a company-flagged method is credit-funded."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_invoice(db.session, pid, number="CS-001", amount=300, payment_method_id=credit_project["company_pm_id"])

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.total == pytest.approx(Decimal("300"))
        assert result.by_credits == pytest.approx(Decimal("300"))


def test_regular_method_is_personal(invitation_app, credit_project):
    """An invoice paid with a non-company method counts only in the total."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_invoice(db.session, pid, number="CS-002", amount=250, payment_method_id=credit_project["regular_pm_id"])

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.total == pytest.approx(Decimal("250"))
        assert result.by_credits == Decimal("0")


def test_null_payment_method_is_personal(invitation_app, credit_project):
    """An invoice with no payment method recorded is not credit-funded."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_invoice(db.session, pid, number="CS-003", amount=125)

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.total == pytest.approx(Decimal("125"))
        assert result.by_credits == Decimal("0")


@pytest.mark.parametrize(
    "refunded_by,expected_credits",
    [
        ("company", Decimal("400")),  # company reimbursed it → company money
        (None, Decimal("400")),  # legacy row, no refunded_by → counts as company
        ("both", Decimal("400")),  # company reimbursed it (with the bank)
        ("bank", Decimal("0")),  # bank's money, never the company's
    ],
)
def test_refunded_rows_follow_refunded_by(invitation_app, credit_project, refunded_by, expected_credits):
    """A refunded expense counts as credit spend unless the bank alone refunded it."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_invoice(
            db.session,
            pid,
            number=f"CS-REF-{refunded_by}",
            amount=400,
            payment_method_id=credit_project["regular_pm_id"],
            refundable_status="refunded",
            refunded_by=refunded_by,
        )

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.total == pytest.approx(Decimal("400"))
        assert result.by_credits == pytest.approx(expected_credits)


def test_released_funds_excluded_from_both_figures(invitation_app, credit_project):
    """Released funds are budget inflow — they never count as spend of either kind."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_invoice(
            db.session,
            pid,
            number="CS-RF",
            amount=90000,
            type="released_funds",
            payment_method_id=credit_project["company_pm_id"],
        )

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.total == Decimal("0")
        assert result.by_credits == Decimal("0")


def test_company_refund_nets_credits_down(invitation_app, credit_project):
    """A company-issued refund carries negative lines and reduces credit spend."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        pm = credit_project["company_pm_id"]
        _add_invoice(db.session, pid, number="CS-004", amount=500, payment_method_id=pm)
        _add_invoice(db.session, pid, number="CS-005", amount=-200, type="return", payment_method_id=pm)

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.total == pytest.approx(Decimal("300"))
        assert result.by_credits == pytest.approx(Decimal("300"))


def test_credits_floored_at_zero(invitation_app, credit_project):
    """Refunds exceeding company spend floor credits at 0 rather than going negative."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        pm = credit_project["company_pm_id"]
        _add_invoice(db.session, pid, number="CS-006", amount=100, payment_method_id=pm)
        _add_invoice(db.session, pid, number="CS-007", amount=-350, type="return", payment_method_id=pm)

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.total == pytest.approx(Decimal("-250"))
        assert result.by_credits == Decimal("0")


def test_soft_deleted_company_method_still_counts(invitation_app, credit_project):
    """Deactivating a payment method must not erase spend that already happened."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        pm_id = credit_project["company_pm_id"]
        _add_invoice(db.session, pid, number="CS-008", amount=175, payment_method_id=pm_id)

        db.session.query(PaymentMethodModel).filter_by(id=pm_id).update({"is_active": False})
        db.session.commit()

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.by_credits == pytest.approx(Decimal("175"))


def test_labor_never_counts_as_credit(invitation_app, credit_project):
    """Labor entries are always out-of-pocket: they raise total, never credits."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]

        worker = WorkerModel(
            id=uuid4(),
            project_id=pid,
            name="Credit Split Worker",
            daily_rate=Decimal("200.00"),
            is_active=True,
        )
        db.session.add(worker)
        db.session.flush()
        db.session.add(LaborEntryModel(id=uuid4(), worker_id=worker.id, date=date(2025, 5, 2), shift_type="full"))
        db.session.commit()

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.total == pytest.approx(Decimal("200"))
        assert result.by_credits == Decimal("0")


def _worker_with_days(session, project_id, *, rate, days, name):
    """A worker at `rate` with one full shift on each date in `days`."""
    worker = WorkerModel(
        id=uuid4(),
        project_id=project_id,
        name=name,
        daily_rate=Decimal(rate),
        is_active=True,
    )
    session.add(worker)
    session.flush()
    for day in days:
        session.add(LaborEntryModel(id=uuid4(), worker_id=worker.id, date=day, shift_type="full"))
    session.commit()
    return worker


def test_back_dated_rate_change_reprices_project_spend(invitation_app, credit_project):
    """Each day costs the rate in force on that day, not the worker's base rate.

    A raise effective mid-month moves attendance and salary figures because both resolve
    the rate per entry date. Spend has to move with them, or the project silently
    under-reports what the work cost.
    """
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        worker = _worker_with_days(
            db.session,
            pid,
            rate="100.00",
            days=[date(2025, 7, 1), date(2025, 7, 10), date(2025, 7, 11)],
            name="Raise Worker",
        )

        assert _reader(db.session).sum_spent_by_projects([pid])[pid].total == pytest.approx(Decimal("300"))

        db.session.add(
            WorkerRateChangeModel(
                id=uuid4(),
                worker_id=worker.id,
                effective_date=date(2025, 7, 10),
                daily_rate=Decimal("150.00"),
            )
        )
        db.session.commit()

        # 07-01 keeps the old 100; the day the raise lands and the day after cost 150.
        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.total == pytest.approx(Decimal("400"))


def test_amount_override_still_wins_over_the_resolved_rate(invitation_app, credit_project):
    """A hand-entered amount is what the day cost; no rate change may overwrite it."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        worker = _worker_with_days(
            db.session,
            pid,
            rate="100.00",
            days=[date(2025, 8, 5)],
            name="Override Worker",
        )
        entry = db.session.query(LaborEntryModel).filter_by(worker_id=worker.id).one()
        entry.amount_override = Decimal("80.00")
        db.session.add(
            WorkerRateChangeModel(
                id=uuid4(),
                worker_id=worker.id,
                effective_date=date(2025, 8, 1),
                daily_rate=Decimal("150.00"),
            )
        )
        db.session.commit()

        assert _reader(db.session).sum_spent_by_projects([pid])[pid].total == pytest.approx(Decimal("80"))


def test_company_methods_do_not_leak_across_companies(invitation_app, credit_project):
    """A second company's project must not inherit the first company's payment methods."""
    from app import db

    with invitation_app.app_context():
        owner_id = credit_project["owner_id"]
        now = datetime.now(timezone.utc)

        other_company = CompanyModel(
            id=uuid4(),
            legal_name="Other SARL",
            address="2 rue Ailleurs",
            created_by=owner_id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(other_company)
        db.session.flush()
        other_project = ProjectModel(name="Other Company Project", owner_id=owner_id, company_id=other_company.id)
        db.session.add(other_project)
        db.session.commit()

        pid1 = credit_project["project_id"]
        pid2 = other_project.id

        _add_invoice(db.session, pid1, number="CS-009", amount=600, payment_method_id=credit_project["company_pm_id"])
        # Same method id, but this project belongs to a different company.
        _add_invoice(db.session, pid2, number="CS-010", amount=700, payment_method_id=credit_project["company_pm_id"])

        result = _reader(db.session).sum_spent_by_projects([pid1, pid2])
        assert result[pid1].by_credits == pytest.approx(Decimal("600"))
        assert result[pid2].total == pytest.approx(Decimal("700"))
        assert result[pid2].by_credits == Decimal("0")

        db.session.execute(
            __import__("sqlalchemy").text("DELETE FROM invoices WHERE project_id = :id"),
            {"id": str(pid2)},
        )
        db.session.execute(
            __import__("sqlalchemy").text("DELETE FROM projects WHERE id = :id"),
            {"id": str(pid2)},
        )
        db.session.commit()


def test_credit_figure_matches_expense_page_kpi(invitation_app, credit_project):
    """The card's credit figure must equal the Expense page's sum_company_spent, always.

    This is the whole point of routing both through ``is_company_paid`` — if these two ever
    diverge, the same concept shows two numbers in the product.
    """
    from app import db
    from app.infrastructure.adapters.sqlalchemy_invoice import SQLAlchemyInvoiceRepository

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_invoice(
            db.session,
            pid,
            number="CS-012",
            amount=1000,
            payment_method_id=credit_project["company_pm_id"],
            items=[{"quantity": "2", "unit_price": "500", "vat_rate": "20"}],
        )
        _add_invoice(db.session, pid, number="CS-013", amount=333, payment_method_id=credit_project["regular_pm_id"])

        from_card = _reader(db.session).sum_spent_by_projects([pid])[pid].by_credits
        from_expense_page = SQLAlchemyInvoiceRepository(db.session).sum_company_spent(pid)

        assert from_card == pytest.approx(from_expense_page)
        # 2 x 500 x 1.20 = 1200 TTC
        assert from_card == pytest.approx(Decimal("1200"))


def test_empty_project_list_returns_empty_dict(invitation_app):
    """No ids in, no query out."""
    from app import db

    with invitation_app.app_context():
        assert _reader(db.session).sum_spent_by_projects([]) == {}


# ---------------------------------------------------------------------------
# Labor accrual vs settlement: paid, unpaid, and the reconciliation invariant
# ---------------------------------------------------------------------------


# The month _add_labor_entries logs its days in: a payment names it to settle them
# (each month stands alone; a payment with no service month settles no month).
JUNE = date(2025, 6, 1)


def _add_labor_entries(session, project_id, *, days, daily_rate="200.00", name="Worker"):
    """Log `days` full shifts for a fresh worker; accrues days x daily_rate."""
    worker = WorkerModel(
        id=uuid4(),
        project_id=project_id,
        name=name,
        daily_rate=Decimal(daily_rate),
        is_active=True,
    )
    session.add(worker)
    session.flush()
    for i in range(days):
        session.add(LaborEntryModel(id=uuid4(), worker_id=worker.id, date=date(2025, 6, i + 1), shift_type="full"))
    session.commit()
    return worker


def test_labor_invoice_settles_accrual_without_inflating_total(invitation_app, credit_project):
    """Paying a worker records who funded the work; it must not bill the work twice."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        worker = _add_labor_entries(db.session, pid, days=3)  # accrues 600

        before = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert before.total == pytest.approx(Decimal("600"))
        assert before.labor_unpaid == pytest.approx(Decimal("600"))

        _add_invoice(
            db.session,
            pid,
            number="CS-LAB-1",
            amount=250,
            type="labor",
            worker_id=worker.id,
            service_month=JUNE,
            payment_method_id=credit_project["regular_pm_id"],
        )

        after = _reader(db.session).sum_spent_by_projects([pid])[pid]
        # Total is unchanged: the payment settles part of the accrual, it is not new cost.
        assert after.total == pytest.approx(Decimal("600"))
        assert after.labor_paid == pytest.approx(Decimal("250"))
        assert after.labor_unpaid == pytest.approx(Decimal("350"))
        assert after.personal == pytest.approx(Decimal("250"))


def test_unpaid_is_everything_when_no_labor_invoice_exists(invitation_app, credit_project):
    """Attendance with no payment yet is entirely owed."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_labor_entries(db.session, pid, days=2)

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.labor_accrued == pytest.approx(Decimal("400"))
        assert result.labor_paid == Decimal("0")
        assert result.labor_unpaid == pytest.approx(Decimal("400"))
        assert result.personal == Decimal("0")


def test_unpaid_floors_at_zero_when_workers_are_overpaid(invitation_app, credit_project):
    """Paying more than was accrued yields 0 owed, never a negative."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        worker = _add_labor_entries(db.session, pid, days=1)  # accrues 200
        _add_invoice(
            db.session,
            pid,
            number="CS-LAB-2",
            amount=500,
            type="labor",
            worker_id=worker.id,
            service_month=JUNE,
            payment_method_id=credit_project["regular_pm_id"],
        )

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.labor_unpaid == Decimal("0")


def test_company_paid_labor_invoice_is_credit_not_personal(invitation_app, credit_project):
    """Who settled the wage decides which bucket it lands in."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        worker = _add_labor_entries(db.session, pid, days=2)  # 400
        _add_invoice(
            db.session,
            pid,
            number="CS-LAB-3",
            amount=150,
            type="labor",
            worker_id=worker.id,
            service_month=JUNE,
            payment_method_id=credit_project["company_pm_id"],
        )

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.by_credits == pytest.approx(Decimal("150"))
        assert result.personal == Decimal("0")
        assert result.labor_unpaid == pytest.approx(Decimal("250"))


def test_personal_by_type_sums_to_personal(invitation_app, credit_project):
    """Every personal euro is attributed to exactly one expense type."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        cash = credit_project["regular_pm_id"]
        _add_labor_entries(db.session, pid, days=1)
        _add_invoice(db.session, pid, number="CS-T1", amount=100, type="labor", payment_method_id=cash)
        _add_invoice(db.session, pid, number="CS-T2", amount=300, type="materials_services", payment_method_id=cash)
        _add_invoice(db.session, pid, number="CS-T3", amount=50, type="others", payment_method_id=cash)
        _add_invoice(db.session, pid, number="CS-T4", amount=-20, type="return", payment_method_id=cash)

        result = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert result.personal_by_type["labor"] == pytest.approx(Decimal("100"))
        assert result.personal_by_type["materials_services"] == pytest.approx(Decimal("300"))
        assert result.personal_by_type["others"] == pytest.approx(Decimal("50"))
        assert result.personal_by_type["return"] == pytest.approx(Decimal("-20"))
        assert sum(result.personal_by_type.values()) == pytest.approx(result.personal)


def test_reconciliation_invariant_holds_on_mixed_data(invitation_app, credit_project):
    """credits + personal + unpaid == total, on data exercising every branch.

    This is the guard for the whole model: if any figure is double counted or dropped,
    the three buckets stop adding up to the project's spend.
    """
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        company = credit_project["company_pm_id"]
        cash = credit_project["regular_pm_id"]

        worker = _add_labor_entries(db.session, pid, days=4)  # 800 accrued
        _add_invoice(
            db.session,
            pid,
            number="CS-M1",
            amount=1000,
            type="labor",
            worker_id=worker.id,
            service_month=JUNE,
            payment_method_id=company,
        )
        _add_invoice(
            db.session,
            pid,
            number="CS-M2",
            amount=90,
            type="labor",
            worker_id=worker.id,
            service_month=JUNE,
            payment_method_id=cash,
        )
        _add_invoice(db.session, pid, number="CS-M3", amount=400, type="materials_services", payment_method_id=company)
        _add_invoice(db.session, pid, number="CS-M4", amount=250, type="materials_services", payment_method_id=cash)
        _add_invoice(db.session, pid, number="CS-M5", amount=75, type="others", payment_method_id=cash)
        _add_invoice(db.session, pid, number="CS-M6", amount=99999, type="released_funds")

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.by_credits + r.personal + r.unassigned + r.labor_unpaid == pytest.approx(r.total)

        # Labor: 800 accrued but 1090 actually paid out (1000 company + 90 cash), so labor
        # costs the larger figure — the 290 over the accrual left an account for real.
        # Plus non-labor invoices 400 + 250 + 75. released_funds stays out of every figure.
        assert r.labor_accrued == pytest.approx(Decimal("800"))
        assert r.labor_paid == pytest.approx(Decimal("1090"))
        assert r.labor_unpaid == Decimal("0")
        assert r.total == pytest.approx(Decimal("1090") + Decimal("400") + Decimal("250") + Decimal("75"))
        # The ledger figure sums the invoices and nothing else — here every euro of labor
        # was invoiced, so it lands on the same number as `total`.
        assert r.invoiced == pytest.approx(r.total)


def test_wages_paid_without_logged_attendance_still_count_as_spend(invitation_app, credit_project):
    """Paying a worker whose days were never logged is real spend, not a rounding hole.

    Guards the max(accrued, paid) rule: without it the payment would vanish from `total`
    and the reconciliation invariant would break whenever workers are overpaid.
    """
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_invoice(
            db.session,
            pid,
            number="CS-LAB-NOLOG",
            amount=700,
            type="labor",
            payment_method_id=credit_project["regular_pm_id"],
        )

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.labor_accrued == Decimal("0")
        assert r.labor_paid == pytest.approx(Decimal("700"))
        assert r.labor_unpaid == Decimal("0")
        assert r.total == pytest.approx(Decimal("700"))
        assert r.by_credits + r.personal + r.unassigned + r.labor_unpaid == pytest.approx(r.total)


def test_worker_less_labor_invoice_settles_nobody(invitation_app, credit_project):
    """A labor payment with no worker recorded cannot cancel anyone's due.

    There is no worker to credit it to, so it is money out on top of what is still
    owed — exactly what the labor tab shows, and what the old project-wide netting hid.
    """
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_labor_entries(db.session, pid, days=3)  # 600 accrued, by one worker
        _add_invoice(
            db.session,
            pid,
            number="CS-LAB-ORPHAN",
            amount=250,
            type="labor",
            payment_method_id=credit_project["regular_pm_id"],
        )

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.labor_accrued == pytest.approx(Decimal("600"))
        assert r.labor_paid == pytest.approx(Decimal("250"))
        assert r.labor_unpaid == pytest.approx(Decimal("600"))
        assert r.total == pytest.approx(Decimal("850"))
        assert r.by_credits + r.personal + r.unassigned + r.labor_unpaid == pytest.approx(r.total)


def test_unpaid_is_reconciled_per_worker_not_project_wide(invitation_app, credit_project):
    """Overpaying one worker must not erase what another is still owed."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        cash = credit_project["regular_pm_id"]
        alice = _add_labor_entries(db.session, pid, days=2, name="Alice")  # 400 accrued
        bob = _add_labor_entries(db.session, pid, days=3, name="Bob")  # 600 accrued

        _add_invoice(
            db.session,
            pid,
            number="CS-W1",
            amount=900,
            type="labor",
            worker_id=alice.id,
            service_month=JUNE,
            payment_method_id=cash,
        )
        _add_invoice(
            db.session,
            pid,
            number="CS-W2",
            amount=100,
            type="labor",
            worker_id=bob.id,
            service_month=JUNE,
            payment_method_id=cash,
        )

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.labor_accrued == pytest.approx(Decimal("1000"))
        assert r.labor_paid == pytest.approx(Decimal("1000"))
        # Alice is 500 over, Bob is 500 short. Netting project-wide would report 0 owed;
        # Bob is still owed 500.
        assert r.labor_unpaid == pytest.approx(Decimal("500"))
        # Kept per worker for the company overview: only Bob, only his month (Alice's 500 over
        # is not owed and cancels nothing).
        assert r.labor_unpaid_by_worker == {bob.id: {"2025-06": Decimal("500")}}
        assert r.labor_unpaid_by_month == {"2025-06": Decimal("500")}
        assert r.total == pytest.approx(Decimal("1500"))
        assert r.by_credits + r.personal + r.unassigned + r.labor_unpaid == pytest.approx(r.total)


def _log_days(session, worker, month: date, days: int) -> None:
    """Full shifts on the first `days` days of `month` for an existing worker."""
    for i in range(days):
        session.add(LaborEntryModel(id=uuid4(), worker_id=worker.id, date=month.replace(day=i + 1), shift_type="full"))
    session.commit()


def test_an_overpaid_month_never_settles_another_month(invitation_app, credit_project):
    """Each month's wages stand alone, for the same worker too (owner, 2026-10-18).

    July: 50 advanced with no days logged; August: 600 earned, 600 paid; September: 300
    earned, 100 paid. Still owed: September's 200. Netting the worker's months would
    report 150, letting July's advance pay part of September.
    """
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        cash = credit_project["regular_pm_id"]
        worker = WorkerModel(id=uuid4(), project_id=pid, name="Sơn", daily_rate=Decimal("150.00"), is_active=True)
        db.session.add(worker)
        db.session.flush()
        _log_days(db.session, worker, date(2025, 8, 1), 4)  # 600
        _log_days(db.session, worker, date(2025, 9, 1), 2)  # 300
        for number, amount, month in (
            ("CS-MONTH-7", 50, date(2025, 7, 1)),
            ("CS-MONTH-8", 600, date(2025, 8, 1)),
            ("CS-MONTH-9", 100, date(2025, 9, 1)),
        ):
            _add_invoice(
                db.session,
                pid,
                number=number,
                amount=amount,
                type="labor",
                worker_id=worker.id,
                service_month=month,
                payment_method_id=cash,
            )

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.labor_accrued == pytest.approx(Decimal("900"))
        assert r.labor_paid == pytest.approx(Decimal("750"))
        assert r.labor_unpaid == pytest.approx(Decimal("200"))
        assert r.labor_unpaid_by_worker == {worker.id: {"2025-09": Decimal("200")}}
        # The July advance left an account for real: labor costs 750 paid + 200 owed.
        assert r.total == pytest.approx(Decimal("950"))
        assert r.by_credits + r.personal + r.unassigned + r.labor_unpaid == pytest.approx(r.total)


def test_a_payment_without_service_month_settles_no_month(invitation_app, credit_project):
    """A wage paid to a worker without saying for which month settles no month.

    The rule the web labor page (it lists such payments to be given a month) and the
    mobile wages card already follow. It is the open half of owner question Q1 (T-03):
    if the owner decides such a payment settles the worker's oldest unpaid months instead,
    this test changes to 350 owed.
    """
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        worker = _add_labor_entries(db.session, pid, days=3)  # 600 accrued in June
        _add_invoice(
            db.session,
            pid,
            number="CS-NOMONTH",
            amount=250,
            type="labor",
            worker_id=worker.id,
            payment_method_id=credit_project["regular_pm_id"],
        )

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.labor_paid == pytest.approx(Decimal("250"))
        assert r.labor_unpaid == pytest.approx(Decimal("600"))
        assert r.total == pytest.approx(Decimal("850"))
        assert r.by_credits + r.personal + r.unassigned + r.labor_unpaid == pytest.approx(r.total)


def test_invoiced_is_the_invoice_ledger_without_accruals(invitation_app, credit_project):
    """`invoiced` must equal what the invoice list adds up to on screen.

    Spend invoices minus credit notes, released_funds excluded, and no accrued wage that
    was never invoiced — that last part is what makes it differ from `total`.
    """
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        cash = credit_project["regular_pm_id"]
        worker = _add_labor_entries(db.session, pid, days=3)  # 600 accrued, 200 invoiced below

        _add_invoice(
            db.session,
            pid,
            number="CS-INV-1",
            amount=200,
            type="labor",
            worker_id=worker.id,
            service_month=JUNE,
            payment_method_id=cash,
        )
        _add_invoice(db.session, pid, number="CS-INV-2", amount=500, type="materials_services", payment_method_id=cash)
        _add_invoice(db.session, pid, number="CS-INV-3", amount=80, type="others", payment_method_id=cash)
        _add_invoice(db.session, pid, number="CS-INV-4", amount=-50, type="return", payment_method_id=cash)
        _add_invoice(db.session, pid, number="CS-INV-5", amount=90000, type="released_funds")

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.invoiced == pytest.approx(Decimal("730"))
        # `total` adds the 400 still owed to the worker, which no invoice records yet.
        assert r.total == pytest.approx(Decimal("1130"))


def test_invoiced_is_zero_for_a_project_with_only_accruals(invitation_app, credit_project):
    """Logged days nobody has been paid for are a cost, but they are not a ledger entry."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_labor_entries(db.session, pid, days=2)

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.invoiced == Decimal("0")
        assert r.total == pytest.approx(Decimal("400"))


def test_banked_hours_bonus_is_accrued_like_the_labor_summary(invitation_app, credit_project):
    """Supplement hours are paid as bonus days; project labor must count them.

    Priced per calendar month at the rate in force on the month's last day, exactly as
    the labor summary does, so `labor_accrued` equals its total cost and a worker paid
    priced days + bonus owes nothing.
    """
    from app import db
    from app.application.labor.get_labor_summary import GetLaborSummaryRequest, GetLaborSummaryUseCase
    from app.infrastructure.adapters.sqlalchemy_labor_entry import SQLAlchemyLaborEntryRepository

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        worker = WorkerModel(id=uuid4(), project_id=pid, name="Banked", daily_rate=Decimal("100.00"), is_active=True)
        db.session.add(worker)
        db.session.flush()
        for day, shift, hours in [
            (date(2025, 9, 3), "full", 5),
            (date(2025, 9, 4), None, 7),  # Sept: 12 h banked → 1.5 bonus days at 100
            (date(2025, 10, 2), "full", 4),  # Oct: 4 h → half a day at the Oct-end rate (120)
        ]:
            db.session.add(
                LaborEntryModel(id=uuid4(), worker_id=worker.id, date=day, shift_type=shift, supplement_hours=hours)
            )
        db.session.add(
            WorkerRateChangeModel(
                id=uuid4(), worker_id=worker.id, effective_date=date(2025, 10, 15), daily_rate=Decimal("120.00")
            )
        )
        db.session.commit()

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        # 2 priced days at 100 + 150 (Sept bonus) + 60 (Oct bonus).
        assert r.labor_accrued == pytest.approx(Decimal("410"))
        summary = GetLaborSummaryUseCase(SQLAlchemyLaborEntryRepository(db.session)).execute(
            GetLaborSummaryRequest(project_id=pid)
        )
        assert r.labor_accrued == pytest.approx(Decimal(str(summary.total_cost)))

        for number, amount, month in (("CS-BONUS-1", 250, date(2025, 9, 1)), ("CS-BONUS-2", 160, date(2025, 10, 1))):
            _add_invoice(
                db.session,
                pid,
                number=number,
                amount=amount,
                type="labor",
                worker_id=worker.id,
                service_month=month,
                payment_method_id=credit_project["regular_pm_id"],
            )
        paid = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert paid.labor_unpaid == Decimal("0")
        assert paid.total == pytest.approx(Decimal("410"))


def test_spent_sums_the_invoices_as_the_ledger_shows_them(invitation_app, credit_project):
    """Each line counts at the cent it is shown at: 2 x (2.5 x 19.99) is 49.98 + 49.98 = 99.96, and
    two 0.125 lines are 0.13 + 0.13 — never the unrounded 99.95 / 0.25."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        line = {"description": "Paint", "quantity": "2.5", "unit_price": "19.99", "vat_rate": 0}
        _add_invoice(db.session, pid, number="CS-ROUND-1", amount=0, items=[line, line])
        tiny = {"description": "Nail", "quantity": "1", "unit_price": "0.125", "vat_rate": 0}
        _add_invoice(db.session, pid, number="CS-ROUND-2", amount=0, items=[tiny, tiny])

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.total == Decimal("100.22")
        assert r.invoiced == Decimal("100.22")
        # No payment method: the spend sits in no purse, not in the personal one.
        assert r.personal == Decimal("0")
        assert r.unassigned == Decimal("100.22")
        assert r.unassigned_by_type["materials_services"] == Decimal("100.22")


def test_no_method_and_unflagged_method_are_unassigned_not_personal(invitation_app, credit_project):
    """Personal = personal-flagged methods only, like the Expense page's purse split."""
    from app import db

    with invitation_app.app_context():
        pid = credit_project["project_id"]
        _add_invoice(db.session, pid, number="CS-U1", amount=100, payment_method_id=credit_project["regular_pm_id"])
        _add_invoice(db.session, pid, number="CS-U2", amount=269.5)
        _add_invoice(db.session, pid, number="CS-U3", amount=80, payment_method_id=credit_project["unflagged_pm_id"])
        _add_invoice(
            db.session,
            pid,
            number="CS-U4",
            amount=-30,
            type="return",
            payment_method_id=credit_project["unflagged_pm_id"],
        )
        _add_invoice(db.session, pid, number="CS-U5", amount=500, payment_method_id=credit_project["company_pm_id"])

        r = _reader(db.session).sum_spent_by_projects([pid])[pid]
        assert r.by_credits == Decimal("500")
        assert r.personal == Decimal("100")
        assert r.unassigned == Decimal("319.5")
        assert r.unassigned_by_type == {"materials_services": Decimal("349.5"), "return": Decimal("-30")}
        assert r.by_credits + r.personal + r.unassigned + r.labor_unpaid == r.total
