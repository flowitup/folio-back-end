"""S3-BE-6: bank credit rule A and the tick "Ngân hàng đã hoàn cho khách" (po.md §14).

Owner, card option A (2026-12-08): "Chưa giải ngân" = credit − manual releases − bank-refund
releases − client payments ticked "the bank refunded the client". A client payment (the
automatic release of a paid facture) without the tick is not deducted. Cash advances are not
releases. The purse figures (funds_released_total and its split) do not change.

The nine golden cases G1 to G9 of po.md §14.6, the row's life (amount change keeps the tick,
cancel or move drops it, paid again starts unticked), the rights (manage_invoices AND
view_budget, no new permission) and idempotence. Every figure is checked on the cent through
``GET /projects/<id>/invoices``: ``budget − bank_credit_drawn_total``.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.infrastructure.database.models import ProjectModel, UserModel
from app.infrastructure.database.models.company_member_grant import CompanyMemberGrantModel
from tests.auth_login_helper import mint_access_token
from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy

CENT = Decimal("0.01")


def eur(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT)


@pytest.fixture(scope="module")
def tick_app():
    from app import create_app, db
    from config import TestingConfig

    class TickTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(TickTestConfig)
    with test_app.app_context():
        db.create_all()
        admin = UserModel(email="tick_admin@test.com", is_active=True, display_name="Minh An")
        manager = UserModel(email="tick_manager@test.com", is_active=True, display_name="Bình")
        member = UserModel(email="tick_member@test.com", is_active=True)
        granted = UserModel(email="tick_granted@test.com", is_active=True, display_name="Chi")
        viewer = UserModel(email="tick_viewer@test.com", is_active=True)
        reader = UserModel(email="tick_reader@test.com", is_active=True, display_name="Dũng")
        db.session.add_all([admin, manager, member, granted, viewer, reader])
        db.session.flush()
        company_id = company_for_projects(db.session, admin.id)
        db.session.commit()
        test_app._company_id = str(company_id)
        test_app._admin_id = admin.id
        test_app._users = {
            "manager": manager.id,
            "member": member.id,
            "granted": granted.id,
            "viewer": viewer.id,
            "reader": reader.id,
        }
        roles = {
            admin.id: "admin",
            manager.id: "manager",
            member.id: "member",
            granted.id: "manager",
            viewer.id: "member",
            reader.id: "manager",
        }
    seed_company_tenancy(test_app, roles=roles)
    with test_app.app_context():
        now = datetime.now(timezone.utc)
        # D8 grants: a manager who also sees the budget (may tick); a member who sees the
        # budget but has no edit right (the figures only, read-only); a manager who sees the
        # budget but whose edit right is denied (every row and its tick, read-only).
        rules = [
            (test_app._users["granted"], "project:view_budget", "grant"),
            (test_app._users["viewer"], "project:view_budget", "grant"),
            (test_app._users["reader"], "project:view_budget", "grant"),
            (test_app._users["reader"], "project:manage_invoices", "deny"),
        ]
        for uid, permission, effect in rules:
            db.session.add(
                CompanyMemberGrantModel(
                    id=uuid4(),
                    company_id=UUID(test_app._company_id),
                    user_id=uid,
                    permission=permission,
                    effect=effect,
                    project_id=None,
                    granted_by_user_id=test_app._admin_id,
                    granted_at=now,
                )
            )
        db.session.commit()
    yield test_app
    with test_app.app_context():
        db.session.remove()
        db.drop_all()


class Session:
    def __init__(self, app, email: str) -> None:
        self.client = app.test_client()
        self.headers = {"Authorization": f"Bearer {mint_access_token(self.client, email)}"}

    def call(self, method: str, url: str, body=None, expect: int = 200):
        resp = self.client.open(url, method=method, json=body, headers=self.headers)
        assert resp.status_code == expect, f"{method} {url} -> {resp.status_code}: {resp.get_data(as_text=True)}"
        return resp.get_json()


@pytest.fixture(scope="module")
def admin(tick_app):
    return Session(tick_app, "tick_admin@test.com")


@pytest.fixture(scope="module")
def as_user(tick_app):
    sessions: dict[str, Session] = {}

    def _get(name: str) -> Session:
        if name not in sessions:
            sessions[name] = Session(tick_app, f"tick_{name}@test.com")
        return sessions[name]

    return _get


def _project(app, budget: str, name: str = "Tick site") -> str:
    """A project of the shared company with every test user assigned to it."""
    from app import db

    with app.app_context():
        project = ProjectModel(name=name, owner_id=app._admin_id, company_id=UUID(app._company_id), budget=budget)
        db.session.add(project)
        db.session.flush()
        for uid in [app._admin_id, *app._users.values()]:
            db.session.execute(
                text("INSERT INTO user_projects (user_id, project_id, assigned_at) VALUES (:uid, :pid, :at)"),
                {"uid": str(uid), "pid": str(project.id), "at": datetime.now(timezone.utc)},
            )
        db.session.commit()
        return str(project.id)


def _invoice(api: Session, pid: str, kind: str, amount: str, **extra) -> dict:
    body = {
        "type": kind,
        "issue_date": extra.pop("issue_date", date(2026, 9, 22).isoformat()),
        "recipient_name": extra.pop("recipient_name", "Ngân hàng"),
        "items": [{"description": "Dòng", "quantity": 1, "unit_price": amount, "vat_rate": 0}],
        **extra,
    }
    return api.call("POST", f"/api/v1/projects/{pid}/invoices", body, expect=201)


def _facture(api: Session, app, pid: str, amount: str, issue: str = "2026-10-30") -> str:
    """A facture of the project moved to 'paid': it books one client-payment row."""
    doc = api.call(
        "POST",
        "/api/v1/billing-documents",
        {
            "kind": "facture",
            "recipient_name": "Chị Claire Dubois",
            "company_id": app._company_id,
            "project_id": pid,
            "issue_date": issue,
            "items": [{"description": "Đợt thanh toán", "quantity": "1", "unit_price": amount, "vat_rate": "0"}],
        },
        expect=201,
    )
    for status in ("sent", "paid"):
        api.call("PATCH", f"/api/v1/billing-documents/{doc['id']}/status", {"new_status": status})
    return doc["id"]


def _listing(api: Session, pid: str) -> dict:
    return api.call("GET", f"/api/v1/projects/{pid}/invoices")


def _client_row(api: Session, pid: str, doc_id: str) -> dict:
    rows = [r for r in _listing(api, pid)["invoices"] if r["source_billing_document_id"] == doc_id]
    assert len(rows) == 1, rows
    return rows[0]


def _remaining(api: Session, pid: str, budget: str) -> Decimal:
    """What the bank card shows: credit − bank_credit_drawn_total, with the invariants."""
    meta = _listing(api, pid)
    drawn = eur(meta["bank_credit_drawn_total"])
    assert drawn == eur(meta["bank_credit_manual_total"]) + eur(meta["bank_credit_bank_refund_total"]) + eur(
        meta["bank_credit_client_payments_refunded_total"]
    )
    assert eur(meta["funds_released_total"]) == eur(meta["bank_credit_manual_total"]) + eur(
        meta["bank_credit_bank_refund_total"]
    ) + eur(meta["bank_credit_client_payments_total"])
    # One bar segment per drawn row; the per-row flags add up to the meta.
    flagged = [r for r in meta["invoices"] if r["bank_credit_drawn"]]
    assert len(flagged) == meta["bank_credit_drawn_count"]
    assert sum((eur(r["total_amount"]) for r in flagged), Decimal("0.00")) == drawn
    return eur(budget) - drawn


def _tick(api: Session, pid: str, invoice_id: str, refunded, expect: int = 200):
    return api.call(
        "PATCH",
        f"/api/v1/projects/{pid}/invoices/{invoice_id}/bank-refunded-client",
        {"refunded": refunded},
        expect=expect,
    )


# ---------------------------------------------------------------------------
# G1 to G3: Nhà 5 – Vitry as seeded
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def vitry(tick_app, admin):
    """Credit 185 000; one manual release 1 500; two client payments 93 061,68; advances 900."""
    pid = _project(tick_app, "185000.00", "Nhà 5 – Vitry (test)")
    _invoice(admin, pid, "released_funds", "1500.00", notes="Sẽ hoàn lại khi client trả đợt tiếp theo")
    _invoice(admin, pid, "released_funds", "500.00", is_cash_advance=True, recipient_name="Anh Sơn")
    _invoice(admin, pid, "released_funds", "400.00", is_cash_advance=True, recipient_name="Anh Sơn")
    f1 = _facture(admin, tick_app, pid, "46724.55", "2026-08-28")
    f2 = _facture(admin, tick_app, pid, "46337.13", "2026-10-30")
    return {"pid": pid, "f1": f1, "f2": f2}


def test_g1_vitry_nothing_ticked(admin, vitry):
    pid = vitry["pid"]
    meta = _listing(admin, pid)
    assert _remaining(admin, pid, "185000.00") == Decimal("183500.00")  # was 90 438,32
    # The purse figures do not move.
    assert eur(meta["funds_released_total"]) == Decimal("94561.68")
    assert eur(meta["company_cash_advanced_total"]) == Decimal("900.00")
    assert eur(meta["bank_credit_client_payments_total"]) == Decimal("93061.68")
    assert meta["bank_credit_client_payments_count"] == 2
    assert eur(meta["bank_credit_client_payments_refunded_total"]) == Decimal("0.00")
    assert meta["bank_credit_drawn_count"] == 1 and meta["bank_credit_manual_count"] == 1
    kinds = sorted(
        (r["bank_credit_kind"] or "-", r["bank_credit_drawn"], r["is_cash_advance"]) for r in meta["invoices"]
    )
    assert kinds == [
        ("-", False, True),
        ("-", False, True),
        ("client_payment", False, False),
        ("client_payment", False, False),
        ("manual", True, False),
    ]
    for row in meta["invoices"]:
        assert row["bank_refunded_client_at"] is None
        assert row["bank_refunded_client_by"] is None
        assert row["bank_refunded_client_by_name"] is None


def test_g2_one_client_payment_ticked_then_unticked(tick_app, admin, vitry):
    pid = vitry["pid"]
    row = _client_row(admin, pid, vitry["f1"])
    body = _tick(admin, pid, row["id"], True)
    assert body["bank_credit_drawn"] is True and body["bank_credit_kind"] == "client_payment"
    assert body["bank_refunded_client_by"] == str(tick_app._admin_id)
    assert body["bank_refunded_client_by_name"] == "Minh An"
    assert body["bank_refunded_client_at"].endswith("+00:00")
    assert _remaining(admin, pid, "185000.00") == Decimal("183500.00") - Decimal("46724.55")
    meta = _listing(admin, pid)
    assert eur(meta["bank_credit_client_payments_refunded_total"]) == Decimal("46724.55")
    assert meta["bank_credit_client_payments_refunded_count"] == 1
    # The detail answers the same fields.
    detail = admin.call("GET", f"/api/v1/projects/{pid}/invoices/{row['id']}")
    assert detail["bank_refunded_client_by_name"] == "Minh An" and detail["bank_credit_drawn"] is True

    body = _tick(admin, pid, row["id"], False)
    assert body["bank_refunded_client_at"] is None and body["bank_credit_drawn"] is False
    assert _remaining(admin, pid, "185000.00") == Decimal("183500.00")


def test_g3_every_client_payment_ticked_meets_the_old_rule(admin, vitry):
    pid = vitry["pid"]
    for doc in ("f1", "f2"):
        _tick(admin, pid, _client_row(admin, pid, vitry[doc])["id"], True)
    try:
        assert _remaining(admin, pid, "185000.00") == Decimal("90438.32")
        meta = _listing(admin, pid)
        assert eur(meta["bank_credit_drawn_total"]) == eur(meta["funds_released_total"])
    finally:
        for doc in ("f1", "f2"):
            _tick(admin, pid, _client_row(admin, pid, vitry[doc])["id"], False)
    assert _remaining(admin, pid, "185000.00") == Decimal("183500.00")


# ---------------------------------------------------------------------------
# G4 to G8: one small site built step by step
# ---------------------------------------------------------------------------


def test_g4_to_g7_every_kind_and_the_row_life(tick_app, admin):
    pid = _project(tick_app, "100000.00", "Golden G4")
    _invoice(admin, pid, "released_funds", "10000.00")
    _invoice(admin, pid, "released_funds", "500.00", is_cash_advance=True)
    assert _remaining(admin, pid, "100000.00") == Decimal("90000.00")  # G4: an advance is not a release

    expense = _invoice(admin, pid, "materials_services", "1000.00", recipient_name="Leroy Merlin")
    admin.call(
        "PATCH",
        f"/api/v1/billing/materials-expenses/{expense['id']}",
        {"refundable_status": "refunded", "refunded_by": "bank"},
    )
    meta = _listing(admin, pid)
    assert meta["bank_credit_bank_refund_count"] == 1
    assert _remaining(admin, pid, "100000.00") == Decimal("89000.00")  # G5

    doc = _facture(admin, tick_app, pid, "20000.00")
    assert _remaining(admin, pid, "100000.00") == Decimal("89000.00")  # G6, unticked
    row = _client_row(admin, pid, doc)
    ticked = _tick(admin, pid, row["id"], True)
    assert _remaining(admin, pid, "100000.00") == Decimal("69000.00")  # G6, ticked

    # The facture's amount changes while paid: the row follows and KEEPS its tick (same
    # row, same time, same user).
    admin.call(
        "PUT",
        f"/api/v1/billing-documents/{doc}",
        {"items": [{"description": "Đợt thanh toán", "quantity": "1", "unit_price": "21000", "vat_rate": "0"}]},
    )
    moved = _client_row(admin, pid, doc)
    assert moved["id"] == row["id"] and eur(moved["total_amount"]) == Decimal("21000.00")
    assert ticked["bank_refunded_client_at"] is not None
    assert moved["bank_refunded_client_at"] == ticked["bank_refunded_client_at"]
    assert moved["bank_refunded_client_by"] == ticked["bank_refunded_client_by"] == str(tick_app._admin_id)
    assert moved["bank_credit_drawn"] is True
    assert _remaining(admin, pid, "100000.00") == Decimal("68000.00")

    # G7: the facture is no longer paid (cancelled): the row goes, the tick with it.
    admin.call("PATCH", f"/api/v1/billing-documents/{doc}/status", {"new_status": "cancelled"})
    assert not [r for r in _listing(admin, pid)["invoices"] if r["source_billing_document_id"] == doc]
    assert _remaining(admin, pid, "100000.00") == Decimal("89000.00")


def test_g7_paid_again_books_a_new_row_not_ticked(tick_app, admin):
    """The status machine has no paid → sent; the release adapter's own path is checked."""
    from app import db
    from app.infrastructure.adapters.funds_release_adapter import FundsReleaseAdapter
    from app.infrastructure.adapters.sqlalchemy_invoice import SQLAlchemyInvoiceRepository

    pid = _project(tick_app, "100000.00", "Golden G7")
    doc = _facture(admin, tick_app, pid, "20000.00")
    first = _client_row(admin, pid, doc)
    _tick(admin, pid, first["id"], True)
    assert _remaining(admin, pid, "100000.00") == Decimal("80000.00")
    with tick_app.app_context():
        adapter = FundsReleaseAdapter(SQLAlchemyInvoiceRepository(db.session))
        adapter.delete_funds_release(UUID(doc))  # facture back to unpaid
        adapter.create_funds_release(  # paid again
            project_id=UUID(pid),
            source_doc_id=UUID(doc),
            amount_items=[{"description": "Đợt thanh toán", "quantity": 1, "unit_price": 20000, "vat_rate": 0}],
            recipient_name="Chị Claire Dubois",
            issue_date=date(2026, 10, 30),
            created_by=tick_app._admin_id,
        )
    again = _client_row(admin, pid, doc)
    assert again["id"] != first["id"]
    assert again["bank_refunded_client_at"] is None and again["bank_credit_drawn"] is False
    assert _remaining(admin, pid, "100000.00") == Decimal("100000.00")


