"""GET /projects/<id>/billing-documents: each item's ``payment_due_date``, and
``not_yet_invoiced`` = {accepted_total, invoiced_total, amount} for a company admin only
(S3-BE-11 wave 2; tl-review-wave1 choice 4; design gate C4)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.domain.time import business_today


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def receivables_site(invitation_app):
    """A site of the admin's company, owned by the company member (so he can read it)."""
    from app import db
    from app.infrastructure.database.models import ProjectModel, UserModel

    with invitation_app.app_context():
        member = db.session.query(UserModel).filter_by(email=invitation_app._test_member_email).one()
        site = ProjectModel(
            id=uuid4(),
            name="Receivables site",
            owner_id=member.id,
            company_id=UUID(invitation_app._test_company_id),
            created_at=datetime.now(timezone.utc),
        )
        db.session.add(site)
        db.session.commit()
        return str(site.id)


def _create(client, token, company_id, site_id, kind, price, **extra):
    body = {
        "kind": kind,
        "recipient_name": "Client",
        "company_id": company_id,
        "project_id": site_id,
        "items": [{"description": "Works", "quantity": "1", "unit_price": price, "vat_rate": "20"}],
        **extra,
    }
    resp = client.post("/api/v1/billing-documents", json=body, headers=_auth(token))
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()["id"]


def _status(client, token, doc_id, status):
    resp = client.patch(f"/api/v1/billing-documents/{doc_id}/status", json={"new_status": status}, headers=_auth(token))
    assert resp.status_code == 200, resp.get_data(as_text=True)


def test_admin_reads_q3_and_due_dates_member_gets_no_q3(
    inv_client, admin_token, member_token, invitation_app, receivables_site
):
    company_id = invitation_app._test_company_id
    url = f"/api/v1/projects/{receivables_site}/billing-documents"

    # No accepted devis yet: the key is there for the admin, null.
    first = inv_client.get(url, headers=_auth(admin_token))
    assert first.status_code == 200, first.get_data(as_text=True)
    assert "not_yet_invoiced" in first.get_json() and first.get_json()["not_yet_invoiced"] is None
    assert first.get_json()["summary"]["accepted_quotes"] == {"count": 0, "total": 0.0}

    devis = _create(inv_client, admin_token, company_id, receivables_site, "devis", "1000")
    _status(inv_client, admin_token, devis, "sent")
    _status(inv_client, admin_token, devis, "accepted")
    _create(inv_client, admin_token, company_id, receivables_site, "devis", "50")  # draft: not accepted
    due = (business_today() + timedelta(days=30)).isoformat()
    facture = _create(inv_client, admin_token, company_id, receivables_site, "facture", "300", payment_due_date=due)

    days = {business_today().isoformat()}
    as_admin = inv_client.get(url, headers=_auth(admin_token)).get_json()
    days.add(business_today().isoformat())  # a read across midnight in Paris
    # 1 200,00 € − 360,00 € = 840,00 € (TTC, 20 % VAT); the draft devis counts for nothing.
    assert as_admin["not_yet_invoiced"] == {"accepted_total": 1200.0, "invoiced_total": 360.0, "amount": 840.0}
    items = {d["id"]: d for d in as_admin["billing_documents"]}
    assert items[facture]["payment_due_date"] == due
    assert items[devis]["payment_due_date"] is None
    # A draft facture and a devis are never overdue (rule B12); the key is on every item.
    assert items[facture]["overdue_days"] is None and items[devis]["overdue_days"] is None
    # Design gate C5: the documents by step; the draft devis is no step, the draft facture is "draft".
    summary = as_admin["summary"]
    # The business day the steps and overdue_days are read on (TL 23:39Z), ISO like the wages answer.
    assert summary["as_of"] in days
    assert summary["accepted_quotes"] == {"count": 1, "total": 1200.0}
    assert summary["draft"] == {"count": 1, "total": 360.0}
    assert summary["sent_not_due"] == summary["overdue"] == {"count": 0, "total": 0.0}

    as_member = inv_client.get(url, headers=_auth(member_token))
    assert as_member.status_code == 200, as_member.get_data(as_text=True)
    assert "not_yet_invoiced" not in as_member.get_json() and "summary" not in as_member.get_json()
    assert as_member.get_json()["billing_documents"] == []


def test_the_answer_is_the_openapi_model(inv_client, admin_token, member_token, receivables_site):
    from app.api.v1.billing.schemas import ProjectBillingDocumentListResponse

    url = f"/api/v1/projects/{receivables_site}/billing-documents"
    for token in (admin_token, member_token):
        body = inv_client.get(url, headers=_auth(token)).get_json()
        ProjectBillingDocumentListResponse.model_validate(body)
        assert set(body) <= set(ProjectBillingDocumentListResponse.model_fields)


def test_the_list_answer_is_in_the_openapi_document(inv_client):
    spec = inv_client.get("/openapi.json")
    if spec.status_code != 200:
        pytest.skip("docs not exposed in this config")
    doc = spec.get_json()
    op = doc["paths"]["/api/v1/projects/{project_id}/billing-documents"]["get"]
    ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.endswith("/ProjectBillingDocumentListResponse")
    components = doc["components"]["schemas"]
    assert set(components["NotYetInvoicedSchema"]["properties"]) == {"accepted_total", "invoiced_total", "amount"}
    assert set(components["ProjectBillingDocumentsSummarySchema"]["properties"]) == {
        "accepted_quotes",
        "draft",
        "sent_not_due",
        "overdue",
        "paid",
        "cancelled",
        "as_of",
    }
    assert {"payment_due_date", "overdue_days"} <= set(components["ProjectBillingDocumentItemSchema"]["properties"])
