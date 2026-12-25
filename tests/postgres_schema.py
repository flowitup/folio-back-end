"""The schema for a test database: the migrations on Postgres, ``create_all`` on SQLite.

Production's schema comes from the migrations. ``create_all`` is only the fast stand-in for SQLite: it leaves out the
rules that live in the migrations alone, and it cannot build every model on Postgres.
"""

from __future__ import annotations

import pathlib

from sqlalchemy import text

_MIGRATIONS = pathlib.Path(__file__).parents[1] / "migrations"


def alembic_cfg(url: str):
    from alembic.config import Config

    cfg = Config(str(_MIGRATIONS / "alembic.ini"))
    cfg.set_main_option("script_location", str(_MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def create_schema(db, revision: str = "head") -> None:
    """Build the schema of the current app's database. A Postgres one is emptied first."""
    url = db.engine.url
    if url.get_backend_name() != "postgresql":
        db.create_all()
        return
    if not (url.database or "").endswith("_test"):
        raise RuntimeError(f"'{url.database}' would be emptied: use a scratch database whose name ends in _test")

    from alembic import command

    db.session.execute(text("DROP SCHEMA public CASCADE"))
    db.session.execute(text("CREATE SCHEMA public"))
    db.session.commit()
    command.upgrade(alembic_cfg(url.render_as_string(hide_password=False)), revision)