def test_moved_to_another_site_starts_unticked(tick_app, admin):
    pid = _project(tick_app, "50000.00", "Move from")
    other = _project(tick_app, "50000.00", "Move to")
    doc = _facture(admin, tick_app, pid, "5000.00")
    _tick(admin, pid, _client_row(admin, pid, doc)["id"], True)
    admin.call("PUT", f"/api/v1/billing-documents/{doc}", {"project_id": other})
    assert not [r for r in _listing(admin, pid)["invoices"] if r["source_billing_document_id"] == doc]
    row = _client_row(admin, other, doc)
    assert row["bank_refunded_client_at"] is None and row["bank_credit_drawn"] is False
    assert _remaining(admin, other, "50000.00") == Decimal("50000.00")


def test_g8_drawn_above_the_credit_goes_negative(tick_app, admin):
    pid = _project(tick_app, "10000.00", "Golden G8")
    _invoice(admin, pid, "released_funds", "12000.00")
    assert _remaining(admin, pid, "10000.00") == Decimal("-2000.00")


def test_every_kind_at_once_the_bank_sums_add_up_to_the_purses(tick_app, admin):
    """A company release, a personal-method release, a cash advance (personal method), a bank
    refund and a ticked client payment on one site. The purse split and the bank sums read
    the same rows: company + personal = funds_released_total = manual + bank_refund +
    client_payments. A personal-method release is a manual release for the bank."""
    company_id = tick_app._company_id
    methods = {}
    for key, company_paid, personal_paid in (("company", True, False), ("personal", False, True)):
        methods[key] = admin.call(
            "POST",
            f"/api/v1/companies/{company_id}/payment-methods",
            {
                "label": f"Every kind {key}",
                "is_company_payment": company_paid,
                "is_personal_payment": personal_paid,
            },
            expect=201,
        )["id"]
    pid = _project(tick_app, "100000.00", "Every kind at once")
    _invoice(admin, pid, "released_funds", "10000.00", payment_method_id=methods["company"])
    personal = _invoice(admin, pid, "released_funds", "3000.00", payment_method_id=methods["personal"])
    _invoice(admin, pid, "released_funds", "700.00", is_cash_advance=True, payment_method_id=methods["personal"])
    expense = _invoice(
        admin,
        pid,
        "materials_services",
        "1000.00",
        recipient_name="Leroy Merlin",
        payment_method_id=methods["personal"],
    )
    admin.call(
        "PATCH",
        f"/api/v1/billing/materials-expenses/{expense['id']}",
        {"refundable_status": "refunded", "refunded_by": "bank"},
    )
    doc = _facture(admin, tick_app, pid, "20000.00")
    _tick(admin, pid, _client_row(admin, pid, doc)["id"], True)

    # 100 000 − manual (10 000 + 3 000) − bank refund 1 000 − ticked client payment 20 000.
    assert _remaining(admin, pid, "100000.00") == Decimal("66000.00")
    meta = _listing(admin, pid)
    assert eur(meta["funds_released_total"]) == Decimal("34000.00")
    assert eur(meta["funds_released_company_total"]) + eur(meta["funds_released_personal_total"]) == eur(
        meta["funds_released_total"]
    )
    assert eur(meta["funds_released_personal_total"]) == Decimal("4000.00")  # personal release + bank refund
    assert eur(meta["company_cash_advanced_total"]) == Decimal("700.00")
    assert (eur(meta["bank_credit_manual_total"]), meta["bank_credit_manual_count"]) == (Decimal("13000.00"), 2)
    assert (eur(meta["bank_credit_bank_refund_total"]), meta["bank_credit_bank_refund_count"]) == (
        Decimal("1000.00"),
        1,
    )
    assert eur(meta["bank_credit_client_payments_total"]) == Decimal("20000.00")
    assert (eur(meta["bank_credit_drawn_total"]), meta["bank_credit_drawn_count"]) == (Decimal("34000.00"), 4)
    row = next(r for r in meta["invoices"] if r["id"] == personal["id"])
    assert (row["bank_credit_kind"], row["bank_credit_drawn"]) == ("manual", True)


