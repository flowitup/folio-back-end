"""Postgres-only: Alembic round-trip for migration b9e3f4a5c6d7 (weekly plan v2).

Covers:
  - upgrade turns every v1 row (one job on one day) into a one-day task with
    one entry on its date carrying the old free-text ``actual`` as ``note``;
  - the status becomes the rating: done -> achieved, partial -> acceptable,
    skipped -> skipped, planned -> unrated; the reason stays on the task;
  - an "unplanned" v1 row without a text gets a title;
  - downgrade gives the v1 rows back (a multi-day v2 task collapses to its
    start date, ``not_achieved`` reads as ``partial``).

Skipped unless TEST_DATABASE_URL (or DATABASE_URL) points at a real Postgres —
same pattern as tests/migrations/test_ops_flag_migration.py.
"""

from __future__ import annotations

import os
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.requires_postgres

_DB_URL = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL", "sqlite:///:memory:")
if "postgresql" not in _DB_URL:
    pytest.skip("Postgres-only: migration test requires real Postgres", allow_module_level=True)

_PREVIOUS = "a7c1d2e3f4b5"
_TARGET = "b9e3f4a5c6d7"
_DAY = date(2026, 12, 14)

# (key, planned, actual, status, reason_code, reason_note, unplanned)
_V1_ROWS = [
    ("done", "Làm khung cửa", "Xong 2 cái", "done", None, None, False),
    ("partial", "Làm VMC", " 1/2 ", "partial", "materials", "Thiếu ống", False),
    ("skipped", "Sơn tầng 2", None, "skipped", "weather", None, False),
    ("planned", "Ốp lát", None, "planned", None, None, False),
    ("unplanned", "", "Dọn kho", "done", None, None, True),
]


