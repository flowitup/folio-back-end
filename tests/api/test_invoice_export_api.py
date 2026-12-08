"""API smoke tests for GET /api/v1/projects/<id>/invoices-export.

Mirrors tests/api/test_labor_export_endpoint.py fixture style.

Covers:
- 401 — no auth token
- 422 — missing format param
- 422 — invalid format value
- 422 — range exceeds 24 months
- 422 — from > to
- 404 — unknown project
- 200 xlsx smoke — magic bytes PK, content-type, Content-Disposition
- 200 pdf smoke — magic bytes %PDF-, content-type
- type filter in filename — ?type=labor → filename has '-labor'
- multi-invoice xlsx + pdf smoke (MED-7)
"""

from __future__ import annotations

import datetime
from io import BytesIO
from uuid import uuid4

import pytest

from app.infrastructure.database.models import (
    InvoiceModel,
    ProjectModel,
    UserModel,
)
from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy
from tests.auth_login_helper import mint_access_token


# ---------------------------------------------------------------------------
# App fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def inv_export_app():
    """Flask app with in-memory DB + full invoice + export container for route tests."""
    from app import create_app, db
    from app.infrastructure.adapters.flask_session import FlaskSessionManager
    from app.infrastructure.adapters.jwt_issuer import JWTTokenIssuer
    from app.infrastructure.adapters.sqlalchemy_invoice import SQLAlchemyInvoiceRepository
    from app.infrastructure.adapters.sqlalchemy_project import SQLAlchemyProjectRepository
    from app.infrastructure.adapters.sqlalchemy_user import SQLAlchemyUserRepository
    from config import TestingConfig
    from wiring import configure_container

    class InvExportTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(InvExportTestConfig)

    with test_app.app_context():
        db.create_all()

        user_repo = SQLAlchemyUserRepository(db.session)
        project_repo = SQLAlchemyProjectRepository(db.session)
        invoice_repo = SQLAlchemyInvoiceRepository(db.session)

        # Permissions

        # Role with project:read only — *:* omitted so require_permission("project:read") is exercised

        # Role without project:read

        db.session.flush()

        # Admin user
        admin_user = UserModel(email="invexportadmin@test.com", is_active=True)
        db.session.add(admin_user)
        db.session.flush()

        # Unprivileged user
        noperm_user = UserModel(email="invexportnoperm@test.com", is_active=True)
        db.session.add(noperm_user)
        db.session.flush()

        # Project
        project = ProjectModel(
            name="Invoice Export Test Project",
            owner_id=admin_user.id,
            company_id=company_for_projects(db.session, admin_user.id),
        )
        db.session.add(project)
        db.session.commit()

        configure_container(
            user_repository=user_repo,
            project_repository=project_repo,
            token_issuer=JWTTokenIssuer(),
            session_manager=FlaskSessionManager(),
            invoice_repository=invoice_repo,
        )

        test_app._test_admin_email = "invexportadmin@test.com"
        test_app._test_admin_password = "Admin1234!"
        test_app._test_project_id = str(project.id)

        # Permissions come from the company role + project assignment (see the
        # helper). This suite books released_funds rows, which need
        # project:view_budget — a company admin capability — so the fixture's
        # admin is seeded as one rather than taking the helper's default
        # "project owner becomes manager".
        seed_company_tenancy(test_app, roles={admin_user.id: "admin"})

        yield test_app

        db.session.remove()
        db.drop_all()


@pytest.fixture
def inv_export_client(inv_export_app):
    return inv_export_app.test_client()


def _login(client, email: str, password: str) -> str:
    return mint_access_token(client, email)