# ---------------------------------------------------------------------------
# G9 and the rights: manage_invoices AND view_budget, nothing new
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def rights_site(tick_app, admin):
    pid = _project(tick_app, "100000.00", "Rights")
    manual = _invoice(admin, pid, "released_funds", "1000.00")
    advance = _invoice(admin, pid, "released_funds", "200.00", is_cash_advance=True)
    expense = _invoice(admin, pid, "materials_services", "300.00")
    doc = _facture(admin, tick_app, pid, "7000.00")
    return {"pid": pid, "manual": manual["id"], "advance": advance["id"], "expense": expense["id"], "doc": doc}


def test_g9_manager_without_budget_and_member_are_refused(admin, as_user, rights_site):
    pid = rights_site["pid"]
    row = _client_row(admin, pid, rights_site["doc"])
    before = _listing(admin, pid)
    refused = _tick(as_user("manager"), pid, row["id"], True, expect=403)
    assert refused["error"] == "Forbidden"
    _tick(as_user("member"), pid, row["id"], True, expect=403)
    # A budget viewer without the edit right sees the state, read-only.
    _tick(as_user("viewer"), pid, row["id"], True, expect=403)
    assert _listing(admin, pid) == before


def test_g9_rows_that_are_not_client_payments_are_refused(admin, rights_site):
    pid = rights_site["pid"]
    for key in ("manual", "advance", "expense"):
        body = _tick(admin, pid, rights_site[key], True, expect=400)
        assert body["error"] == "not_a_client_payment"
    meta = _listing(admin, pid)
    assert all(r["bank_refunded_client_at"] is None for r in meta["invoices"])
    assert _remaining(admin, pid, "100000.00") == Decimal("99000.00")


