"""API tests for GET /companies/<id>/overview (S3-BE-11, po §17.4 and §17.5).

The company below has three sites:

| Site | Budget | Expenses (materials and services) | Expected |
|---|---|---|---|
| "An" | 1 000 | 350 (refundable, nobody paid back) + 120 (refunded by the bank) | spent 470 |
| "Binh" | 500 | 80 (refunded by both: nothing waits) | spent 80 |
| "Cuc" | none | 200 | spent 200, not in "spent on budgeted" |

Expected totals: budget 1 500, spent 750, spent on budgeted 550, remaining 950; the company
still owes 350 + 120 (2 expenses, 1 site); the bank still owes 350 (1 expense, 1 site).
Rights: company admin 200; manager, member and the admin of another company 403; an
unknown company 404.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.infrastructure.database.models import ProjectModel, UserModel
from tests.auth_login_helper import mint_access_token
from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy


def _expense(project_id, number: str, amount: str, status=None, refunded_by=None):
    from app.infrastructure.database.models.invoice import InvoiceModel

    return InvoiceModel(
        id=uuid4(),
        project_id=project_id,
        invoice_number=number,
        type="materials_services",
        issue_date=date(2026, 11, 15),
        recipient_name="Supplier",
        items=[{"description": "Vật tư", "quantity": "1", "unit_price": amount}],
        refundable_status=status,
        refunded_by=refunded_by,
    )


@pytest.fixture(scope="module")
def overview_app():
    from app import create_app, db
    from app.infrastructure.database.models.company import CompanyModel
    from app.infrastructure.database.models.user_company_access import UserCompanyAccessModel
    from config import TestingConfig

    class OverviewTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(OverviewTestConfig)
    with test_app.app_context():
        db.create_all()
        admin = UserModel(email="ov_admin@test.com", is_active=True, display_name="Admin")
        manager = UserModel(email="ov_manager@test.com", is_active=True)
        member = UserModel(email="ov_member@test.com", is_active=True)
        other = UserModel(email="ov_other@test.com", is_active=True)
        db.session.add_all([admin, manager, member, other])
        db.session.flush()

        company_id = company_for_projects(db.session, admin.id)
        an = ProjectModel(name="An", owner_id=admin.id, company_id=company_id, budget=Decimal("1000"))
        binh = ProjectModel(name="Binh", owner_id=admin.id, company_id=company_id, budget=Decimal("500"))
        cuc = ProjectModel(name="Cuc", owner_id=admin.id, company_id=company_id, budget=None)
        db.session.add_all([an, binh, cuc])
        db.session.flush()
        db.session.add_all(
            [
                _expense(an.id, "E-1", "350", "refundable"),
                _expense(an.id, "E-2", "120", "refunded", "bank"),
                _expense(binh.id, "E-3", "80", "refunded", "both"),
                _expense(cuc.id, "E-4", "200"),
            ]
        )
        for uid in (manager.id, member.id):
            db.session.execute(
                text("INSERT INTO user_projects (user_id, project_id, assigned_at) VALUES (:uid, :pid, :at)"),
                {"uid": str(uid), "pid": str(an.id), "at": datetime.now(timezone.utc)},
            )
        db.session.commit()
        test_app._company_id = str(company_id)
        test_app._ids = {"An": str(an.id), "Binh": str(binh.id), "Cuc": str(cuc.id)}
        roles = {admin.id: "admin", manager.id: "manager", member.id: "member"}
        other_id = other.id

    seed_company_tenancy(test_app, roles=roles)

    with test_app.app_context():
        now = datetime.now(timezone.utc)
        second = CompanyModel(
            id=uuid4(), legal_name="Other Co", address="2 rue", created_by=other_id, created_at=now, updated_at=now
        )
        db.session.add(second)
        db.session.flush()
        db.session.add(
            UserCompanyAccessModel(
                user_id=other_id, company_id=second.id, role="admin", is_primary=True, attached_at=now
            )
        )
        db.session.commit()

    yield test_app


def _get(app, email: str, company_id: str):
    client = app.test_client()
    headers = {"Authorization": f"Bearer {mint_access_token(client, email)}"}
    return client.get(f"/api/v1/companies/{company_id}/overview", headers=headers)


def test_admin_gets_the_company_in_one_answer(overview_app):
    resp = _get(overview_app, "ov_admin@test.com", overview_app._company_id)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["site_count"] == 3 and body["failed_sites"] == []
    assert [s["name"] for s in body["sites"]] == ["An", "Binh", "Cuc"]
    budget = body["totals"]["budget"]
    assert budget == {
        "total": "1500.00",
        "spent": "750.00",
        "spent_on_budgeted": "550.00",
        "remaining": "950.00",
        "used_pct": 36.67,
        "site_count": 3,
        "budgeted_site_count": 2,
    }
    an, binh, cuc = body["sites"]
    assert an["budget"] == {"total": "1000.00", "spent": "470.00", "remaining": "530.00", "used_pct": 47.0}
    assert cuc["budget"] == {"total": None, "spent": "200.00", "remaining": None, "used_pct": None}
    assert an["refunds"] == {
        "company_owes": {"total": "470.00", "count": 2},
        "bank_owes": {"total": "350.00", "count": 1},
    }
    assert binh["refunds"]["company_owes"]["count"] == 0 and binh["refunds"]["bank_owes"]["count"] == 0
    assert body["totals"]["refunds"] == {
        "company_owes": {"total": "470.00", "count": 2, "site_count": 1},
        "bank_owes": {"total": "350.00", "count": 1, "site_count": 1},
    }
    assert set(body["totals"]["fund_balances"]["company_purse"]) == {"above_zero", "below_zero"}
    assert body["totals"]["client_owed"]["all"] == {"count": 0, "total": "0.00"}
    assert all("not_yet_invoiced" not in s for s in body["sites"])


def test_refund_counts_equal_the_list_filter_totals(overview_app):
    """A tile's count is the ``total`` of the list it opens (TL review, choice 1a)."""
    client = overview_app.test_client()
    headers = {"Authorization": f"Bearer {mint_access_token(client, 'ov_admin@test.com')}"}
    cid = overview_app._company_id
    totals = _get(overview_app, "ov_admin@test.com", cid).get_json()["totals"]["refunds"]
    for channel, lane in (("company", "company_owes"), ("bank", "bank_owes")):
        resp = client.get(
            f"/api/v1/billing/materials-expenses?company_id={cid}&refundable=true&channel={channel}", headers=headers
        )
        assert resp.status_code == 200, resp.get_data(as_text=True)
        assert resp.get_json()["total"] == totals[lane]["count"]


