#!/usr/bin/env python3
"""Fail when a test was skipped in this job and no other job runs it.

uv run pytest --junitxml=pytest.xml
uv run python scripts/check_skips.py pytest.xml
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter

from test_on_postgres import ROOT, postgres_files

# Test file -> why it is fine that no job runs its skipped test. Keep it short.
ALLOWED = {"tests/api/test_labor_export_endpoint.py": "rate limits are off in the test settings"}


def main() -> int:
    cases = list(ET.parse(sys.argv[1]).getroot().iter("testcase"))
    elsewhere = {*postgres_files(), *ALLOWED}
    nowhere: Counter[str] = Counter()
    for skipped in (s for case in cases for s in case.findall("skipped")):
        found = re.search(r"/[^:'\"]+\.py", skipped.text or "")
        name = found.group().removeprefix(f"{ROOT}/") if found else "unknown file"
        if name not in elsewhere:
            nowhere[f"{name}: {skipped.get('message')}"] += 1
    for line, count in sorted(nowhere.items()):
        print(f"::error::{count} test(s) run in no job: {line}")
    print(f"{len(cases)} tests, {sum(nowhere.values())} of them run nowhere")
    return 0 if cases and not nowhere else 1


if __name__ == "__main__":
    sys.exit(main())