@pytest.fixture(scope="module")
def alembic_cfg():
    import pathlib

    from alembic.config import Config

    migrations_dir = pathlib.Path(__file__).parents[2] / "migrations"
    cfg = Config(str(migrations_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(migrations_dir))
    cfg.set_main_option("sqlalchemy.url", _DB_URL)
    return cfg


@pytest.fixture(scope="module")
def migration_app():
    from app import create_app
    from config import TestingConfig

    class _PostgresMigrationConfig(TestingConfig):
        DATABASE_URL = _DB_URL

    return create_app(_PostgresMigrationConfig)


@pytest.fixture(scope="module")
def pg_engine():
    from sqlalchemy import create_engine

    engine = create_engine(_DB_URL, echo=False)
    yield engine
    engine.dispose()


def _run(app, fn, *args):
    with app.app_context():
        return fn(*args)


def _table_exists(conn, name: str) -> bool:
    return conn.execute(text("SELECT to_regclass(:n)"), {"n": name}).scalar() is not None


def _seed_v1(conn) -> dict:
    ids = {k: uuid4() for k in ("user", "company", "project")}
    conn.execute(
        text("INSERT INTO users (id, email, is_active) VALUES (:id, :email, TRUE)"),
        {"id": ids["user"], "email": f"plan-{ids['user'].hex[:8]}@migration-test.com"},
    )
    conn.execute(
        text(
            "INSERT INTO companies (id, legal_name, address, created_by, created_at, updated_at) "
            "VALUES (:id, 'Plan Migration Co', '1 rue', :u, NOW(), NOW())"
        ),
        {"id": ids["company"], "u": ids["user"]},
    )
    conn.execute(
        text("INSERT INTO projects (id, name, owner_id, company_id) VALUES (:id, 'Plan Migration P', :u, :c)"),
        {"id": ids["project"], "u": ids["user"], "c": ids["company"]},
    )
    for position, (key, planned, actual, status, reason_code, reason_note, unplanned) in enumerate(_V1_ROWS):
        ids[key] = uuid4()
        conn.execute(
            text(
                "INSERT INTO labor_week_plan_items "
                "(id, project_id, date, position, planned, actual, status, reason_code, reason_note, "
                " worker_ids, unplanned, created_at, updated_at) "
                "VALUES (:id, :p, :d, :pos, :planned, :actual, :status, :rc, :rn, '[]', :unplanned, NOW(), NOW())"
            ),
            {
                "id": ids[key],
                "p": ids["project"],
                "d": _DAY,
                "pos": position,
                "planned": planned,
                "actual": actual,
                "status": status,
                "rc": reason_code,
                "rn": reason_note,
                "unplanned": unplanned,
            },
        )
    return ids


def _cleanup(conn, ids: dict) -> None:
    conn.execute(text("DELETE FROM labor_week_plan_items WHERE project_id = :p"), {"p": ids["project"]})
    conn.execute(text("DELETE FROM projects WHERE id = :p"), {"p": ids["project"]})
    conn.execute(text("DELETE FROM companies WHERE id = :c"), {"c": ids["company"]})
    conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": ids["user"]})


def _v2(conn, item_id) -> dict:
    row = (
        conn.execute(
            text(
                "SELECT title, start_date, kind, status, reason_code, reason_note, planned_days, qty_planned, unit "
                "FROM labor_week_plan_items WHERE id = :id"
            ),
            {"id": item_id},
        )
        .mappings()
        .one()
    )
    entries = (
        conn.execute(
            text(
                "SELECT date, note, qty_actual, reason_code FROM labor_week_plan_entries WHERE item_id = :id ORDER BY date"
            ),
            {"id": item_id},
        )
        .mappings()
        .all()
    )
    return {**row, "entries": [dict(e) for e in entries]}


def _v1(conn, item_id) -> dict:
    return dict(
        conn.execute(
            text(
                "SELECT date, planned, actual, status, reason_code, unplanned FROM labor_week_plan_items WHERE id = :id"
            ),
            {"id": item_id},
        )
        .mappings()
        .one()
    )


def test_migration_b9e3f4a5c6d7_round_trip(alembic_cfg, pg_engine, migration_app):
    from alembic import command

    # Reach the pre-migration revision from either side (fresh database, or already at head).
    _run(migration_app, command.upgrade, alembic_cfg, _PREVIOUS)
    _run(migration_app, command.downgrade, alembic_cfg, _PREVIOUS)

    with pg_engine.connect() as conn:
        assert not _table_exists(conn, "labor_week_plan_entries")
        ids = _seed_v1(conn)
        conn.commit()

    try:
        _run(migration_app, command.upgrade, alembic_cfg, _TARGET)

        with pg_engine.connect() as conn:
            expected_status = {
                "done": "achieved",
                "partial": "acceptable",
                "skipped": "skipped",
                "planned": "unrated",
                "unplanned": "achieved",
            }
            for key, status in expected_status.items():
                task = _v2(conn, ids[key])
                assert task["status"] == status, key
                assert task["kind"] == "site" and task["start_date"] == _DAY
                assert task["planned_days"] is None and task["qty_planned"] is None and task["unit"] is None
                # Exactly one day, on the old row's date, without a quantity.
                assert [e["date"] for e in task["entries"]] == [_DAY], key
                assert task["entries"][0]["qty_actual"] is None and task["entries"][0]["reason_code"] is None

            assert _v2(conn, ids["done"])["title"] == "Làm khung cửa"
            assert _v2(conn, ids["done"])["entries"][0]["note"] == "Xong 2 cái"
            partial = _v2(conn, ids["partial"])
            assert partial["entries"][0]["note"] == "1/2"
            # Why it was not done as planned stays on the task (the rating's reason).
            assert partial["reason_code"] == "materials" and partial["reason_note"] == "Thiếu ống"
            assert _v2(conn, ids["skipped"])["reason_code"] == "weather"
            assert _v2(conn, ids["skipped"])["entries"][0]["note"] is None
            # A v1 "unplanned" row had no planned text: what was done names the task.
            assert _v2(conn, ids["unplanned"])["title"] == "Dọn kho"

            # v2 activity before a rollback: a second day with a quantity, a v2-only rating, an edited note.
            conn.execute(
                text("INSERT INTO labor_week_plan_entries (id, item_id, date, qty_actual) VALUES (:id, :item, :d, 3)"),
                {"id": uuid4(), "item": ids["planned"], "d": date(2026, 12, 15)},
            )
            conn.execute(
                text("UPDATE labor_week_plan_items SET status = 'not_achieved', qty_planned = 5 WHERE id = :id"),
                {"id": ids["planned"]},
            )
            conn.execute(
                text("UPDATE labor_week_plan_entries SET note = 'Xong 3 cái' WHERE item_id = :id"), {"id": ids["done"]}
            )
            conn.commit()

        _run(migration_app, command.downgrade, alembic_cfg, _PREVIOUS)

        with pg_engine.connect() as conn:
            assert not _table_exists(conn, "labor_week_plan_entries")
            done = _v1(conn, ids["done"])
            assert done == {
                "date": _DAY,
                "planned": "Làm khung cửa",
                "actual": "Xong 3 cái",
                "status": "done",
                "reason_code": None,
                "unplanned": False,
            }
            assert _v1(conn, ids["partial"])["status"] == "partial"
            assert _v1(conn, ids["partial"])["reason_code"] == "materials"
            assert _v1(conn, ids["skipped"])["status"] == "skipped"
            # The multi-day task is one row again, on its start date; not_achieved reads as partial.
            collapsed = _v1(conn, ids["planned"])
            assert collapsed["date"] == _DAY and collapsed["status"] == "partial"
            assert _v1(conn, ids["unplanned"])["unplanned"] is True

        # And forward again: the same conversion on the restored rows.
        _run(migration_app, command.upgrade, alembic_cfg, _TARGET)
        with pg_engine.connect() as conn:
            assert _v2(conn, ids["done"])["entries"][0]["note"] == "Xong 3 cái"
            assert _v2(conn, ids["partial"])["status"] == "acceptable"
    finally:
        with pg_engine.connect() as conn:
            _cleanup(conn, ids)
            conn.commit()

    _run(migration_app, command.upgrade, alembic_cfg, "head")
