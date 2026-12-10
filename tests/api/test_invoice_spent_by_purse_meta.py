"""API tests for ``spent_by_purse_and_type`` in the invoice-list meta (S3-BE-11, wave 2).

One site, three payment methods (company-flagged, personal-flagged, flagged neither):

| Invoice | Type | Paid with | Refund | Purse |
|---|---|---|---|---|
| L-1 1 000 | labor | company | | company |
| M-1 300 | materials_services | company | | company |
| M-2 200 | materials_services | personal | | personal |
| M-3 50 | materials_services | personal | refunded by the company | company |
| M-4 40 | materials_services | personal | refunded by the bank | personal |
| O-1 30 | others | none | | no purse |
| M-5 20 | materials_services | flagged neither | | no purse |
| R-1 −25 | return (credit note, linked to nothing) | company | | company, nets materials |
| R-2 −10 | return applied to L-1 | company | | company, nets labor |
| F-1 5 000 | released_funds | company | | not spend |
| F-2 40 | released_funds, the bank's refund of M-4 | none | | not spend (personal purse) |
| F-3 300 | released_funds, cash advance | company | | not spend |

Expected: company 1 315,00 · 3 expenses (labor 990 · 1 net of R-2, materials 325 · 2 net of
R-1; a credit note is no expense of its own: credit_notes −35 · 2); personal 240,00 · 2; no
purse 50,00 · 2 (others 30 · 1, materials 20 · 1). The purse totals equal
``company_spent_total``, ``personal_spent_total`` and ``spent_unassigned``, and add up to
``spent_invoiced`` of ``GET /projects/<id>`` (1 605,00).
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


def _invoice(
    project_id,
    number,
    kind,
    amount,
    method=None,
    status=None,
    refunded_by=None,
    applied_to=None,
    id_=None,
    refunds=None,
    cash_advance=False,
):
    from app.infrastructure.database.models.invoice import InvoiceModel

    return InvoiceModel(
        id=id_ or uuid4(),
        applied_to_invoice_id=applied_to,
        refunds_invoice_id=refunds,
        is_cash_advance=cash_advance,
        project_id=project_id,
        invoice_number=number,
        type=kind,
        issue_date=date(2026, 11, 15),
        recipient_name="Supplier",
        items=[{"description": number, "quantity": "1", "unit_price": amount}],
        payment_method_id=method,
        refundable_status=status,
        refunded_by=refunded_by,
    )


@pytest.fixture(scope="module")
def purse_app():
    from app import create_app, db
    from app.infrastructure.database.models.payment_method import PaymentMethodModel
    from config import TestingConfig

    class PurseTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(PurseTestConfig)
    with test_app.app_context():
        db.create_all()
        admin = UserModel(email="sp_admin@test.com", is_active=True, display_name="Admin")
        member = UserModel(email="sp_member@test.com", is_active=True)
        db.session.add_all([admin, member])
        db.session.flush()
        company_id = company_for_projects(db.session, admin.id)
        site = ProjectModel(name="Site", owner_id=admin.id, company_id=company_id, budget=Decimal("10000"))
        db.session.add(site)
        db.session.flush()
        now = datetime.now(timezone.utc)

        def method(label, **flags):
            m = PaymentMethodModel(
                id=uuid4(),
                company_id=company_id,
                label=label,
                is_builtin=False,
                is_active=True,
                created_by=admin.id,
                created_at=now,
                updated_at=now,
                **flags,
            )
            db.session.add(m)
            return m.id

        company_pm = method("Công ty", is_company_payment=True)
        personal_pm = method("Cá nhân", is_personal_payment=True)
        cash_pm = method("Tiền mặt")
        db.session.flush()
        labor_id = uuid4()
        bank_refunded_id = uuid4()
        db.session.add_all(
            [
                _invoice(site.id, "L-1", "labor", "1000", company_pm, id_=labor_id),
                _invoice(site.id, "M-1", "materials_services", "300", company_pm),
                _invoice(site.id, "M-2", "materials_services", "200", personal_pm),
                _invoice(site.id, "M-3", "materials_services", "50", personal_pm, "refunded", "company"),
                _invoice(
                    site.id, "M-4", "materials_services", "40", personal_pm, "refunded", "bank", id_=bank_refunded_id
                ),
                _invoice(site.id, "O-1", "others", "30"),
                _invoice(site.id, "M-5", "materials_services", "20", cash_pm),
                _invoice(site.id, "R-1", "return", "-25", company_pm),
                _invoice(site.id, "R-2", "return", "-10", company_pm, applied_to=labor_id),
                _invoice(site.id, "F-1", "released_funds", "5000", company_pm),
                # Gate C6: the bank's refund of M-4 (personal purse) and a cash advance.
                _invoice(site.id, "F-2", "released_funds", "40", refunds=bank_refunded_id),
                _invoice(site.id, "F-3", "released_funds", "300", company_pm, cash_advance=True),
            ]
        )
        db.session.execute(
            text("INSERT INTO user_projects (user_id, project_id, assigned_at) VALUES (:uid, :pid, :at)"),
            {"uid": str(member.id), "pid": str(site.id), "at": now},
        )
        db.session.commit()
        test_app._site_id = str(site.id)
        test_app._company_id = str(company_id)
        roles = {admin.id: "admin", member.id: "member"}

    seed_company_tenancy(test_app, roles=roles)
    yield test_app


def _get(app, email, path):
    client = app.test_client()
    headers = {"Authorization": f"Bearer {mint_access_token(client, email)}"}
    resp = client.get(path, headers=headers)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()


def _cell(total, count):
    return {"total": total, "count": count}


def test_spend_by_purse_and_type_in_the_list_meta(purse_app):
    meta = _get(purse_app, "sp_admin@test.com", f"/api/v1/projects/{purse_app._site_id}/invoices")
    spent = meta["spent_by_purse_and_type"]
    assert set(spent) == {"company", "personal", "unassigned"}
    assert spent["company"] == {
        "total": 1315.0,
        "count": 3,
        "by_type": {
            "labor": _cell(990.0, 1),
            "materials_services": _cell(325.0, 2),
            "others": _cell(0.0, 0),
        },
        "credit_notes": _cell(-35.0, 2),
    }
    assert spent["personal"] == {
        "total": 240.0,
        "count": 2,
        "by_type": {
            "labor": _cell(0.0, 0),
            "materials_services": _cell(240.0, 2),
            "others": _cell(0.0, 0),
        },
        "credit_notes": _cell(0.0, 0),
    }
    assert spent["unassigned"]["total"] == 50.0 and spent["unassigned"]["count"] == 2
    assert spent["unassigned"]["by_type"]["others"] == _cell(30.0, 1)
    assert spent["unassigned"]["by_type"]["materials_services"] == _cell(20.0, 1)


def test_purse_totals_equal_the_figures_other_fields_give(purse_app):
    site_id = purse_app._site_id
    meta = _get(purse_app, "sp_admin@test.com", f"/api/v1/projects/{site_id}/invoices")
    project = _get(purse_app, "sp_admin@test.com", f"/api/v1/projects/{site_id}")
    project = project.get("project", project)
    spent = meta["spent_by_purse_and_type"]
    assert spent["company"]["total"] == meta["company_spent_total"] == project["spent_by_credits"]
    assert spent["personal"]["total"] == meta["personal_spent_total"] == project["spent_personal"]
    assert spent["unassigned"]["total"] == project["spent_unassigned"]
    cents = sum(round(spent[p]["total"] * 100) for p in spent)
    assert cents == round(project["spent_invoiced"] * 100) == 160500
    for purse in spent.values():
        assert sum(round(c["total"] * 100) for c in purse["by_type"].values()) == round(purse["total"] * 100)
        assert sum(c["count"] for c in purse["by_type"].values()) == purse["count"]


def test_a_restricted_member_gets_zeros(purse_app):
    meta = _get(purse_app, "sp_member@test.com", f"/api/v1/projects/{purse_app._site_id}/invoices")
    assert meta["restricted"] is True
    spent = meta["spent_by_purse_and_type"]
    assert all(spent[p]["total"] == 0.0 and spent[p]["count"] == 0 for p in ("company", "personal", "unassigned"))


def test_the_serializer_floors_the_purse_and_keeps_credit_notes_apart():
    from decimal import Decimal as D

    from app.api.v1.invoices.purse_spend_fields import spent_by_purse_and_type_meta

    zero = (D("0"), 0)
    out = spent_by_purse_and_type_meta(
        {
            # Vitry's "Không thuộc quỹ nào · 6 khoản 1 861,20 €" (sprint-3 po §17.4, §17.8).
            "unassigned": {
                "by_type": {"labor": zero, "materials_services": (D("1861.20"), 6), "others": zero},
                "credit_notes": (D("-94.80"), 1),
            },
            # A purse with only a credit note: total 0.00, no expense, the cell stays negative.
            "personal": {
                "by_type": {"labor": zero, "materials_services": (D("-10.00"), 0), "others": zero},
                "credit_notes": (D("-10.00"), 1),
            },
        }
    )
    assert out["unassigned"]["total"] == 1861.2 and out["unassigned"]["count"] == 6
    assert out["unassigned"]["credit_notes"] == _cell(-94.8, 1)
    personal = out["personal"]
    assert personal["total"] == 0.0 and personal["count"] == 0
    assert personal["by_type"]["materials_services"] == _cell(-10.0, 0)
    assert personal["credit_notes"] == _cell(-10.0, 1)
    assert spent_by_purse_and_type_meta(None)["company"] == {
        "total": 0.0,
        "count": 0,
        "by_type": {"labor": _cell(0.0, 0), "materials_services": _cell(0.0, 0), "others": _cell(0.0, 0)},
        "credit_notes": _cell(0.0, 0),
    }


@pytest.mark.parametrize("email", ["sp_admin@test.com", "sp_member@test.com"])
def test_the_list_answer_is_the_documented_one(purse_app, email):
    from app.api.v1.invoices.schemas import InvoiceListResponse

    body = _get(purse_app, email, f"/api/v1/projects/{purse_app._site_id}/invoices")
    InvoiceListResponse.model_validate(body)
    assert set(body) == set(InvoiceListResponse.model_fields)


def test_the_list_answer_is_in_the_openapi_document(purse_app):
    spec = purse_app.test_client().get("/openapi.json")
    if spec.status_code != 200:
        pytest.skip("docs not exposed in this config")
    doc = spec.get_json()
    op = doc["paths"]["/api/v1/projects/{project_id}/invoices"]["get"]
    ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.endswith("/InvoiceListResponse")
    props = doc["components"]["schemas"]["InvoiceListResponse"]["properties"]
    assert "spent_by_purse_and_type" in props and "bank_credit_client_payments_unrefunded_total" in props
    assert "money_flow" in props and "MoneyFlowSchema" in doc["components"]["schemas"]
    flow_props = doc["components"]["schemas"]["MoneyFlowSchema"]["properties"]
    assert {"purse_in", "spent_by_type", "credit_notes", "cash_advanced_count"} <= set(flow_props)
    assert {"company_spent_with_cash", "as_of"} <= set(flow_props)
    assert "SpentByPurseAndTypeSchema" in doc["components"]["schemas"]


def test_the_money_flow_balances_on_the_fixture(purse_app):
    # Gate C6. In: F-1 5 000,00 "Giải ngân" → company; F-2 40,00 bank refund → personal; the
    # personal purse is 40 − 240 = −200,00 → "Tiền cá nhân bỏ thêm" 200,00; 5 240,00 vào quỹ.
    # 5 240,00 + 50,00 no purse = 1 605,00 đã chi + 300,00 cash advance + 3 385,00 left.
    from app.domain.time import business_today

    before = business_today().isoformat()
    meta = _get(purse_app, "sp_admin@test.com", f"/api/v1/projects/{purse_app._site_id}/invoices")
    flow = dict(meta["money_flow"])
    assert flow.pop("as_of") in {before, business_today().isoformat()}
    assert flow == {
        "inflows": [
            {"source": "releases", "purse": "company", "total": "5000.00", "count": 1},
            {"source": "bank_refunds", "purse": "personal", "total": "40.00", "count": 1},
            {"source": "personal_added", "purse": "personal", "total": "200.00", "count": None},
        ],
        "in_total": "5240.00",
        "unassigned": "50.00",
        "company_below_zero": "0.00",
        "spent": "1605.00",
        "cash_advanced": "300.00",
        "company_left": "3385.00",
        "personal_left": "0.00",
        "purses": {"company": "3385.00", "personal": "-200.00"},
        "balanced": True,
        # The diagram's node labels (TL ruling of 00:02Z, wave 4): "vào" of each purse, each
        # type across the three purses, the credit notes inside them, the cash advances counted.
        "purse_in": {"company": "5000.00", "personal": "240.00"},
        "spent_by_type": {
            "labor": {"total": "990.00", "count": 1},
            "materials_services": {"total": "585.00", "count": 5},
            "others": {"total": "30.00", "count": 1},
        },
        "credit_notes": {"total": "-35.00", "count": 2},
        "cash_advanced_count": 1,
        "company_spent_with_cash": "1615.00",
    }
    # The same releases as the meta's purse totals, the same cash advance.
    assert meta["funds_released_company_total"] == 5000.0 and meta["funds_released_personal_total"] == 40.0
    assert meta["company_cash_advanced_total"] == 300.0


def _c(value) -> int:
    return round(float(value) * 100)


def test_the_node_labels_are_the_sums_of_what_is_served_beside_them(purse_app):
    """Each new field equals the served figures it stands for, to the cent: ``purse_in`` the
    inflow rows of its purse (both = ``in_total``), ``spent_by_type`` the three purse cells of
    ``spent_by_purse_and_type`` (the three = ``spent``), ``credit_notes`` the three note cells."""
    meta = _get(purse_app, "sp_admin@test.com", f"/api/v1/projects/{purse_app._site_id}/invoices")
    flow, cells = meta["money_flow"], meta["spent_by_purse_and_type"]
    for purse in ("company", "personal"):
        rows = [row for row in flow["inflows"] if row["purse"] == purse]
        assert _c(flow["purse_in"][purse]) == sum(_c(row["total"]) for row in rows)
    assert sum(_c(v) for v in flow["purse_in"].values()) == _c(flow["in_total"])
    for kind, node in flow["spent_by_type"].items():
        assert _c(node["total"]) == sum(_c(cells[p]["by_type"][kind]["total"]) for p in cells)
        assert node["count"] == sum(cells[p]["by_type"][kind]["count"] for p in cells)
    assert sum(_c(node["total"]) for node in flow["spent_by_type"].values()) == _c(flow["spent"])
    assert _c(flow["credit_notes"]["total"]) == sum(_c(cells[p]["credit_notes"]["total"]) for p in cells)
    assert flow["credit_notes"]["count"] == sum(cells[p]["credit_notes"]["count"] for p in cells)
    # "Quỹ công ty … (gồm … tiền mặt ứng trước)": equals its two parts as served.
    assert _c(flow["company_spent_with_cash"]) == _c(meta["company_spent_total"]) + _c(flow["cash_advanced"])


def test_the_money_flow_day_is_the_paris_business_day_read_once(purse_app, monkeypatch):
    """One server day on the three blocks (PO W3-9 (4)): at 23:30Z on 8 December it is already
    the 9th in Paris, and the money flow says so, as the billing documents' summary does."""
    from datetime import datetime, timezone

    import app.api.v1.invoices.invoice_routes as routes
    from app.domain.time import business_today

    reads = []

    def at_2330z():
        reads.append(1)
        return business_today(datetime(2026, 12, 8, 23, 30, tzinfo=timezone.utc))

    monkeypatch.setattr(routes, "business_today", at_2330z)
    meta = _get(purse_app, "sp_admin@test.com", f"/api/v1/projects/{purse_app._site_id}/invoices")
    assert meta["money_flow"]["as_of"] == "2026-12-09"
    assert len(reads) == 1


