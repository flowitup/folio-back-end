"""API tests for the company's default payment method for wages (S3-BE-2, po.md §2.2).

"Mặc định khi trả lương": one active method per company, set and cleared on PUT /companies/<id>
by whoever edits payment methods today (company admin); GET .../payment-methods marks it with
``is_default``; an archived or deleted method cannot be the default, and archiving or deleting
the default clears it. The server never applies it to a payment: it only preselects on clients.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.infrastructure.database.models import ProjectModel, UserModel
from app.infrastructure.database.models.payment_method import PaymentMethodModel
from tests.auth_login_helper import mint_access_token
from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy


@pytest.fixture(scope="module")
def pm_app():
    from app import create_app, db
    from config import TestingConfig

    class DefaultMethodTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(DefaultMethodTestConfig)
    with test_app.app_context():
        db.create_all()
        admin = UserModel(email="dm_admin@test.com", is_active=True, display_name="Admin An")
        manager = UserModel(email="dm_manager@test.com", is_active=True, display_name="Bob")
        db.session.add_all([admin, manager])
        db.session.flush()
        company_id = company_for_projects(db.session, admin.id)
        db.session.add(ProjectModel(name="DM seed", owner_id=admin.id, company_id=company_id))
        db.session.commit()
        test_app._company_id = company_id
        roles = {admin.id: "admin", manager.id: "manager"}
    seed_company_tenancy(test_app, roles=roles)
    yield test_app
    with test_app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture(scope="module")
def client(pm_app):
    return pm_app.test_client()


@pytest.fixture(scope="module")
def admin_h(client):
    return {"Authorization": f"Bearer {mint_access_token(client, 'dm_admin@test.com')}"}


@pytest.fixture(scope="module")
def manager_h(client):
    return {"Authorization": f"Bearer {mint_access_token(client, 'dm_manager@test.com')}"}


def test_the_company_default_payment_method_for_wages(pm_app, client, admin_h, manager_h):
    from app import db

    company = pm_app._company_id
    with pm_app.app_context():
        a = PaymentMethodModel(company_id=company, label=f"Default {uuid4().hex[:4]}", is_active=True)
        b = PaymentMethodModel(company_id=company, label=f"Other {uuid4().hex[:4]}", is_active=True)
        archived = PaymentMethodModel(company_id=company, label=f"Arch {uuid4().hex[:4]}", is_active=False)
        db.session.add_all([a, b, archived])
        db.session.commit()
        a_id, b_id, arch_id = str(a.id), str(b.id), str(archived.id)

    def put(value):
        return client.put(f"/api/v1/companies/{company}", json={"default_payment_method_id": value}, headers=admin_h)

    def defaults():
        items = client.get(f"/api/v1/companies/{company}/payment-methods", headers=admin_h).get_json()["items"]
        return [i["id"] for i in items if i["is_default"]]

    resp = put(a_id)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["default_payment_method_id"] == a_id
    assert defaults() == [a_id]
    assert put(arch_id).status_code == 400  # an archived method cannot be the default
    assert put(str(uuid4())).status_code == 400  # unknown / another company's
    assert defaults() == [a_id]  # a refused write changes nothing
    # Only who edits payment methods today (company admin) may set it.
    assert (
        client.put(f"/api/v1/companies/{company}", json={"default_payment_method_id": b_id}, headers=manager_h)
    ).status_code == 403
    # Archiving the default clears it; another method's archive does not.
    assert (
        client.patch(
            f"/api/v1/companies/{company}/payment-methods/{b_id}", json={"is_active": False}, headers=admin_h
        ).status_code
        == 200
    )
    assert defaults() == [a_id]
    assert (
        client.patch(
            f"/api/v1/companies/{company}/payment-methods/{a_id}", json={"is_active": False}, headers=admin_h
        ).status_code
        == 200
    )
    assert defaults() == []
    with pm_app.app_context():
        from app.infrastructure.database.models.company import CompanyModel

        assert db.session.get(CompanyModel, company).default_payment_method_id is None
    # An explicit null clears; an absent key leaves it unchanged.
    with pm_app.app_context():
        c = PaymentMethodModel(company_id=company, label=f"Third {uuid4().hex[:4]}", is_active=True)
        db.session.add(c)
        db.session.commit()
        c_id = str(c.id)
    assert put(c_id).status_code == 200
    assert client.put(f"/api/v1/companies/{company}", json={"legal_name": "QA Co"}, headers=admin_h).status_code == 200
    assert defaults() == [c_id]
    assert put(None).status_code == 200
    assert defaults() == []
    # Deleting (soft) the default clears it too.
    assert put(c_id).status_code == 200
    assert client.delete(f"/api/v1/companies/{company}/payment-methods/{c_id}", headers=admin_h).status_code == 204
    assert defaults() == []
