"""D1, scope A: the owner's card asks the team to try chat and task assignment before the push.

"Thợ chỉ nhận tên và vai trò; admin và quản lý thấy như cũ. Team thử chat và giao việc trước khi
đẩy." Here, on the fully wired test app (chat on, tasks, analyses), the member account is linked
to a worker row of the site, so it is a worker of the site; the company admin is not. Both:

  - chat: list the channels, post in the site channel, read the other's message (names only, as
    before D1: the chat never carried an e-mail or a phone);
  - task assignment: pick a person from GET /members (by id, labelled by name or role), assign a
    task, read it back, unassign it;
  - the worker never receives another person's e-mail address or phone in those answers;
    the admin still reads every contact.

And the one extra route of the audit: an analysis' ``uploader_name`` falls back to the uploader's
e-mail or phone when the account has no name; a worker of the site gets the name only.
"""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timezone

import pytest
from werkzeug.datastructures import MultiDict

WORKER_PHONE = "+33600000071"
ADMIN_PHONE = "+33600000072"
TARGET_PHONE = "+33600000073"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def site(invitation_app):
    """The member account becomes a worker of the site (a worker row linked to it); each person has a phone."""
    from app import db
    from app.infrastructure.adapters.sqlalchemy_worker import SQLAlchemyWorkerRepository
    from app.infrastructure.database.models import UserModel, WorkerModel
    from app.infrastructure.database.models.associations import user_projects
    from wiring import get_container

    app = invitation_app
    container = get_container()
    saved_repo = container.worker_repository
    with app.app_context():
        if container.worker_repository is None:
            container.worker_repository = SQLAlchemyWorkerRepository(db.session)
        phones = {
            app._test_member_user_id: WORKER_PHONE,
            app._test_admin_user_id: ADMIN_PHONE,
            app._test_target_user_id: TARGET_PHONE,
        }
        saved_phones = {}
        for uid, phone in phones.items():
            user = db.session.get(UserModel, uuid.UUID(uid))
            saved_phones[uid] = user.phone
            user.phone = phone
        worker = WorkerModel(
            project_id=uuid.UUID(app._test_project_id),
            name="Thợ Member",
            daily_rate=100,
            user_id=uuid.UUID(app._test_member_user_id),
        )
        db.session.add(worker)
        # The shared fixture writes its assignment rows as dashed text, which the members route's typed
        # binds do not match on SQLite (Postgres has one spelling); the same rows, as the ORM writes them.
        project_uuid = uuid.UUID(app._test_project_id)
        assignees = [uuid.UUID(app._test_member_user_id), uuid.UUID(app._test_target_user_id)]
        for user_uuid in assignees:
            db.session.execute(
                user_projects.insert().values(
                    user_id=user_uuid, project_id=project_uuid, assigned_at=datetime.now(timezone.utc)
                )
            )
        db.session.commit()
        worker_id = worker.id
    yield app
    with app.app_context():
        db.session.query(WorkerModel).filter_by(id=worker_id).delete()
        db.session.execute(
            user_projects.delete().where(
                user_projects.c.project_id == project_uuid, user_projects.c.user_id.in_(assignees)
            )
        )
        for uid, phone in saved_phones.items():
            db.session.get(UserModel, uuid.UUID(uid)).phone = phone
        db.session.commit()
    container.worker_repository = saved_repo


@pytest.fixture
def worker_token(inv_client, site):
    from tests.auth_login_helper import mint_access_token

    return mint_access_token(inv_client, site._test_member_email)


@pytest.fixture
def boss_token(inv_client, site):
    from tests.auth_login_helper import mint_access_token

    return mint_access_token(inv_client, site._test_admin_email)


@pytest.fixture
def colleague_token(inv_client, site):
    """target_user: a plain member of the site, not linked to a worker row (scope A: unchanged)."""
    from tests.auth_login_helper import mint_access_token

    return mint_access_token(inv_client, site._test_target_user_email)


def _others_contacts(app, own_user_id: str) -> list[str]:
    contacts = {
        app._test_member_user_id: [app._test_member_email, WORKER_PHONE],
        app._test_admin_user_id: [app._test_admin_email, ADMIN_PHONE],
        app._test_target_user_id: [app._test_target_user_email, TARGET_PHONE],
    }
    return [c for uid, values in contacts.items() if uid != own_user_id for c in values]


