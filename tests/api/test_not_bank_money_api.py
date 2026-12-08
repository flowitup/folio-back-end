"""S3-BE-10: the flag "Không phải tiền NH" on manual "Giải ngân" rows (owner card 13:57Z, A).

A "Giải ngân" typed by a user (released_funds, not a cash advance, not an automatic row)
may be flagged "not bank money". A flagged row is not deducted from "Chưa giải ngân":
credit − unflagged manual releases − bank-refund releases − ticked client payments.
Unset by default, so no figure moves until someone sets it. The purses, funds_released_total
and its split do not change. Who may set it: whoever may edit that row today (the PUT).

Golden cases G10 to G18 of ``sprint-3/dev/bank-flag-contract.md``. Every figure is read on
the cent through ``GET /projects/<id>/invoices``: ``budget − bank_credit_drawn_total``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.infrastructure.database.models import UserModel
from app.infrastructure.database.models.company_member_grant import CompanyMemberGrantModel
from tests.api.test_bank_refunded_client_api import (
    Session,
    _client_row,
    _facture,
    _invoice,
    _listing,
    _project,
    _tick,
    eur,
)
from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy

ZERO = Decimal("0.00")


@pytest.fixture(scope="module")
def flag_app():
    from app import create_app, db
    from config import TestingConfig

    class FlagTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(FlagTestConfig)
    with test_app.app_context():
        db.create_all()
        admin = UserModel(email="flag_admin@test.com", is_active=True, display_name="Minh An")
        manager = UserModel(email="flag_manager@test.com", is_active=True, display_name="Bình")
        member = UserModel(email="flag_member@test.com", is_active=True)
        granted = UserModel(email="flag_granted@test.com", is_active=True, display_name="Chi")
        reader = UserModel(email="flag_reader@test.com", is_active=True, display_name="Dũng")
        db.session.add_all([admin, manager, member, granted, reader])
        db.session.flush()
        company_id = company_for_projects(db.session, admin.id)
        db.session.commit()
        test_app._company_id = str(company_id)
        test_app._admin_id = admin.id
        test_app._users = {
            "manager": manager.id,
            "member": member.id,
            "granted": granted.id,
            "reader": reader.id,
        }
        roles = {
            admin.id: "admin",
            manager.id: "manager",
            member.id: "member",
            granted.id: "manager",
            reader.id: "manager",
        }
    seed_company_tenancy(test_app, roles=roles)
    with test_app.app_context():
        now = datetime.now(timezone.utc)
        # A manager who also sees the budget (may edit releases, so may flag them); a
        # manager who sees the budget but whose edit right is denied (read-only).
        rules = [
            (test_app._users["granted"], "project:view_budget", "grant"),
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


@pytest.fixture(scope="module")
def admin(flag_app):
    return Session(flag_app, "flag_admin@test.com")


@pytest.fixture(scope="module")
def as_user(flag_app):
    sessions: dict[str, Session] = {}

    def _get(name: str) -> Session:
        if name not in sessions:
            sessions[name] = Session(flag_app, f"flag_{name}@test.com")
        return sessions[name]

    return _get


def _remaining(api: Session, pid: str, budget: str) -> Decimal:
    """What the bank card shows (credit − bank_credit_drawn_total), with the invariants."""
    meta = _listing(api, pid)
    m = {k: eur(v) for k, v in meta.items() if k.startswith("bank_credit_") and k.endswith("_total")}
    drawn = m["bank_credit_drawn_total"]
    assert drawn == (
        m["bank_credit_manual_drawn_total"]
        + m["bank_credit_bank_refund_total"]
        + m["bank_credit_client_payments_refunded_total"]
    )
    assert m["bank_credit_manual_total"] == m["bank_credit_manual_drawn_total"] + m["bank_credit_manual_not_bank_total"]
    assert (
        meta["bank_credit_manual_count"]
        == meta["bank_credit_manual_drawn_count"] + meta["bank_credit_manual_not_bank_count"]
    )
    assert eur(meta["funds_released_total"]) == (
        m["bank_credit_manual_total"] + m["bank_credit_bank_refund_total"] + m["bank_credit_client_payments_total"]
    )
    # One bar segment per drawn row; the per-row booleans add up to the meta.
    drawn_rows = [r for r in meta["invoices"] if r["bank_credit_drawn"]]
    assert len(drawn_rows) == meta["bank_credit_drawn_count"]
    assert sum((eur(r["total_amount"]) for r in drawn_rows), ZERO) == drawn
    flagged = [r for r in meta["invoices"] if r["not_bank_money"]]
    assert len(flagged) == meta["bank_credit_manual_not_bank_count"]
    assert sum((eur(r["total_amount"]) for r in flagged), ZERO) == m["bank_credit_manual_not_bank_total"]
    for r in flagged:
        assert r["bank_credit_kind"] == "manual" and not r["bank_credit_drawn"] and not r["is_auto_generated"]
    return eur(budget) - drawn


def _flag(api: Session, pid: str, invoice_id: str, value, expect: int = 200, **extra):
    return api.call("PUT", f"/api/v1/projects/{pid}/invoices/{invoice_id}", {"not_bank_money": value, **extra}, expect)


def _bell_lines(app) -> int:
    from app import db

    with app.app_context():
        return db.session.execute(text("SELECT count(*) FROM notification_events")).scalar() or 0


# ---------------------------------------------------------------------------
# G10, G11: Nhà 5 – Vitry as seeded
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def vitry(flag_app, admin):
    """Credit 185 000; one manual release 1 500; two client payments 93 061,68; advances 900."""
    pid = _project(flag_app, "185000.00", "Nhà 5 – Vitry (flag test)")
    manual = _invoice(admin, pid, "released_funds", "1500.00", notes="Tiền túi anh Minh")
    _invoice(admin, pid, "released_funds", "500.00", is_cash_advance=True, recipient_name="Anh Sơn")
    _invoice(admin, pid, "released_funds", "400.00", is_cash_advance=True, recipient_name="Anh Sơn")
    f1 = _facture(admin, flag_app, pid, "46724.55", "2026-08-28")
    f2 = _facture(admin, flag_app, pid, "46337.13", "2026-10-30")
    return {"pid": pid, "manual": manual["id"], "f1": f1, "f2": f2}


def test_g10_vitry_nothing_flagged(admin, vitry):
    pid = vitry["pid"]
    assert _remaining(admin, pid, "185000.00") == Decimal("183500.00")
    meta = _listing(admin, pid)
    assert eur(meta["bank_credit_manual_drawn_total"]) == Decimal("1500.00")
    assert meta["bank_credit_manual_drawn_count"] == 1
    assert eur(meta["bank_credit_manual_not_bank_total"]) == ZERO
    assert meta["bank_credit_manual_not_bank_count"] == 0
    assert eur(meta["funds_released_total"]) == Decimal("94561.68")
    assert eur(meta["company_cash_advanced_total"]) == Decimal("900.00")
    for row in meta["invoices"]:
        assert row["not_bank_money"] is False
        assert row["not_bank_money_at"] is None
        assert row["not_bank_money_by"] is None
        assert row["not_bank_money_by_name"] is None


_FLAG_META = {
    f"bank_credit_{name}_{part}" for name in ("drawn", "manual_drawn", "manual_not_bank") for part in ("total", "count")
}
_FLAG_ROW = {
    "not_bank_money",
    "not_bank_money_at",
    "not_bank_money_by",
    "not_bank_money_by_name",
    "bank_credit_drawn",
    "updated_at",
}


def _everything_but_the_flag(api: Session, pid: str, flagged_id: str) -> tuple[dict, list, dict]:
    """The whole money answer minus what the flag may move: the three bank pairs, the
    flagged row's own fields and the source of its money-flow row (W3-6, checked apart in
    ``_inflows``). "Purse figures unchanged" is proved by equality of the rest, the money
    flow's totals, balances and identity included."""
    meta = _listing(api, pid)
    rows = sorted(
        ({k: v for k, v in r.items() if r["id"] != flagged_id or k not in _FLAG_ROW} for r in meta["invoices"]),
        key=lambda r: r["id"],
    )
    rest = {k: v for k, v in meta.items() if k not in _FLAG_META and k != "invoices"}
    if rest.get("money_flow"):
        rest["money_flow"] = {k: v for k, v in rest["money_flow"].items() if k != "inflows"}
    project = api.call("GET", f"/api/v1/projects/{pid}")
    return rest, rows, project