def test_bank_refund_release_is_refused(tick_app, admin):
    pid = _project(tick_app, "100000.00", "Bank refund refusal")
    expense = _invoice(admin, pid, "materials_services", "400.00")
    admin.call(
        "PATCH",
        f"/api/v1/billing/materials-expenses/{expense['id']}",
        {"refundable_status": "refunded", "refunded_by": "bank"},
    )
    release = [r for r in _listing(admin, pid)["invoices"] if r["bank_credit_kind"] == "bank_refund"]
    assert len(release) == 1
    assert _tick(admin, pid, release[0]["id"], True, expect=400)["error"] == "not_a_client_payment"


def test_a_manager_granted_the_budget_may_tick(tick_app, admin, as_user, rights_site):
    pid = rights_site["pid"]
    row = _client_row(admin, pid, rights_site["doc"])
    body = _tick(as_user("granted"), pid, row["id"], True)
    try:
        assert body["bank_refunded_client_by"] == str(tick_app._users["granted"])
        assert body["bank_refunded_client_by_name"] == "Chi"
        seen = _client_row(as_user("granted"), pid, rights_site["doc"])
        assert seen["bank_refunded_client_by_name"] == "Chi" and seen["bank_credit_drawn"] is True
        # A member who sees the budget gets the figures (restricted body), never the rows.
        viewer = _listing(as_user("viewer"), pid)
        assert viewer["restricted"] is True
        assert eur(viewer["bank_credit_drawn_total"]) == Decimal("8000.00")
        assert eur(viewer["bank_credit_client_payments_refunded_total"]) == Decimal("7000.00")
    finally:
        _tick(admin, pid, row["id"], False)