def _assert_no_other_contact(app, own_user_id: str, *responses) -> None:
    for resp in responses:
        text = resp.get_data(as_text=True)
        for contact in _others_contacts(app, own_user_id):
            assert contact not in text, f"{resp.request.path} hands a worker another person's contact"


def _members(client, app, token) -> list[dict]:
    resp = client.get(f"/api/v1/projects/{app._test_project_id}/members", headers=_auth(token))
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["members"]


def _same_id(a: str, b: str) -> bool:
    return str(a).replace("-", "") == str(b).replace("-", "")


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------


def test_chat_between_a_worker_and_the_admin(inv_client, site, worker_token, boss_token):
    key = f"project:{site._test_project_id}"

    for token in (worker_token, boss_token):
        channels = inv_client.get("/api/v1/chat/channels", headers=_auth(token))
        assert channels.status_code == 200
        assert key in [c["key"] for c in channels.get_json()["items"]]

    sent = inv_client.post(
        f"/api/v1/chat/channels/{key}/messages", json={"body": "Chiều nay xong phần trát"}, headers=_auth(worker_token)
    )
    assert sent.status_code == 201, sent.get_data(as_text=True)

    seen_by_admin = inv_client.get(f"/api/v1/chat/channels/{key}/messages", headers=_auth(boss_token))
    assert seen_by_admin.status_code == 200
    assert seen_by_admin.get_json()["items"][-1]["body"] == "Chiều nay xong phần trát"
    assert seen_by_admin.get_json()["items"][-1]["mine"] is False

    reply = inv_client.post(
        f"/api/v1/chat/channels/{key}/messages", json={"body": "Ok, cảm ơn"}, headers=_auth(boss_token)
    )
    assert reply.status_code == 201

    page = inv_client.get(f"/api/v1/chat/channels/{key}/messages", headers=_auth(worker_token))
    assert page.status_code == 200
    body = page.get_json()
    assert [m["body"] for m in body["items"][-2:]] == ["Chiều nay xong phần trát", "Ok, cảm ơn"]
    # Every member of the channel is named; no member row carries an e-mail or a phone key.
    assert body["members"] and all(m["name"] for m in body["members"])
    assert all(set(m) <= {"id", "name", "last_read_at", "state"} for m in body["members"])

    channels = inv_client.get("/api/v1/chat/channels", headers=_auth(worker_token))
    _assert_no_other_contact(site, site._test_member_user_id, page, channels)


# ---------------------------------------------------------------------------
# Task assignment
# ---------------------------------------------------------------------------


def test_the_admin_assigns_a_task_to_a_worker_and_unassigns_it(inv_client, site, worker_token, boss_token):
    pid = site._test_project_id

    # The admin's picker still has every contact (unchanged).
    boss_view = {m["user_id"].replace("-", ""): m for m in _members(inv_client, site, boss_token)}
    worker_row = boss_view[site._test_member_user_id.replace("-", "")]
    assert (worker_row["email"], worker_row["phone"]) == (site._test_member_email, WORKER_PHONE)

    created = inv_client.post(
        f"/api/v1/projects/{pid}/tasks",
        json={"title": "Trát tường tầng 2", "assignee_id": worker_row["user_id"]},
        headers=_auth(boss_token),
    )
    assert created.status_code == 201, created.get_data(as_text=True)
    task = created.get_json()
    assert _same_id(task["assignee_id"], site._test_member_user_id)

    # The worker sees the task as his, and can label every person his tasks name.
    listed = inv_client.get(f"/api/v1/projects/{pid}/tasks", headers=_auth(worker_token))
    assert listed.status_code == 200
    mine = next(t for t in listed.get_json()["tasks"] if t["id"] == task["id"])
    assert _same_id(mine["assignee_id"], site._test_member_user_id)
    members_resp = inv_client.get(f"/api/v1/projects/{pid}/members", headers=_auth(worker_token))
    by_id = {m["user_id"].replace("-", ""): m for m in members_resp.get_json()["members"]}
    for person in (mine["assignee_id"], mine["created_by"]):
        row = by_id[person.replace("-", "")]
        assert row["display_name"] or row["role_name"]
    own = by_id[site._test_member_user_id.replace("-", "")]
    assert (own["email"], own["phone"]) == (site._test_member_email, WORKER_PHONE)
    assert all(
        m["email"] is None and m["phone"] is None for uid, m in by_id.items() if uid != own["user_id"].replace("-", "")
    )
    one = inv_client.get(f"/api/v1/tasks/{task['id']}", headers=_auth(worker_token))
    assert one.status_code == 200
    # (GET /notifications reads with Postgres-only SQL: checked live on the shared database instead.)
    _assert_no_other_contact(site, site._test_member_user_id, listed, members_resp, one)

    unassigned = inv_client.put(f"/api/v1/tasks/{task['id']}", json={"assignee_id": None}, headers=_auth(boss_token))
    assert unassigned.status_code == 200, unassigned.get_data(as_text=True)
    assert unassigned.get_json()["assignee_id"] is None
    assert inv_client.delete(f"/api/v1/tasks/{task['id']}", headers=_auth(boss_token)).status_code == 204