def _inflows(api: Session, pid: str) -> dict:
    """The money flow's "Tiền vào quỹ" rows of a site, keyed by (source, purse)."""
    flow = _listing(api, pid)["money_flow"]
    return {(r["source"], r["purse"]): (r["total"], r["count"]) for r in flow["inflows"]}


def test_g11_flag_the_1500_row_gives_185000_then_unflag(flag_app, admin, vitry):
    pid = vitry["pid"]
    before = _listing(admin, pid)
    whole_before = _everything_but_the_flag(admin, pid, vitry["manual"])
    inflows_before = _inflows(admin, pid)
    (purse,) = [p for (source, p) in inflows_before if source == "releases"]
    assert inflows_before[("releases", purse)] == ("1500.00", 1)
    body = _flag(admin, pid, vitry["manual"], True)
    assert body["not_bank_money"] is True
    assert body["not_bank_money_by"] == str(flag_app._admin_id)
    assert body["not_bank_money_by_name"] == "Minh An"
    assert body["not_bank_money_at"].endswith("+00:00")
    assert body["bank_credit_kind"] == "manual" and body["bank_credit_drawn"] is False
    try:
        assert _remaining(admin, pid, "185000.00") == Decimal("185000.00")
        meta = _listing(admin, pid)
        assert eur(meta["bank_credit_drawn_total"]) == ZERO and meta["bank_credit_drawn_count"] == 0
        assert eur(meta["bank_credit_manual_total"]) == Decimal("1500.00") and meta["bank_credit_manual_count"] == 1
        assert eur(meta["bank_credit_manual_not_bank_total"]) == Decimal("1500.00")
        assert meta["bank_credit_manual_not_bank_count"] == 1
        # The purse figures do not move: everything but the three bank pairs and the
        # row's own flag fields is equal, the project's figures included.
        assert _everything_but_the_flag(admin, pid, vitry["manual"]) == whole_before
        # W3-6: the flagged 1 500,00 € stays in "Tiền vào quỹ" (same purse, in_total and the
        # identity unchanged, above) but leaves "Giải ngân": its own source, never "releases".
        inflows = _inflows(admin, pid)
        assert ("releases", purse) not in inflows
        assert inflows[("releases_not_bank_money", purse)] == ("1500.00", 1)
        assert {k: v for k, v in inflows.items() if k[0] != "releases_not_bank_money"} == {
            k: v for k, v in inflows_before.items() if k[0] != "releases"
        }
        for key in ("funds_released_total", "company_cash_advanced_total", "bank_credit_manual_total"):
            assert meta[key] == before[key], key
        # G20: then every client payment ticked: 185 000,00 − 93 061,68.
        for doc in ("f1", "f2"):
            _tick(admin, pid, _client_row(admin, pid, vitry[doc])["id"], True)
        try:
            assert _remaining(admin, pid, "185000.00") == Decimal("91938.32")
        finally:
            for doc in ("f1", "f2"):
                _tick(admin, pid, _client_row(admin, pid, vitry[doc])["id"], False)
        assert _remaining(admin, pid, "185000.00") == Decimal("185000.00")
        # The detail answers the same fields.
        detail = admin.call("GET", f"/api/v1/projects/{pid}/invoices/{vitry['manual']}")
        assert detail["not_bank_money"] is True and detail["not_bank_money_by_name"] == "Minh An"
        assert detail["bank_credit_drawn"] is False
    finally:
        body = _flag(admin, pid, vitry["manual"], False)
    assert body["not_bank_money"] is False
    assert body["not_bank_money_at"] is None and body["not_bank_money_by"] is None
    assert body["bank_credit_drawn"] is True
    assert _remaining(admin, pid, "185000.00") == Decimal("183500.00")
    assert _inflows(admin, pid) == inflows_before


