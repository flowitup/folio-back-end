"""API tests for the weekly labor plan (planned vs actual per day)."""

from __future__ import annotations

import pytest

from tests.api.test_labor_api_endpoints import _auth, admin_token, labor_app, labor_client  # noqa: F401


@pytest.fixture(autouse=True)
def _wire(labor_app):  # noqa: F811
    from app import db
    from app.application.labor.labor_week_plan_usecases import LaborWeekPlanUseCases
    from app.infrastructure.adapters.sqlalchemy_labor_week_plan import SQLAlchemyLaborWeekPlanRepository
    from wiring import get_container

    with labor_app.app_context():
        get_container().labor_week_plan_usecases = LaborWeekPlanUseCases(SQLAlchemyLaborWeekPlanRepository(db.session))
    yield


def _url(app, suffix=""):
    return f"/api/v1/projects/{app._test_project_id}/labor-week-plan{suffix}"


def _create(client, app, token, **body):
    body.setdefault("date", "2026-12-14")
    body.setdefault("planned", "Làm khung cửa")
    return client.post(_url(app), json=body, headers=_auth(token))


def test_create_list_update_delete(labor_client, labor_app, admin_token):  # noqa: F811
    r = _create(labor_client, labor_app, admin_token)
    assert r.status_code == 201, r.get_data(as_text=True)
    item = r.get_json()
    assert item["status"] == "planned" and item["position"] == 0

    r2 = _create(labor_client, labor_app, admin_token, planned="Làm VMC")
    assert r2.get_json()["position"] == 1

    listed = labor_client.get(_url(labor_app) + "?from=2026-12-14&to=2026-12-19", headers=_auth(admin_token))
    assert listed.status_code == 200
    assert [i["planned"] for i in listed.get_json()["items"]] == ["Làm khung cửa", "Làm VMC"]

    p = labor_client.patch(
        _url(labor_app, "/" + item["id"]),
        json={"actual": " 2 cái ", "status": "partial", "reason_code": "materials", "reason_note": "Thiếu gỗ"},
        headers=_auth(admin_token),
    )
    assert p.status_code == 200
    body = p.get_json()
    assert body["actual"] == "2 cái" and body["status"] == "partial" and body["reason_code"] == "materials"

    moved = labor_client.patch(
        _url(labor_app, "/" + item["id"]), json={"date": "2026-12-21"}, headers=_auth(admin_token)
    )
    assert moved.get_json()["date"] == "2026-12-21"

    d = labor_client.delete(_url(labor_app, "/" + item["id"]), headers=_auth(admin_token))
    assert d.status_code == 200
    again = labor_client.delete(_url(labor_app, "/" + item["id"]), headers=_auth(admin_token))
    assert again.status_code == 404


def test_validation(labor_client, labor_app, admin_token):  # noqa: F811
    assert _create(labor_client, labor_app, admin_token, planned="  ").status_code == 400
    assert _create(labor_client, labor_app, admin_token, status="bogus").status_code == 400
    assert _create(labor_client, labor_app, admin_token, reason_code="bogus").status_code == 400
    assert _create(labor_client, labor_app, admin_token, worker_ids=["not-a-uuid"]).status_code == 400
    ok = _create(labor_client, labor_app, admin_token, planned="", unplanned=True, actual="Làm tiếp khung cửa")
    assert ok.status_code == 201 and ok.get_json()["unplanned"] is True
    too_long = labor_client.get(_url(labor_app) + "?from=2026-01-01&to=2026-12-31", headers=_auth(admin_token))
    assert too_long.status_code == 400