@pytest.fixture
def admin_token(inv_export_client, inv_export_app):
    return _login(inv_export_client, inv_export_app._test_admin_email, inv_export_app._test_admin_password)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _export_url(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/invoices-export"


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_unauth_returns_401(inv_export_client, inv_export_app):
    """No Authorization header → 401."""
    url = _export_url(inv_export_app._test_project_id)
    resp = inv_export_client.get(
        url,
        query_string={"from": "2026-01", "to": "2026-01", "format": "xlsx"},
    )
    assert resp.status_code == 401


def test_locale_renders_french_labels_and_rejects_unknown_locales(inv_export_client, inv_export_app, admin_token):
    """?locale=fr localises the file; a locale outside en/fr/vi is a 422."""
    import openpyxl

    url = _export_url(inv_export_app._test_project_id)
    base = {"from": "2026-01", "to": "2026-01", "format": "xlsx"}
    resp = inv_export_client.get(url, query_string={**base, "locale": "fr"}, headers=_auth(admin_token))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert openpyxl.load_workbook(BytesIO(resp.data)).sheetnames[0] == "Synthèse"

    bad = inv_export_client.get(url, query_string={**base, "locale": "de"}, headers=_auth(admin_token))
    assert bad.status_code == 422


def test_missing_format_returns_422(inv_export_client, inv_export_app, admin_token):
    """Missing 'format' param → 422 validation_error."""
    url = _export_url(inv_export_app._test_project_id)
    resp = inv_export_client.get(
        url,
        query_string={"from": "2026-01", "to": "2026-01"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 422
    assert resp.get_json()["error"] == "validation_error"


def test_invalid_format_returns_422(inv_export_client, inv_export_app, admin_token):
    """format=csv → 422 validation_error."""
    url = _export_url(inv_export_app._test_project_id)
    resp = inv_export_client.get(
        url,
        query_string={"from": "2026-01", "to": "2026-01", "format": "csv"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 422
    data = resp.get_json()
    assert data["error"] == "validation_error"


def test_range_too_large_returns_422(inv_export_client, inv_export_app, admin_token):
    """25-month range (from=2024-01, to=2026-02) → 422."""
    url = _export_url(inv_export_app._test_project_id)
    resp = inv_export_client.get(
        url,
        query_string={"from": "2024-01", "to": "2026-02", "format": "xlsx"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 422
    assert resp.get_json()["error"] == "validation_error"


def test_from_after_to_returns_422(inv_export_client, inv_export_app, admin_token):
    """from > to → 422 validation_error."""
    url = _export_url(inv_export_app._test_project_id)
    resp = inv_export_client.get(
        url,
        query_string={"from": "2026-06", "to": "2026-01", "format": "xlsx"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 422
    assert resp.get_json()["error"] == "validation_error"
    # A range rule has no field: its reason stands alone, without "value: Value error, ".
    assert resp.get_json()["message"] == "from must be <= to"


def test_unknown_project_returns_404(inv_export_client, inv_export_app, admin_token):
    """Non-existent project UUID → 404: existence is resolved before permissions."""
    url = _export_url(str(uuid4()))
    resp = inv_export_client.get(
        url,
        query_string={"from": "2026-01", "to": "2026-01", "format": "xlsx"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 404
    data = resp.get_json()
    assert data["error"] in ("NotFound", "project_not_found")


def test_project_of_another_company_returns_403(inv_export_client, inv_export_app, admin_token):
    """An existing project the caller may not read → 403 (not 404)."""
    from tests.foreign_project_helper import create_foreign_project

    url = _export_url(create_foreign_project(inv_export_app))
    resp = inv_export_client.get(
        url,
        query_string={"from": "2026-01", "to": "2026-01", "format": "xlsx"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 403
    assert resp.get_json()["error"] == "Forbidden"


def test_xlsx_smoke(inv_export_client, inv_export_app, admin_token):
    """200 xlsx: PK magic bytes, correct content-type, attachment Content-Disposition."""
    url = _export_url(inv_export_app._test_project_id)
    resp = inv_export_client.get(
        url,
        query_string={"from": "2026-01", "to": "2026-01", "format": "xlsx"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.content_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert resp.data[:4] == b"PK\x03\x04", "Expected xlsx ZIP magic bytes"

    cd = resp.headers.get("Content-Disposition", "")
    assert "attachment" in cd
    assert "invoices-" in cd
    assert ".xlsx" in cd


def test_pdf_smoke(inv_export_client, inv_export_app, admin_token):
    """200 pdf: %PDF- magic bytes, correct content-type."""
    url = _export_url(inv_export_app._test_project_id)
    resp = inv_export_client.get(
        url,
        query_string={"from": "2026-01", "to": "2026-01", "format": "pdf"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.content_type == "application/pdf"
    assert resp.data[:5] == b"%PDF-", "Expected PDF magic bytes"


def test_type_filter_in_filename(inv_export_client, inv_export_app, admin_token):
    """?type=labor → Content-Disposition filename contains '-labor'."""
    url = _export_url(inv_export_app._test_project_id)
    resp = inv_export_client.get(
        url,
        query_string={"from": "2026-01", "to": "2026-01", "format": "xlsx", "type": "labor"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    cd = resp.headers.get("Content-Disposition", "")
    assert "-labor" in cd, f"Expected '-labor' suffix in Content-Disposition; got: {cd}"
    assert ".xlsx" in cd


# ---------------------------------------------------------------------------
# MED-7 — multi-invoice xlsx + pdf integration smoke
# ---------------------------------------------------------------------------


def test_multi_invoice_xlsx_and_pdf_smoke(inv_export_client, inv_export_app, admin_token):
    """Seed 3 invoices (2 client + 1 labor), export xlsx and pdf, validate content.

    xlsx assertions:
    - 200, xlsx content-type, PK magic bytes
    - openpyxl opens successfully
    - Sheet names include Summary, Released Funds invoices, Labor invoices
    - "Materials & Services invoices" sheet absent (no materials & services invoices seeded)
    - Summary sheet contains TOTAL EXPENSES label

    pdf assertions:
    - 200, pdf content-type, %PDF- magic bytes
    - At least 4 /Type /Page markers (1 summary + 3 invoices)
    """
    import openpyxl

    from app import db

    project_id_str = inv_export_app._test_project_id

    # --- Seed 3 invoices directly via ORM ---
    with inv_export_app.app_context():
        import uuid

        project_uuid = uuid.UUID(project_id_str)
        items_payload = [{"description": "Service", "quantity": 1.0, "unit_price": 100.0}]

        inv1 = InvoiceModel(
            id=uuid4(),
            project_id=project_uuid,
            invoice_number="MULTI-C001",
            type="released_funds",
            issue_date=datetime.date(2026, 3, 1),
            recipient_name="Client Alpha",
            items=items_payload,
        )
        inv2 = InvoiceModel(
            id=uuid4(),
            project_id=project_uuid,
            invoice_number="MULTI-C002",
            type="released_funds",
            issue_date=datetime.date(2026, 3, 15),
            recipient_name="Client Beta",
            items=items_payload,
        )
        inv3 = InvoiceModel(
            id=uuid4(),
            project_id=project_uuid,
            invoice_number="MULTI-L001",
            type="labor",
            issue_date=datetime.date(2026, 3, 20),
            recipient_name="Labor Gamma",
            items=items_payload,
        )
        db.session.add_all([inv1, inv2, inv3])
        db.session.commit()

    url = _export_url(project_id_str)

    # --- xlsx ---
    resp_xlsx = inv_export_client.get(
        url,
        query_string={"from": "2026-03", "to": "2026-03", "format": "xlsx"},
        headers=_auth(admin_token),
    )
    assert resp_xlsx.status_code == 200, resp_xlsx.get_data(as_text=True)
    assert resp_xlsx.content_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert resp_xlsx.data[:4] == b"PK\x03\x04", "Expected xlsx ZIP magic bytes"

    wb = openpyxl.load_workbook(BytesIO(resp_xlsx.data), data_only=True)
    sheet_names = wb.sheetnames

    assert "Summary" in sheet_names, f"Missing 'Summary' sheet; got: {sheet_names}"
    assert "Released Funds invoices" in sheet_names, f"Missing 'Released Funds invoices' sheet; got: {sheet_names}"
    assert "Labor invoices" in sheet_names, f"Missing 'Labor invoices' sheet; got: {sheet_names}"
    assert (
        "Materials & Services invoices" not in sheet_names
    ), f"Unexpected 'Materials & Services invoices' sheet (none seeded); got: {sheet_names}"

    # Summary sheet must contain the TOTAL EXPENSES label somewhere
    ws_summary = wb["Summary"]
    all_summary_values = [ws_summary.cell(row=r, column=1).value for r in range(1, 30)]
    has_grand_total = any(v and "TOTAL EXPENSES" in str(v).upper() for v in all_summary_values)
    assert has_grand_total, f"TOTAL EXPENSES label not found in Summary col A: {all_summary_values}"

    # --- pdf ---
    resp_pdf = inv_export_client.get(
        url,
        query_string={"from": "2026-03", "to": "2026-03", "format": "pdf"},
        headers=_auth(admin_token),
    )
    assert resp_pdf.status_code == 200, resp_pdf.get_data(as_text=True)
    assert resp_pdf.content_type == "application/pdf"
    assert resp_pdf.data[:5] == b"%PDF-", "Expected PDF magic bytes"

    page_count = resp_pdf.data.count(b"/Type /Page")
    assert page_count >= 4, f"Expected >= 4 /Type /Page markers (1 summary + 3 invoices); got {page_count}"


def test_labor_pay_is_exported_in_its_payment_month(inv_export_client, inv_export_app, admin_token):
    """A labor payment issued in September for August pay is in the August export, as in the list."""
    import openpyxl

    from app import db

    with inv_export_app.app_context():
        import uuid

        db.session.add(
            InvoiceModel(
                id=uuid4(),
                project_id=uuid.UUID(inv_export_app._test_project_id),
                invoice_number="PAYMONTH-L001",
                type="labor",
                issue_date=datetime.date(2025, 9, 5),
                service_month=datetime.date(2025, 8, 1),
                recipient_name="August pay",
                items=[{"description": "Pay", "quantity": 1.0, "unit_price": 300.0}],
            )
        )
        db.session.commit()

    def _recipients(month: str) -> set:
        resp = inv_export_client.get(
            _export_url(inv_export_app._test_project_id),
            query_string={"from": month, "to": month, "format": "xlsx"},
            headers=_auth(admin_token),
        )
        assert resp.status_code == 200, resp.get_data(as_text=True)
        wb = openpyxl.load_workbook(BytesIO(resp.data))
        return {c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row}

    assert "August pay" in _recipients("2025-08")
    assert "August pay" not in _recipients("2025-09")


def test_purse_and_refund_columns_read_the_company_s_payment_methods(inv_export_client, inv_export_app, admin_token):
    """S3-BE-7 (B9): "Quỹ" comes from the company's purse methods, as in the Chi phí list."""
    import openpyxl

    from app import db
    from app.infrastructure.database.models.payment_method import PaymentMethodModel

    with inv_export_app.app_context():
        import uuid

        project = db.session.get(ProjectModel, uuid.UUID(inv_export_app._test_project_id))
        now = datetime.datetime(2026, 11, 1, tzinfo=datetime.timezone.utc)
        company_pm = PaymentMethodModel(
            id=uuid4(),
            company_id=project.company_id,
            label="Carte société",
            is_company_payment=True,
            created_at=now,
            updated_at=now,
        )
        personal_pm = PaymentMethodModel(
            id=uuid4(),
            company_id=project.company_id,
            label="Carte perso",
            is_personal_payment=True,
            created_at=now,
            updated_at=now,
        )
        db.session.add_all([company_pm, personal_pm])
        db.session.flush()
        items = [{"description": "Achat", "quantity": 1.0, "unit_price": 50.0}]
        db.session.add_all(
            [
                InvoiceModel(
                    id=uuid4(),
                    project_id=project.id,
                    invoice_number="PURSE-CO",
                    type="materials_services",
                    issue_date=datetime.date(2026, 11, 3),
                    recipient_name="Fournisseur société",
                    items=items,
                    payment_method_id=company_pm.id,
                    refundable_status="refund_pending",
                ),
                InvoiceModel(
                    id=uuid4(),
                    project_id=project.id,
                    invoice_number="PURSE-PE",
                    type="materials_services",
                    issue_date=datetime.date(2026, 11, 4),
                    recipient_name="Fournisseur perso",
                    items=items,
                    payment_method_id=personal_pm.id,
                    refundable_status="refundable",
                ),
            ]
        )
        db.session.commit()

    resp = inv_export_client.get(
        _export_url(inv_export_app._test_project_id),
        query_string={"from": "2026-11", "to": "2026-11", "format": "xlsx", "locale": "vi"},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    rows = {r[0]: r for r in openpyxl.load_workbook(BytesIO(resp.data)).worksheets[0].iter_rows(values_only=True)}
    assert rows["PURSE-CO"][-4:] == (None, None, "Quỹ công ty", "Chờ ngân hàng hoàn")
    assert rows["PURSE-PE"][-4:] == (None, None, "Quỹ cá nhân", "Chờ công ty hoàn; Chờ ngân hàng hoàn")