# ---------------------------------------------------------------------------
# G12 to G14: small sites
# ---------------------------------------------------------------------------


def test_g12_g13_flagged_manual_row_with_every_other_kind(flag_app, admin):
    pid = _project(flag_app, "100000.00", "Golden G12")
    manual = _invoice(admin, pid, "released_funds", "10000.00")
    _invoice(admin, pid, "released_funds", "500.00", is_cash_advance=True)
    _flag(admin, pid, manual["id"], True)
    assert _remaining(admin, pid, "100000.00") == Decimal("100000.00")  # G12
    assert _listing(admin, pid)["bank_credit_drawn_count"] == 0

    expense = _invoice(admin, pid, "materials_services", "1000.00", recipient_name="Leroy Merlin")
    admin.call(
        "PATCH",
        f"/api/v1/billing/materials-expenses/{expense['id']}",
        {"refundable_status": "refunded", "refunded_by": "bank"},
    )
    doc = _facture(admin, flag_app, pid, "20000.00")
    _tick(admin, pid, _client_row(admin, pid, doc)["id"], True)
    assert _remaining(admin, pid, "100000.00") == Decimal("79000.00")  # G13
    _flag(admin, pid, manual["id"], False)
    assert _remaining(admin, pid, "100000.00") == Decimal("69000.00")  # G6 again