def test_a_worker_assigns_a_task_to_a_colleague_picked_by_name_and_unassigns_it(inv_client, site, worker_token):
    pid = site._test_project_id
    members_resp = inv_client.get(f"/api/v1/projects/{pid}/members", headers=_auth(worker_token))
    colleague = next(m for m in members_resp.get_json()["members"] if m["display_name"] == "Target User")
    assert colleague["email"] is None and colleague["phone"] is None

    created = inv_client.post(
        f"/api/v1/projects/{pid}/tasks",
        json={"title": "Mang giàn giáo lên", "assignee_id": colleague["user_id"]},
        headers=_auth(worker_token),
    )
    assert created.status_code == 201, created.get_data(as_text=True)
    task_id = created.get_json()["id"]
    assert _same_id(created.get_json()["assignee_id"], site._test_target_user_id)

    unassigned = inv_client.put(f"/api/v1/tasks/{task_id}", json={"assignee_id": None}, headers=_auth(worker_token))
    assert unassigned.status_code == 200, unassigned.get_data(as_text=True)
    assert unassigned.get_json()["assignee_id"] is None
    _assert_no_other_contact(site, site._test_member_user_id, members_resp, created, unassigned)


# ---------------------------------------------------------------------------
# The extra route of the audit: an analysis names its uploader.
# ---------------------------------------------------------------------------


def _upload_analysis(client, project_id: str, token: str) -> str:
    data = MultiDict()
    data.add("file", (io.BytesIO(b"<html><body>Report</body></html>"), "report.html", "text/html"))
    data.add("title", "Báo cáo tuần")
    resp = client.post(
        f"/api/v1/projects/{project_id}/analyses", data=data, content_type="multipart/form-data", headers=_auth(token)
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()["id"]


def test_a_worker_reads_an_uploader_by_name_only(inv_client, site, worker_token, boss_token, colleague_token):
    """The admin has no display name: others read the e-mail as before, a worker of the site reads null."""
    pid = site._test_project_id
    analysis_id = _upload_analysis(inv_client, pid, boss_token)
    try:
        for token, expected in (
            (boss_token, site._test_admin_email),
            (colleague_token, site._test_admin_email),
            (worker_token, None),
        ):
            listed = inv_client.get(f"/api/v1/projects/{pid}/analyses", headers=_auth(token))
            assert listed.status_code == 200, listed.get_data(as_text=True)
            assert [a["uploader_name"] for a in listed.get_json()["items"]] == [expected]
            one = inv_client.get(f"/api/v1/projects/{pid}/analyses/{analysis_id}", headers=_auth(token))
            assert one.status_code == 200
            assert one.get_json()["uploader_name"] == expected
            if expected is None:
                _assert_no_other_contact(site, site._test_member_user_id, listed, one)
    finally:
        from app import db

        with site.app_context():
            db.session.execute(db.text("DELETE FROM project_analysis_tags"))
            db.session.execute(db.text("DELETE FROM project_analyses"))
            db.session.commit()


def test_a_named_uploader_keeps_the_name_for_a_worker(inv_client, site, worker_token, boss_token):
    from app import db
    from app.infrastructure.database.models import UserModel

    pid = site._test_project_id
    with site.app_context():
        db.session.get(UserModel, uuid.UUID(site._test_admin_user_id)).display_name = "Chị Chủ"
        db.session.commit()
    try:
        _upload_analysis(inv_client, pid, boss_token)
        listed = inv_client.get(f"/api/v1/projects/{pid}/analyses", headers=_auth(worker_token)).get_json()["items"]
        assert [a["uploader_name"] for a in listed] == ["Chị Chủ"]
    finally:
        with site.app_context():
            db.session.get(UserModel, uuid.UUID(site._test_admin_user_id)).display_name = None
            db.session.execute(db.text("DELETE FROM project_analysis_tags"))
            db.session.execute(db.text("DELETE FROM project_analyses"))
            db.session.commit()
