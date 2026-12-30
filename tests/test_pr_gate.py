"""The gate every pull request goes through: .github/pr_gate.py."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("pr_gate", Path(__file__).parents[1] / ".github/pr_gate.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

HEAD = "fffffff000"
PROOF = "## Proof\n\nRan the tests.\n"
SIGNED = PROOF + "Reviewed: thread QA · abc1234 · no blocking bug\n"


def file(name, patch="@@ -1 +1 @@\n context\n+new", lines=80):
    return {"filename": name, "additions": lines, "deletions": 0, "patch": patch, "sha": "s"}


CODE = file("app/money.py")


@pytest.mark.parametrize(
    ("body", "files", "at_review", "older", "reasons"),
    [
        (PROOF, [file("docs/a.md"), file("tests/test_a.py"), file("package-lock.json")], [], 0, []),
        (PROOF, [file("app/money.py", lines=50)], [], 0, []),
        (PROOF, [CODE], [], 0, ["no separate review"]),
        (PROOF + "<!-- Reviewed: me · abc1234 · no blocking bug -->", [CODE], [], 0, ["no separate review"]),
        (PROOF + "Reviewed: me · abc1234 · 1 blocking bug", [CODE], [], 0, ["no separate review"]),
        # Signed at an older commit: only the code of the pull request counts.
        (SIGNED, [CODE], [CODE], 0, []),
        (SIGNED, [file("app/money.py", "@@ -9 +9 @@\n moved\n+new")], [CODE], 0, []),
        (SIGNED, [CODE, file("package.json")], [CODE], 0, []),
        (SIGNED, [file("app/money.py", "@@ -1 +1 @@\n context\n+newer")], [CODE], 0, ["changed after"]),
        (SIGNED, [CODE, file("app/b.py", lines=1)], [CODE], 0, ["changed after"]),
        (SIGNED, [CODE], [CODE, file("app/b.py")], 0, ["changed after"]),
        (SIGNED, [CODE], [], 0, ["changed after"]),
        # The last signature is the one that counts.
        (SIGNED + "**Soát:** An · `fffffff` · không còn lỗi chặn", [CODE], [], 0, []),
        (None, [file("docs/a.md")], [], 0, ["No proof"]),
        ("## Not checked\n\nthe phone", [file("docs/a.md")], [], 0, ["No proof"]),
        (PROOF + "- [ ] phone\n- [x] web", [file("docs/a.md")], [], 0, ["not ticked"]),
        (PROOF, [file("docs/a.md")], [], 2, []),
        (PROOF, [file("docs/a.md")], [], 3, ["3 older"]),
    ],
)
def test_reasons_to_be_red(body, files, at_review, older, reasons):
    found = gate.check(body, files, HEAD, lambda commit: at_review if commit == "abc1234" else [], older, 50)
    assert len(found) == len(reasons)
    assert all(reason in text for reason, text in zip(reasons, found, strict=True))


def test_a_signature_on_the_last_commit_needs_no_comparison():
    body = PROOF + f"Reviewed: me · {HEAD} · no blocking bug"
    assert gate.check(body, [CODE], HEAD, None, 0, 50) == []