def test_g14_flagged_overdraw_is_not_overdrawn(flag_app, admin):
    pid = _project(flag_app, "10000.00", "Golden G14")
    row = _invoice(admin, pid, "released_funds", "12000.00", not_bank_money=True)
    assert row["not_bank_money"] is True and row["not_bank_money_by_name"] == "Minh An"
    assert _remaining(admin, pid, "10000.00") == Decimal("10000.00")
    _flag(admin, pid, row["id"], False)
    assert _remaining(admin, pid, "10000.00") == Decimal("-2000.00")  # "Vượt quá"


# ---------------------------------------------------------------------------
# G15: refused everywhere else, with a clear error
# ---------------------------------------------------------------------------


def _refused(resp_body: dict) -> None:
    assert resp_body["error"] == "not_bank_money_not_allowed", resp_body
    assert "Không phải tiền NH" in resp_body["message"]


def test_g15_refused_on_advances_automatic_rows_and_other_types(flag_app, admin):
    from app import db

    pid = _project(flag_app, "50000.00", "Golden G15")
    manual = _invoice(admin, pid, "released_funds", "5000.00")
    advance = _invoice(admin, pid, "released_funds", "300.00", is_cash_advance=True)
    labor = _invoice(admin, pid, "labor", "800.00", recipient_name="Anh Tú")
    others = _invoice(admin, pid, "others", "50.00", recipient_name="Cửa hàng")
    expense = _invoice(admin, pid, "materials_services", "1000.00", recipient_name="Leroy Merlin")
    admin.call(
        "PATCH",
        f"/api/v1/billing/materials-expenses/{expense['id']}",
        {"refundable_status": "refunded", "refunded_by": "bank"},
    )
    doc = _facture(admin, flag_app, pid, "7000.00")
    orphan_doc = _facture(admin, flag_app, pid, "3000.00", "2026-11-03")
    rows = _listing(admin, pid)["invoices"]
    (bank_refund,) = [r for r in rows if r["bank_credit_kind"] == "bank_refund"]
    client = _client_row(admin, pid, doc)
    orphan = _client_row(admin, pid, orphan_doc)
    with flag_app.app_context():
        # What an orphan is: the facture behind an automatic row was deleted (FK SET NULL).
        from app.infrastructure.database.models.invoice import InvoiceModel

        db.session.get(InvoiceModel, UUID(orphan["id"])).source_billing_document_id = None
        db.session.commit()
    before = _remaining(admin, pid, "50000.00")
    assert before == Decimal("50000.00") - Decimal("5000.00") - Decimal("1000.00") - Decimal("3000.00")

    for row in (advance, client, bank_refund, orphan, labor, others):
        _refused(_flag(admin, pid, row["id"], True, expect=400))
    # Becoming a cash advance or another type in the same body: refused too.
    _refused(_flag(admin, pid, manual["id"], True, expect=400, is_cash_advance=True))
    _refused(_flag(admin, pid, manual["id"], True, expect=400, type="others"))
    # On create: with a cash advance, or on another type.
    url = f"/api/v1/projects/{pid}/invoices"
    item = [{"description": "Dòng", "quantity": 1, "unit_price": "10", "vat_rate": 0}]
    base = {"issue_date": "2026-11-05", "recipient_name": "Ngân hàng", "items": item, "not_bank_money": True}
    _refused(admin.call("POST", url, {**base, "type": "released_funds", "is_cash_advance": True}, expect=400))
    _refused(admin.call("POST", url, {**base, "type": "others"}, expect=400))
    # Not a JSON boolean: the schema's 400, on create and on update (TL M1).
    for loose in ("true", 1, "yes"):
        admin.call("POST", url, {**base, "type": "released_funds", "not_bank_money": loose}, expect=400)
        _flag(admin, pid, manual["id"], loose, expect=400)

    # Nothing was written: the figure, the rows and their flags are as before.
    assert _remaining(admin, pid, "50000.00") == before
    after = _listing(admin, pid)
    assert len(after["invoices"]) == len(rows)
    assert not any(r["not_bank_money"] or r["not_bank_money_at"] for r in after["invoices"])
    # Clearing a flag that is not set changes nothing, even on a row that cannot carry it,
    # so a form that always sends the key keeps today's rules (a payment-method-only edit
    # of a client payment stays allowed).
    _flag(admin, pid, advance["id"], False)
    admin.call(
        "PUT",
        f"/api/v1/projects/{pid}/invoices/{client['id']}",
        {"payment_method_id": None, "not_bank_money": False},
    )
    assert _remaining(admin, pid, "50000.00") == before