def _vitry_cells(D):
    zero = (D("0"), 0)
    return {
        "company": {
            "by_type": {
                "labor": (D("62202.50"), 41),
                "materials_services": (D("25283.40"), 38),
                "others": (D("192.60"), 4),
            },
            "credit_notes": zero,
        },
        "personal": {
            "by_type": {"labor": (D("3600.00"), 1), "materials_services": (D("1584.60"), 3), "others": zero},
            "credit_notes": zero,
        },
        "unassigned": {
            "by_type": {"labor": zero, "materials_services": (D("1861.20"), 6), "others": zero},
            "credit_notes": (D("-94.80"), 1),
        },
    }


def test_golden_vitry_and_ivry_node_labels():
    """Golden, the live cells of :5100 on 2026-12-09 (owner, GET): Vitry reads 65 802,50 /
    28 729,20 / 192,60 (= 94 724,30 đã chi) with 1 note of 94,80 inside; Ivry (27 rue Marat)
    55 685,00 / 39 658,32 / 198,10 (= 95 541,42) with 1 note of 5,04 inside."""
    from decimal import Decimal as D

    from app.api.v1.invoices.purse_spend_fields import credit_notes_across_purses, spent_by_type_across_purses

    vitry = spent_by_type_across_purses(_vitry_cells(D))
    assert vitry == {
        "labor": (D("65802.50"), 42),
        "materials_services": (D("28729.20"), 47),
        "others": (D("192.60"), 4),
    }
    assert sum(total for total, _ in vitry.values()) == D("94724.30")
    assert credit_notes_across_purses(_vitry_cells(D)) == (D("-94.80"), 1)

    zero = (D("0"), 0)
    ivry_cells = {
        "company": {
            "by_type": {
                "labor": (D("52807.50"), 37),
                "materials_services": (D("34473.17"), 28),
                "others": (D("198.10"), 4),
            },
            "credit_notes": zero,
        },
        "personal": {
            "by_type": {"labor": (D("2877.50"), 3), "materials_services": (D("3367.63"), 4), "others": zero},
            "credit_notes": zero,
        },
        "unassigned": {
            "by_type": {"labor": zero, "materials_services": (D("1817.52"), 4), "others": zero},
            "credit_notes": (D("-5.04"), 1),
        },
    }
    ivry = spent_by_type_across_purses(ivry_cells)
    assert ivry == {
        "labor": (D("55685.00"), 40),
        "materials_services": (D("39658.32"), 36),
        "others": (D("198.10"), 4),
    }
    assert sum(total for total, _ in ivry.values()) == D("95541.42")
    assert credit_notes_across_purses(ivry_cells) == (D("-5.04"), 1)


