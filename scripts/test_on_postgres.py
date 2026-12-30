#!/usr/bin/env python3
"""Run the tests that need a real Postgres, each file on its own empty database.

pytest runs on SQLite and skips these: migrations, row locks, cascades, Postgres-only SQL. They are the test files that
read TEST_DATABASE_URL. Here a skipped test is a failure, or they would stop running again without anyone noticing.

    uv run python scripts/test_on_postgres.py                 # all of them
    uv run python scripts/test_on_postgres.py tests/migrations/test_ops_flag_migration.py

PG_URL is the server, without a database name. The default is the one that folio-front-end's scripts/e2e/stack.sh starts.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
PG_URL = os.environ.get("PG_URL", "postgresql://folio:folio@localhost:55432").rstrip("/")


def run_sql(statement: str) -> None:
    connection = psycopg2.connect(f"{PG_URL}/postgres")
    connection.autocommit = True
    try:
        connection.cursor().execute(statement)
    finally:
        connection.close()


def run_file(number: int, path: str) -> bool:
    # Tests that empty the database accept only a name that ends in _test.
    database = f"folio_{os.getpid()}_{number}_test"
    run_sql(f"CREATE DATABASE {database}")
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "FLASK_ENV")}
    env["TEST_DATABASE_URL"] = f"{PG_URL}/{database}"
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.xml"
        command = [sys.executable, "-m", "pytest", path, "-q", "-rs", "--tb=short", "-p", "no:cacheprovider"]
        done = subprocess.run(
            [*command, f"--junitxml={report}"],
            cwd=ROOT,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        suite = ET.parse(report).getroot().find("testsuite") if report.exists() else None
    run_sql(f"DROP DATABASE {database} WITH (FORCE)")

    counts = {k: int(suite.get(k, 0)) if suite is not None else 0 for k in ("tests", "failures", "errors", "skipped")}
    passed = done.returncode == 0 and counts["tests"] > 0 and counts["skipped"] == 0
    print(
        f"{'ok    ' if passed else 'FAILED'} {path}: {counts['tests']} tests, {counts['skipped']} skipped", flush=True
    )
    if not passed:
        print(done.stdout, flush=True)
    return passed


def postgres_files() -> list[str]:
    return sorted(
        str(path.relative_to(ROOT))
        for path in (ROOT / "tests").rglob("test_*.py")
        if "TEST_DATABASE_URL" in path.read_text(encoding="utf-8")
    )


def main() -> int:
    files = sys.argv[1:] or postgres_files()
    with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
        results = list(pool.map(run_file, range(len(files)), files))
    print(f"{sum(results)} of {len(results)} files passed")
    return 0 if files and all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