# ---------------------------------------------------------------------------
# G16: the flag's life on its row
# ---------------------------------------------------------------------------


def test_g16_cleared_when_the_row_stops_being_a_manual_release_kept_on_other_edits(flag_app, admin):
    pid = _project(flag_app, "40000.00", "Golden G16")
    row = _invoice(admin, pid, "released_funds", "4000.00")
    first = _flag(admin, pid, row["id"], True)
    url = f"/api/v1/projects/{pid}/invoices/{row['id']}"

    # An amount, date and text change keeps the flag, its time and its user.
    edited = admin.call(
        "PUT",
        url,
        {
            "items": [{"description": "Giải ngân", "quantity": 1, "unit_price": "4500", "vat_rate": 0}],
            "issue_date": "2026-11-12",
            "notes": "Tiền của chủ",
        },
    )
    assert edited["not_bank_money"] is True
    assert edited["not_bank_money_at"] == first["not_bank_money_at"]
    assert edited["not_bank_money_by"] == first["not_bank_money_by"]
    assert _remaining(admin, pid, "40000.00") == Decimal("40000.00")

    # Made a cash advance: the flag goes; turned back, the row is drawn again, unflagged.
    became_advance = admin.call("PUT", url, {"is_cash_advance": True})
    assert became_advance["not_bank_money"] is False and became_advance["not_bank_money_at"] is None
    assert _remaining(admin, pid, "40000.00") == Decimal("40000.00")  # an advance is not a release
    back = admin.call("PUT", url, {"is_cash_advance": False})
    assert back["not_bank_money"] is False and back["bank_credit_drawn"] is True
    assert _remaining(admin, pid, "40000.00") == Decimal("35500.00")

    # Retyped to "others": the flag goes; retyped back, unflagged.
    _flag(admin, pid, row["id"], True)
    retyped = admin.call("PUT", url, {"type": "others"})
    assert retyped["not_bank_money"] is False and retyped["not_bank_money_at"] is None
    again = admin.call("PUT", url, {"type": "released_funds"})
    assert again["not_bank_money"] is False and again["bank_credit_drawn"] is True
    assert _remaining(admin, pid, "40000.00") == Decimal("35500.00")