def test_a_budget_reader_without_the_edit_right_sees_the_tick_read_only(tick_app, admin, as_user, rights_site):
    pid = rights_site["pid"]
    row = _client_row(admin, pid, rights_site["doc"])
    _tick(admin, pid, row["id"], True)
    try:
        reader = as_user("reader")
        listing = _listing(reader, pid)
        assert listing.get("restricted") is not True
        seen = _client_row(reader, pid, rights_site["doc"])
        assert seen["bank_credit_drawn"] is True and seen["bank_refunded_client_by_name"] == "Minh An"
        assert eur(listing["bank_credit_drawn_total"]) == Decimal("8000.00")
        refused = _tick(reader, pid, row["id"], False, expect=403)
        assert refused["error"] == "Forbidden"
        assert _client_row(admin, pid, rights_site["doc"])["bank_refunded_client_at"] == seen["bank_refunded_client_at"]
    finally:
        _tick(admin, pid, row["id"], False)


def test_callers_without_the_budget_get_zeros(admin, as_user, rights_site):
    meta = _listing(as_user("manager"), rights_site["pid"])
    assert not [r for r in meta["invoices"] if r["type"] == "released_funds"]
    for key, value in meta.items():
        if key.startswith("bank_credit_"):
            assert value == 0, key


def test_wrong_project_body_and_unknown_id(tick_app, admin, rights_site):
    pid = rights_site["pid"]
    row = _client_row(admin, pid, rights_site["doc"])
    other = _project(tick_app, "1000.00", "Elsewhere")
    _tick(admin, other, row["id"], True, expect=404)
    _tick(admin, pid, str(uuid4()), True, expect=404)
    _tick(admin, pid, "not-a-uuid", True, expect=400)  # the shared id check answers INVALID_ID
    for bad in ("yes", 1, None):
        _tick(admin, pid, row["id"], bad, expect=400)
    admin.call("PATCH", f"/api/v1/projects/{pid}/invoices/{row['id']}/bank-refunded-client", {}, expect=400)
    assert _client_row(admin, pid, rights_site["doc"])["bank_refunded_client_at"] is None