def test_a_purse_floored_at_zero_keeps_its_negative_cell_in_its_type():
    """A purse whose cells add up to less than zero (only a credit note) is 0.00 in ``spent``,
    but its cell stays in its type: the types equal their cells, and then add up to less than
    ``spent`` by that cell. Nothing is floored twice and no cell is dropped."""
    from decimal import Decimal as D

    from app.api.v1.invoices.purse_spend_fields import (
        credit_notes_across_purses,
        purse_spend_totals,
        spent_by_type_across_purses,
    )

    zero = (D("0"), 0)
    cells = {
        "company": {
            "by_type": {"labor": (D("100.00"), 1), "materials_services": zero, "others": zero},
            "credit_notes": zero,
        },
        "personal": {
            "by_type": {"labor": zero, "materials_services": (D("-10.00"), 0), "others": zero},
            "credit_notes": (D("-10.00"), 1),
        },
    }
    types = spent_by_type_across_purses(cells)
    assert types["materials_services"] == (D("-10.00"), 0)
    assert sum(purse_spend_totals(cells).values()) == D("100.00")
    assert sum(total for total, _ in types.values()) == D("90.00")
    assert credit_notes_across_purses(cells) == (D("-10.00"), 1)
    assert spent_by_type_across_purses(None) == {
        kind: (D("0.00"), 0) for kind in ("labor", "materials_services", "others")
    }
    assert credit_notes_across_purses(None) == (D("0.00"), 0)


def test_the_money_flow_purses_are_the_company_overview_ones(purse_app):
    meta = _get(purse_app, "sp_admin@test.com", f"/api/v1/projects/{purse_app._site_id}/invoices")
    overview = _get(purse_app, "sp_admin@test.com", f"/api/v1/companies/{purse_app._company_id}/overview")
    (site,) = [row for row in overview["sites"] if row["id"] == purse_app._site_id]
    assert site["purses"] == meta["money_flow"]["purses"]


def test_no_money_flow_without_the_budget(purse_app):
    meta = _get(purse_app, "sp_member@test.com", f"/api/v1/projects/{purse_app._site_id}/invoices")
    assert meta["money_flow"] is None