@pytest.mark.parametrize("email", ["ov_manager@test.com", "ov_member@test.com", "ov_other@test.com"])
def test_not_an_admin_of_this_company_is_refused(overview_app, email):
    assert _get(overview_app, email, overview_app._company_id).status_code == 403


def test_unknown_company_is_404(overview_app):
    assert _get(overview_app, "ov_admin@test.com", str(uuid4())).status_code == 404


def test_a_site_whose_read_fails_is_named_and_the_others_are_kept(overview_app, monkeypatch):
    """TL review S1: a real failing SQL statement in one site's read (the session is rolled
    back, then the sites are read one by one): that site is failed and named, never zero,
    the others keep their figures, the totals are withheld. The same run on PostgreSQL
    (aborted transaction) is in sprint-4/dev/backend.md (``probe_failed_site.py``)."""
    from uuid import UUID

    from app import db
    from app.infrastructure.database.repositories.sqlalchemy_company_overview_reader import (
        SqlAlchemyCompanyOverviewReader,
    )

    broken = UUID(overview_app._ids["Binh"])
    real_spend = SqlAlchemyCompanyOverviewReader.spend

    def spend(self, project_ids):
        if broken in project_ids:
            db.session.execute(text("SELECT * FROM s3be11_no_such_table"))
        return real_spend(self, project_ids)

    monkeypatch.setattr(SqlAlchemyCompanyOverviewReader, "spend", spend)
    resp = _get(overview_app, "ov_admin@test.com", overview_app._company_id)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["failed_sites"] == [{"id": str(broken), "name": "Binh"}]
    assert [s["status"] for s in body["sites"]] == ["ok", "failed", "ok"]
    binh = body["sites"][1]
    assert binh["budget"] is None and binh["refunds"] is None and binh["purses"] is None
    assert body["sites"][0]["budget"]["spent"] == "470.00"
    assert body["sites"][2]["budget"]["spent"] == "200.00"
    assert body["totals"] is None


def test_when_no_site_can_be_computed_the_answer_is_503(overview_app, monkeypatch):
    """TL review should-fix 1: an outage is not nine failed sites; the page shows its error."""
    from app import db
    from app.infrastructure.database.repositories.sqlalchemy_company_overview_reader import (
        SqlAlchemyCompanyOverviewReader,
    )

    def spend(self, project_ids):
        db.session.execute(text("SELECT * FROM s3be11_no_such_table"))

    monkeypatch.setattr(SqlAlchemyCompanyOverviewReader, "spend", spend)
    resp = _get(overview_app, "ov_admin@test.com", overview_app._company_id)
    assert resp.status_code == 503, resp.get_data(as_text=True)
    assert resp.get_json()["error"] == "ServiceUnavailable"


def test_w3_1c_sites_without_a_budget_are_the_difference_of_two_whole_counts(overview_app):
    """po.md §11.5 W3-1c, TL 23:49Z: {k} = site_count − budgeted_site_count, two whole numbers of
    one object counted in one pass (Cuc has no budget); no third count is served."""
    body = _get(overview_app, "ov_admin@test.com", overview_app._company_id).get_json()
    budget = body["totals"]["budget"]
    n, b = budget["site_count"], budget["budgeted_site_count"]
    assert type(n) is int and type(b) is int and 0 <= b <= n
    assert n == body["site_count"] == len(body["sites"])
    assert n - b == 1 == sum(1 for s in body["sites"] if s["budget"]["total"] is None)
    assert not any("unbudgeted" in key or "without" in key for key in budget)
