"""API tests for GET /companies/<id>/personal-expenses (sprint 5, owner card A).

The company has three sites and two payment methods, "Thẻ cá nhân" (personal) and "Thẻ công
ty" (company):

| Site | Row | Paid with | Refund state | In the list |
|---|---|---|---|---|
| "An" | E-1 materials 350,00 | personal | refundable | yes |
| "An" | E-2 materials 120,50 | personal | refunded by the bank | yes (bank only) |
| "An" | E-3 materials 80,00 | personal | refunded by the company | no (company spend) |
| "An" | E-4 labor 3 600,00 | personal | none | yes |
| "An" | E-5 materials 999,00 | company | none | no |
| "An" | R-1 credit note −20,50 | personal | none | yes (negative row) |
| "Binh" | E-6 others 40,00 | personal | none | yes |
| "Cuc" | E-7 materials 200,00 | no method | none | no (the site is absent) |

Expected: An 4 050,00 (4 rows), Binh 40,00 (1 row), total 4 090,00 over 5 rows; the total is
the overview tile's ``totals.personal_spent.total``. Rights as the overview: company admin
200; manager, member and the admin of another company 403; unknown company 404.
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


def _row(project_id, number, kind, amount, day, method=None, status=None, refunded_by=None, payee="Point P"):
    from app.infrastructure.database.models.invoice import InvoiceModel

    return InvoiceModel(
        id=uuid4(),
        project_id=project_id,
        invoice_number=number,
        type=kind,
        issue_date=day,
        recipient_name=payee,
        items=[{"description": "Dòng", "quantity": "1", "unit_price": amount}],
        payment_method_id=method.id if method is not None else None,
        payment_method_label=method.label if method is not None else None,
        refundable_status=status,
        refunded_by=refunded_by,
    )


@pytest.fixture(scope="module")
def personal_app():
    from app import create_app, db
    from app.infrastructure.database.models.company import CompanyModel
    from app.infrastructure.database.models.payment_method import PaymentMethodModel
    from app.infrastructure.database.models.user_company_access import UserCompanyAccessModel
    from config import TestingConfig

    class PersonalTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(PersonalTestConfig)
    with test_app.app_context():
        db.create_all()
        admin = UserModel(email="pe_admin@test.com", is_active=True, display_name="Admin")
        manager = UserModel(email="pe_manager@test.com", is_active=True)
        member = UserModel(email="pe_member@test.com", is_active=True)
        other = UserModel(email="pe_other@test.com", is_active=True)
        db.session.add_all([admin, manager, member, other])
        db.session.flush()

        company_id = company_for_projects(db.session, admin.id)
        an = ProjectModel(name="An", owner_id=admin.id, company_id=company_id, budget=Decimal("10000"))
        binh = ProjectModel(name="Binh", owner_id=admin.id, company_id=company_id, budget=None)
        cuc = ProjectModel(name="Cuc", owner_id=admin.id, company_id=company_id, budget=None)
        personal = PaymentMethodModel(company_id=company_id, label="Thẻ cá nhân", is_personal_payment=True)
        company = PaymentMethodModel(company_id=company_id, label="Thẻ công ty", is_company_payment=True)
        db.session.add_all([an, binh, cuc, personal, company])
        db.session.flush()
        db.session.add_all(
            [
                _row(an.id, "E-1", "materials_services", "350", date(2026, 11, 3), personal, "refundable"),
                _row(an.id, "E-2", "materials_services", "120.50", date(2026, 11, 20), personal, "refunded", "bank"),
                _row(an.id, "E-3", "materials_services", "80", date(2026, 11, 21), personal, "refunded", "company"),
                _row(an.id, "E-4", "labor", "3600", date(2026, 12, 4), personal, payee="Minh"),
                _row(an.id, "E-5", "materials_services", "999", date(2026, 12, 5), company),
                _row(an.id, "R-1", "return", "-20.50", date(2026, 11, 25), personal),
                _row(binh.id, "E-6", "others", "40", date(2026, 10, 9), personal, payee="Sanef"),
                _row(cuc.id, "E-7", "materials_services", "200", date(2026, 10, 10)),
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


def _get(app, email: str, company_id: str, path: str = "personal-expenses"):
    client = app.test_client()
    headers = {"Authorization": f"Bearer {mint_access_token(client, email)}"}
    return client.get(f"/api/v1/companies/{company_id}/{path}", headers=headers)


def test_admin_gets_the_personal_expenses_grouped_by_site(personal_app):
    resp = _get(personal_app, "pe_admin@test.com", personal_app._company_id)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body["company_id"] == personal_app._company_id
    assert body["total"] == "4090.00" and body["count"] == 5
    assert [(s["name"], s["total"], s["count"]) for s in body["sites"]] == [
        ("An", "4050.00", 4),
        ("Binh", "40.00", 1),
    ]
    an, binh = body["sites"]
    assert an["id"] == personal_app._ids["An"]
    # Newest first; the company-reimbursed E-3 and the company-paid E-5 are not personal spend.
    assert [(r["invoice_number"], r["amount"]) for r in an["expenses"]] == [
        ("E-4", "3600.00"),
        ("R-1", "-20.50"),
        ("E-2", "120.50"),
        ("E-1", "350.00"),
    ]
    assert an["expenses"][0] == {
        "id": an["expenses"][0]["id"],
        "invoice_number": "E-4",
        "type": "labor",
        "issue_date": "2026-12-04",
        "recipient_name": "Minh",
        "payment_method_label": "Thẻ cá nhân",
        "refundable_status": None,
        "refunded_by": None,
        "amount": "3600.00",
    }
    assert an["expenses"][2]["refundable_status"] == "refunded" and an["expenses"][2]["refunded_by"] == "bank"
    assert binh["expenses"][0]["type"] == "others" and binh["expenses"][0]["recipient_name"] == "Sanef"


def test_the_total_is_the_overview_tile_and_each_site_its_overview_row(personal_app):
    cid = personal_app._company_id
    body = _get(personal_app, "pe_admin@test.com", cid).get_json()
    overview = _get(personal_app, "pe_admin@test.com", cid, "overview").get_json()
    tile = overview["totals"]["personal_spent"]
    assert body["total"] == tile["total"]
    assert len(body["sites"]) == tile["site_count"]
    by_site = {s["id"]: s["personal_spent"] for s in overview["sites"]}
    for site in body["sites"]:
        assert site["total"] == by_site[site["id"]]
        assert sum(Decimal(r["amount"]) for r in site["expenses"]) == Decimal(site["total"])
    assert by_site[personal_app._ids["Cuc"]] == "0.00"


@pytest.mark.parametrize("email", ["pe_manager@test.com", "pe_member@test.com", "pe_other@test.com"])
def test_not_an_admin_of_this_company_is_refused(personal_app, email):
    assert _get(personal_app, email, personal_app._company_id).status_code == 403


def test_unknown_company_is_404(personal_app):
    assert _get(personal_app, "pe_admin@test.com", str(uuid4())).status_code == 404


def test_a_site_whose_credit_notes_exceed_its_spend_is_floored_at_zero():
    """The use case alone: a site's total never goes below 0, as its personal total elsewhere."""
    from app.application.companies.overview import OverviewSite
    from app.application.companies.personal_expenses import (
        CompanyPersonalExpensesReaderPort,
        ListCompanyPersonalExpensesUseCase,
    )

    a, b = uuid4(), uuid4()

    class Reader(CompanyPersonalExpensesReaderPort):
        def sites(self, company_id):
            return [OverviewSite(id=b, name="b site", budget=None), OverviewSite(id=a, name="A site", budget=None)]

        def personal_expenses(self, project_ids):
            assert project_ids == [a, b]
            row = {"issue_date": date(2026, 1, 2), "invoice_number": "X"}
            return {
                a: [{**row, "amount": Decimal("10")}, {**row, "invoice_number": "Y", "amount": Decimal("-25")}],
                b: [{**row, "amount": Decimal("7.25")}],
            }

    out = ListCompanyPersonalExpensesUseCase(Reader()).execute(uuid4())
    assert [(s["name"], s["total"], s["count"]) for s in out.sites] == [
        ("A site", Decimal("0"), 2),
        ("b site", Decimal("7.25"), 1),
    ]
    assert out.total == Decimal("7.25") and out.count == 3