# ---------------------------------------------------------------------------
# G17: who may set it — whoever may edit that row today
# ---------------------------------------------------------------------------


def test_g17_rights_are_those_of_the_edit(flag_app, admin, as_user):
    pid = _project(flag_app, "20000.00", "Golden G17")
    row = _invoice(admin, pid, "released_funds", "2000.00")
    _flag(as_user("member"), pid, row["id"], True, expect=403)
    denied = _flag(as_user("manager"), pid, row["id"], True, expect=403)
    assert "only visible to the company admin" in denied["message"]
    _flag(as_user("reader"), pid, row["id"], True, expect=403)
    assert _remaining(admin, pid, "20000.00") == Decimal("18000.00")

    body = _flag(as_user("granted"), pid, row["id"], True)
    assert body["not_bank_money"] is True and body["not_bank_money_by_name"] == "Chi"
    assert _remaining(admin, pid, "20000.00") == Decimal("20000.00")
    # The budget reader without the edit right sees the flag, read-only.
    seen = [r for r in _listing(as_user("reader"), pid)["invoices"] if r["id"] == row["id"]]
    assert seen and seen[0]["not_bank_money"] is True
    # Callers without the budget get zeros in the new meta fields, as in the others.
    meta = _listing(as_user("manager"), pid)
    for key in ("manual_drawn", "manual_not_bank"):
        assert eur(meta[f"bank_credit_{key}_total"]) == ZERO and meta[f"bank_credit_{key}_count"] == 0


# ---------------------------------------------------------------------------
# G18: idempotence; the one-tap toggle writes no bell line
# ---------------------------------------------------------------------------


def test_g18_idempotent_and_the_toggle_writes_no_bell_line(flag_app, admin, as_user):
    pid = _project(flag_app, "30000.00", "Golden G18")
    row = _invoice(admin, pid, "released_funds", "3000.00")
    first = _flag(admin, pid, row["id"], True)
    second = _flag(as_user("granted"), pid, row["id"], True)
    assert second["not_bank_money_at"] == first["not_bank_money_at"]
    assert second["not_bank_money_by"] == str(flag_app._admin_id)
    assert second["not_bank_money_by_name"] == "Minh An"
    cleared = _flag(admin, pid, row["id"], False)
    assert cleared["not_bank_money_at"] is None and cleared["not_bank_money_by"] is None
    again = _flag(admin, pid, row["id"], False)
    assert again["not_bank_money"] is False

    # The bell: the granted manager's edits notify the admin; the flag-only toggle does not.
    lines = _bell_lines(flag_app)
    _flag(as_user("granted"), pid, row["id"], True)
    _flag(as_user("granted"), pid, row["id"], False)
    assert _bell_lines(flag_app) == lines
    as_user("granted").call(
        "PUT",
        f"/api/v1/projects/{pid}/invoices/{row['id']}",
        {
            "items": [{"description": "Giải ngân", "quantity": 1, "unit_price": "3100", "vat_rate": 0}],
            "not_bank_money": True,
        },
    )
    assert _bell_lines(flag_app) > lines