def test_idempotent_tick_keeps_the_first_time_and_user(tick_app, admin, as_user, rights_site):
    pid = rights_site["pid"]
    row = _client_row(admin, pid, rights_site["doc"])
    first = _tick(admin, pid, row["id"], True)
    try:
        again = _tick(as_user("granted"), pid, row["id"], True)
        assert again["bank_refunded_client_at"] == first["bank_refunded_client_at"]
        assert again["bank_refunded_client_by"] == str(tick_app._admin_id)
    finally:
        _tick(admin, pid, row["id"], False)
    untouched = _tick(admin, pid, row["id"], False)
    assert untouched["bank_refunded_client_at"] is None and untouched["bank_refunded_client_by"] is None


def test_the_generic_update_route_cannot_set_or_clear_the_tick(admin, rights_site):
    """The tick has one door: its PATCH. The generic PUT refuses the automatic row, and the
    two fields are not in its schema, so on any other row they are ignored."""
    pid = rights_site["pid"]
    row = _client_row(admin, pid, rights_site["doc"])
    url = f"/api/v1/projects/{pid}/invoices/{row['id']}"
    stamp = "2026-12-08T10:00:00+00:00"
    resp = admin.client.put(url, json={"notes": "edit", "bank_refunded_client_at": stamp}, headers=admin.headers)
    assert resp.status_code in (400, 403, 409), resp.get_data(as_text=True)
    assert _client_row(admin, pid, rights_site["doc"])["bank_refunded_client_at"] is None

    ticked = _tick(admin, pid, row["id"], True)
    try:
        resp = admin.client.put(url, json={"notes": "edit", "bank_refunded_client_at": None}, headers=admin.headers)
        assert resp.status_code in (400, 403, 409), resp.get_data(as_text=True)
        kept = _client_row(admin, pid, rights_site["doc"])
        assert kept["bank_refunded_client_at"] == ticked["bank_refunded_client_at"]
    finally:
        _tick(admin, pid, row["id"], False)

    manual = admin.call(
        "PUT",
        f"/api/v1/projects/{pid}/invoices/{rights_site['manual']}",
        {"notes": "edit", "bank_refunded_client_at": stamp, "bank_refunded_client_by": str(uuid4())},
    )
    assert manual["bank_refunded_client_at"] is None and manual["bank_refunded_client_by"] is None
