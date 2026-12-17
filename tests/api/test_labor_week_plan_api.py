"""API tests for the weekly labor plan v2 (multi-day tasks, a quantity per day, a hand-set rating)."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.infrastructure.database.models import ProjectModel, UserModel
from tests.auth_login_helper import mint_access_token
from tests.company_tenancy_helper import company_for_projects, seed_company_tenancy

MON = "2026-12-14"
TUE = "2026-12-15"
WED = "2026-12-16"
THU = "2026-12-17"
SAT = "2026-12-19"
NEXT_MON = "2026-12-21"


@pytest.fixture(scope="module")
def plan_app():
    from sqlalchemy import text

    from app import create_app, db
    from config import TestingConfig

    class PlanTestConfig(TestingConfig):
        JWT_TOKEN_LOCATION = ["headers", "cookies"]
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    test_app = create_app(PlanTestConfig)

    with test_app.app_context():
        db.create_all()
        admin = UserModel(email="plan_admin@test.com", is_active=True)
        member = UserModel(email="plan_member@test.com", is_active=True)
        outsider = UserModel(email="plan_outsider@test.com", is_active=True)
        db.session.add_all([admin, member, outsider])
        db.session.flush()
        company_id = company_for_projects(db.session, admin.id)
        project = ProjectModel(name="Plan P", owner_id=admin.id, company_id=company_id)
        other = ProjectModel(name="Plan Q", owner_id=admin.id, company_id=company_id)
        db.session.add_all([project, other])
        db.session.flush()
        db.session.execute(
            text("INSERT INTO user_projects (user_id, project_id, assigned_at) VALUES (:uid, :pid, :at)"),
            {"uid": str(member.id), "pid": str(project.id), "at": datetime.now(timezone.utc)},
        )
        db.session.commit()
        test_app._project_id = str(project.id)
        test_app._other_project_id = str(other.id)
        roles = {admin.id: "admin", member.id: "member"}

    seed_company_tenancy(test_app, roles=roles)
    yield test_app

    with test_app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture(scope="module")
def client(plan_app):
    return plan_app.test_client()


@pytest.fixture(scope="module")
def admin_h(client):
    return {"Authorization": f"Bearer {mint_access_token(client, 'plan_admin@test.com')}"}


@pytest.fixture(scope="module")
def member_h(client):
    return {"Authorization": f"Bearer {mint_access_token(client, 'plan_member@test.com')}"}


@pytest.fixture(scope="module")
def outsider_h(client):
    return {"Authorization": f"Bearer {mint_access_token(client, 'plan_outsider@test.com')}"}


def _url(app, suffix="", project=None):
    return f"/api/v1/projects/{project or app._project_id}/labor-week-plan{suffix}"


def _create(client, app, headers, **body):
    body.setdefault("start_date", MON)
    body.setdefault("title", "Lắp cửa")
    return client.post(_url(app), json=body, headers=headers)


def _task(client, app, headers, **body) -> dict:
    r = _create(client, app, headers, **body)
    assert r.status_code == 201, r.get_data(as_text=True)
    return r.get_json()


def _patch(client, app, headers, item, **body):
    return client.patch(_url(app, "/" + item["id"]), json=body, headers=headers)


def _log(client, app, headers, item, day, **body):
    return client.put(_url(app, f"/{item['id']}/entries/{day}"), json=body, headers=headers)


def _list(client, app, headers, date_from=MON, date_to=SAT):
    r = client.get(_url(app) + f"?from={date_from}&to={date_to}", headers=headers)
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def _dates(item) -> list[str]:
    return [e["date"] for e in item["entries"]]


# ---- Create ----


def test_create_makes_one_entry_per_planned_day(client, plan_app, admin_h):
    item = _task(
        client, plan_app, admin_h, planned_days=2, qty_planned=5, unit="cửa", group="doors", title="  Lắp cửa tầng 1 "
    )
    assert item["title"] == "Lắp cửa tầng 1"
    assert item["kind"] == "site" and item["status"] == "unrated"
    assert item["planned_days"] == 2 and item["qty_planned"] == 5 and item["unit"] == "cửa"
    assert item["group"] == "doors"
    assert _dates(item) == [MON, TUE]
    assert item["qty_actual_total"] is None and item["over_plan"] is False


def test_create_without_duration_is_a_one_day_task_and_sundays_are_skipped(client, plan_app, admin_h):
    one = _task(client, plan_app, admin_h, title="Sơn")
    assert _dates(one) == [MON] and one["planned_days"] is None and one["qty_planned"] is None
    spanning = _task(client, plan_app, admin_h, title="Ốp lát", start_date="2026-12-18", planned_days=3)
    assert _dates(spanning) == ["2026-12-18", SAT, NEXT_MON]


def test_create_validation(client, plan_app, admin_h):
    assert _create(client, plan_app, admin_h, title="   ").status_code == 400
    assert _create(client, plan_app, admin_h, kind="bogus").status_code == 400
    assert _create(client, plan_app, admin_h, start_date="14/12/2026").status_code == 400
    assert _create(client, plan_app, admin_h, planned_days=0).status_code == 400
    assert _create(client, plan_app, admin_h, qty_planned=-1).status_code == 400
    assert _create(client, plan_app, admin_h, worker_ids=["not-a-uuid"]).status_code == 400


# ---- Per-day quantities, total, star ----


def test_daily_quantities_sum_and_star(client, plan_app, admin_h):
    item = _task(client, plan_app, admin_h, planned_days=2, qty_planned=5, unit="cửa")
    r = _log(client, plan_app, admin_h, item, MON, qty_actual=2)
    assert r.status_code == 200, r.get_data(as_text=True)
    r = _log(client, plan_app, admin_h, item, TUE, qty_actual=1, reason_code="materials", reason_note=" Thiếu bản lề ")
    body = r.get_json()
    assert body["qty_actual_total"] == 3 and body["over_plan"] is False
    tue = body["entries"][1]
    assert tue["reason_code"] == "materials" and tue["reason_note"] == "Thiếu bản lề"

    # "Thêm ngày": logging a date the task does not have yet adds the day.
    r = _log(client, plan_app, admin_h, item, WED)
    assert _dates(r.get_json()) == [MON, TUE, WED]
    body = _log(client, plan_app, admin_h, item, WED, qty_actual=3.5, note="Xong sớm").get_json()
    assert body["qty_actual_total"] == 6.5
    assert body["over_plan"] is True  # 6.5 / 5: the star
    assert body["entries"][2]["note"] == "Xong sớm"

    # A change that names only one field leaves the others alone; null clears.
    body = _log(client, plan_app, admin_h, item, WED, qty_actual=None).get_json()
    assert body["entries"][2]["qty_actual"] is None and body["entries"][2]["note"] == "Xong sớm"
    assert body["qty_actual_total"] == 3 and body["over_plan"] is False

    assert _log(client, plan_app, admin_h, item, MON, qty_actual=-2).status_code == 400
    assert _log(client, plan_app, admin_h, item, MON, reason_code="bogus").status_code == 400
    assert _log(client, plan_app, admin_h, item, "nope", qty_actual=1).status_code == 400


def test_exactly_the_plan_is_not_a_star(client, plan_app, admin_h):
    item = _task(client, plan_app, admin_h, qty_planned=5, unit="cửa")
    assert _log(client, plan_app, admin_h, item, MON, qty_actual=5).get_json()["over_plan"] is False
    assert _log(client, plan_app, admin_h, item, MON, qty_actual=5.001).get_json()["over_plan"] is True


def test_remove_a_day_and_keep_at_least_one(client, plan_app, admin_h):
    item = _task(client, plan_app, admin_h, planned_days=2)
    r = client.delete(_url(plan_app, f"/{item['id']}/entries/{MON}"), headers=admin_h)
    assert r.status_code == 200
    body = r.get_json()
    # The task starts on its first remaining day.
    assert _dates(body) == [TUE] and body["start_date"] == TUE
    assert client.delete(_url(plan_app, f"/{item['id']}/entries/{TUE}"), headers=admin_h).status_code == 400
    assert client.delete(_url(plan_app, f"/{item['id']}/entries/{WED}"), headers=admin_h).status_code == 404


def test_shift_pushes_days_from_a_date_and_keeps_what_was_logged(client, plan_app, admin_h):
    item = _task(client, plan_app, admin_h, start_date=THU, planned_days=3)  # Thu, Fri, Sat
    _log(client, plan_app, admin_h, item, "2026-12-18", qty_actual=4)
    r = client.post(_url(plan_app, f"/{item['id']}/shift"), json={"from_date": "2026-12-18"}, headers=admin_h)
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    # Friday -> Saturday, Saturday -> Monday (Sunday skipped); Thursday stays.
    assert _dates(body) == [THU, SAT, NEXT_MON]
    assert body["entries"][1]["qty_actual"] == 4

    whole = client.post(_url(plan_app, f"/{item['id']}/shift"), json={"from_date": THU}, headers=admin_h).get_json()
    assert whole["start_date"] == "2026-12-18"


def test_moving_the_start_moves_every_day(client, plan_app, admin_h):
    item = _task(client, plan_app, admin_h, planned_days=2)
    _log(client, plan_app, admin_h, item, TUE, qty_actual=2)
    body = _patch(client, plan_app, admin_h, item, start_date=WED).get_json()
    assert _dates(body) == [WED, THU] and body["start_date"] == WED
    assert body["entries"][1]["qty_actual"] == 2


# ---- Rating ----


def test_rating_is_set_by_hand_and_reasons_are_required(client, plan_app, admin_h):
    item = _task(client, plan_app, admin_h, qty_planned=5, unit="cửa")
    # Doing more than planned never rates the task by itself.
    assert _log(client, plan_app, admin_h, item, MON, qty_actual=9).get_json()["status"] == "unrated"

    for status in ("acceptable", "not_achieved"):
        # Back to "not rated" (which drops the reason), then the rating alone is refused.
        _patch(client, plan_app, admin_h, item, status="unrated")
        assert _patch(client, plan_app, admin_h, item, status=status).status_code == 400
        ok = _patch(client, plan_app, admin_h, item, status=status, reason_code="materials")
        assert ok.status_code == 200, ok.get_data(as_text=True)
        assert ok.get_json()["status"] == status and ok.get_json()["reason_code"] == "materials"
        # "other" explains nothing without a note.
        assert (
            _patch(client, plan_app, admin_h, item, status=status, reason_code="other", reason_note=" ").status_code
            == 400
        )
        noted = _patch(client, plan_app, admin_h, item, status=status, reason_code="other", reason_note="Chờ thợ điện")
        assert noted.get_json()["reason_note"] == "Chờ thợ điện"
        # The reason cannot be taken away while the rating needs one.
        assert _patch(client, plan_app, admin_h, item, reason_code=None).status_code == 400

    achieved = _patch(client, plan_app, admin_h, item, status="achieved").get_json()
    assert achieved["status"] == "achieved" and achieved["reason_code"] is None and achieved["reason_note"] is None
    skipped = _patch(client, plan_app, admin_h, item, status="skipped").get_json()
    assert skipped["status"] == "skipped"
    assert _patch(client, plan_app, admin_h, item, status="unrated").get_json()["status"] == "unrated"
    assert _patch(client, plan_app, admin_h, item, status="done").status_code == 400

    # An edit that does not touch the rating is not held up by it.
    assert _patch(client, plan_app, admin_h, item, title="Lắp cửa tầng 2").get_json()["title"] == "Lắp cửa tầng 2"


# ---- Owner tasks ("Việc của tôi") ----


def test_owner_task_is_only_done_or_not_done(client, plan_app, admin_h):
    assert _create(client, plan_app, admin_h, kind="owner", title="Đi stock", qty_planned=3).status_code == 400
    assert _create(client, plan_app, admin_h, kind="owner", title="Đi stock", unit="cái").status_code == 400
    item = _task(client, plan_app, admin_h, kind="owner", title="Đi stock đồ")
    assert item["kind"] == "owner" and item["qty_planned"] is None and _dates(item) == [MON]

    assert _patch(client, plan_app, admin_h, item, status="achieved").get_json()["status"] == "achieved"
    assert _patch(client, plan_app, admin_h, item, status="unrated").get_json()["status"] == "unrated"
    for status in ("acceptable", "not_achieved", "skipped"):
        assert (
            _patch(client, plan_app, admin_h, item, status=status, reason_code="other", reason_note="x").status_code
            == 400
        )
    assert _patch(client, plan_app, admin_h, item, qty_planned=2).status_code == 400
    assert _log(client, plan_app, admin_h, item, MON, qty_actual=1).status_code == 400
    assert _log(client, plan_app, admin_h, item, MON, note="Đã mua").status_code == 200


# ---- List ----


def test_list_returns_tasks_touching_the_range_with_all_their_days(client, plan_app, admin_h):
    item = _task(client, plan_app, admin_h, title="Việc kéo dài", start_date=SAT, planned_days=2, group="Mái tôn")
    _log(client, plan_app, admin_h, item, SAT, qty_actual=1)
    _log(client, plan_app, admin_h, item, NEXT_MON, qty_actual=2)

    # The week after: the task shows because one of its days is in it, with every day and the full total.
    listed = _list(client, plan_app, admin_h, NEXT_MON, "2026-12-26")
    found = [i for i in listed["items"] if i["id"] == item["id"]]
    assert len(found) == 1 and _dates(found[0]) == [SAT, NEXT_MON] and found[0]["qty_actual_total"] == 3
    # A week it never touches does not list it.
    assert all(i["id"] != item["id"] for i in _list(client, plan_app, admin_h, "2026-12-28", "2027-01-02")["items"])
    # The groups in use come with the list, so a group the user added is offered again.
    assert "Mái tôn" in listed["groups"] and "doors" in listed["groups"]

    starts = [i["start_date"] for i in _list(client, plan_app, admin_h)["items"]]
    assert starts == sorted(starts)

    too_long = client.get(_url(plan_app) + "?from=2026-01-01&to=2026-12-31", headers=admin_h)
    assert too_long.status_code == 400
    assert client.get(_url(plan_app) + "?from=x&to=y", headers=admin_h).status_code == 400


def test_update_delete_and_other_project(client, plan_app, admin_h):
    w1, w2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    item = _task(client, plan_app, admin_h, worker_ids=[w1, w1, w2])
    assert item["worker_ids"] == [w1, w2]
    body = _patch(
        client, plan_app, admin_h, item, qty_planned=12.5, unit=" m² ", group="paint", planned_days=3
    ).get_json()
    assert body["qty_planned"] == 12.5 and body["unit"] == "m²" and body["group"] == "paint"
    # The planned duration is what was foreseen: changing it does not add or remove days.
    assert body["planned_days"] == 3 and _dates(body) == [MON]
    cleared = _patch(client, plan_app, admin_h, item, qty_planned=None, unit=None, group=None).get_json()
    assert cleared["qty_planned"] is None and cleared["unit"] is None and cleared["group"] is None

    # Through another project of the same company the task does not exist.
    other = plan_app._other_project_id
    assert (
        client.patch(_url(plan_app, "/" + item["id"], other), json={"title": "x"}, headers=admin_h).status_code == 404
    )
    assert (
        client.put(_url(plan_app, f"/{item['id']}/entries/{MON}", other), json={}, headers=admin_h).status_code == 404
    )
    assert client.delete(_url(plan_app, "/" + item["id"], other), headers=admin_h).status_code == 404

    assert client.delete(_url(plan_app, "/" + item["id"]), headers=admin_h).status_code == 200
    assert client.delete(_url(plan_app, "/" + item["id"]), headers=admin_h).status_code == 404
    assert _log(client, plan_app, admin_h, item, MON, qty_actual=1).status_code == 404


def test_deleting_a_task_deletes_its_days(client, plan_app, admin_h):
    from app import db
    from app.infrastructure.database.models import LaborWeekPlanEntryModel

    item = _task(client, plan_app, admin_h, planned_days=3)
    with plan_app.app_context():
        assert db.session.query(LaborWeekPlanEntryModel).filter_by(item_id=UUID(item["id"])).count() == 3
    client.delete(_url(plan_app, "/" + item["id"]), headers=admin_h)
    with plan_app.app_context():
        assert db.session.query(LaborWeekPlanEntryModel).filter_by(item_id=UUID(item["id"])).count() == 0


# ---- Permissions (as v1: project:read reads, project:manage_labor writes) ----


def test_a_member_reads_but_does_not_write(client, plan_app, admin_h, member_h):
    item = _task(client, plan_app, admin_h, title="Chỉ đọc")
    assert any(i["id"] == item["id"] for i in _list(client, plan_app, member_h)["items"])
    assert _create(client, plan_app, member_h).status_code == 403
    assert _patch(client, plan_app, member_h, item, status="achieved").status_code == 403
    assert _log(client, plan_app, member_h, item, MON, qty_actual=1).status_code == 403
    assert client.delete(_url(plan_app, f"/{item['id']}/entries/{MON}"), headers=member_h).status_code == 403
    assert (
        client.post(_url(plan_app, f"/{item['id']}/shift"), json={"from_date": MON}, headers=member_h).status_code
        == 403
    )
    assert client.delete(_url(plan_app, "/" + item["id"]), headers=member_h).status_code == 403


def test_an_outsider_and_an_anonymous_caller_see_nothing(client, plan_app, outsider_h):
    r = client.get(_url(plan_app) + f"?from={MON}&to={SAT}", headers=outsider_h)
    assert r.status_code in (403, 404)
    assert client.get(_url(plan_app) + f"?from={MON}&to={SAT}").status_code == 401