def test_create_flagged_manual_release(flag_app, admin):
    pid = _project(flag_app, "60000.00", "Golden create")
    row = _invoice(admin, pid, "released_funds", "6000.00", not_bank_money=True)
    assert row["not_bank_money"] is True and row["bank_credit_drawn"] is False
    assert row["not_bank_money_by"] == str(flag_app._admin_id)
    plain = _invoice(admin, pid, "released_funds", "1000.00", not_bank_money=False)
    assert plain["not_bank_money"] is False and plain["bank_credit_drawn"] is True
    assert _remaining(admin, pid, "60000.00") == Decimal("59000.00")


def test_null_never_clears_and_null_on_create_is_false(flag_app, admin):
    """TL must-fix 1: a client that sends null for a value it did not load must not move
    "Chưa giải ngân". On PUT null = absent; only a JSON false clears. On POST null = false."""
    pid = _project(flag_app, "25000.00", "Golden null")
    row = _invoice(admin, pid, "released_funds", "2500.00")
    first = _flag(admin, pid, row["id"], True)
    url = f"/api/v1/projects/{pid}/invoices/{row['id']}"
    for body in ({"not_bank_money": None}, {"notes": "x", "not_bank_money": None}):
        kept = admin.call("PUT", url, body)
        assert kept["not_bank_money"] is True, body
        assert kept["not_bank_money_at"] == first["not_bank_money_at"]
        assert kept["not_bank_money_by"] == first["not_bank_money_by"]
        assert _remaining(admin, pid, "25000.00") == Decimal("25000.00")
    created = _invoice(admin, pid, "released_funds", "1000.00", not_bank_money=None)
    assert created["not_bank_money"] is False and created["bank_credit_drawn"] is True
    assert _remaining(admin, pid, "25000.00") == Decimal("24000.00")


def test_m3_rights_come_before_the_400(flag_app, admin, as_user):
    """A caller without the budget who sends the flag on a client payment gets today's 403,
    not a 400 that tells them what the row is."""
    pid = _project(flag_app, "15000.00", "Golden M3")
    doc = _facture(admin, flag_app, pid, "4000.00")
    client = _client_row(admin, pid, doc)
    denied = _flag(as_user("manager"), pid, client["id"], True, expect=403)
    assert denied.get("error") != "not_bank_money_not_allowed"
    assert "only visible to the company admin" in denied["message"]
    _flag(as_user("member"), pid, client["id"], True, expect=403)


def test_g19_cents_both_kinds_on_one_site_and_g21_the_flagged_row_deleted(flag_app, admin):
    """po.md §14.8 G19 and G21 (the Tech Lead's M2 case, with cents)."""
    pid = _project(flag_app, "50000.00", "Golden G19")
    flagged = _invoice(admin, pid, "released_funds", "1234.56", not_bank_money=True)
    _invoice(admin, pid, "released_funds", "2000.10")
    assert _remaining(admin, pid, "50000.00") == Decimal("47999.90")
    meta = _listing(admin, pid)
    assert meta["bank_credit_drawn_count"] == 1  # "1 lần giải ngân"
    assert eur(meta["bank_credit_manual_total"]) == Decimal("3234.66") and meta["bank_credit_manual_count"] == 2
    assert eur(meta["bank_credit_manual_drawn_total"]) == Decimal("2000.10")
    assert meta["bank_credit_manual_drawn_count"] == 1
    assert eur(meta["bank_credit_manual_not_bank_total"]) == Decimal("1234.56")
    assert meta["bank_credit_manual_not_bank_count"] == 1

    admin.call("DELETE", f"/api/v1/projects/{pid}/invoices/{flagged['id']}", expect=204)
    assert _remaining(admin, pid, "50000.00") == Decimal("47999.90")  # G21
    meta = _listing(admin, pid)
    assert eur(meta["bank_credit_manual_not_bank_total"]) == ZERO
    assert meta["bank_credit_manual_not_bank_count"] == 0
