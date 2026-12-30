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


def file(name, patch=None, lines=60):
    patch = patch or "@@ -1 +1 @@\n context\n" + "\n".join(["+new"] * lines)
    return {"filename": name, "additions": lines, "deletions": 0, "patch": patch, "sha": "s"}


CODE = file("app/money.py")
BUMP = file("app.json", '@@ -1 +1 @@\n-    "version": "0.5.39",\n+    "version": "0.5.40",')
MOVED = file("app/money.py", CODE["patch"].replace("-1 +1", "-9 +9").replace(" context", " other"))


@pytest.mark.parametrize(
    ("body", "files", "at_review", "older", "reasons"),
    [
        (PROOF, [file("docs/a.md"), file("tests/test_a.py"), file("package-lock.json")], [], 0, []),
        (PROOF, [file("app/money.py", lines=50)], [], 0, []),
        (PROOF, [CODE], [], 0, ["60 lines of code and no separate review"]),
        (PROOF, [file("app/__init__.py")], [], 0, ["no separate review"]),
        (PROOF, [{**CODE, "patch": None}], [], 0, ["no separate review"]),
        (PROOF + "<!-- Reviewed: me · abc1234 · no blocking bug -->", [CODE], [], 0, ["no separate review"]),
        (PROOF + "Reviewed: me · abc1234 · 1 blocking bug", [CODE], [], 0, ["no separate review"]),
        # Signed at an older commit: only the code of the pull request counts.
        (SIGNED, [CODE], [CODE], 0, []),
        (SIGNED, [MOVED], [CODE], 0, []),
        (SIGNED, [CODE, BUMP], [CODE], 0, []),
        (SIGNED, [file("app/money.py", CODE["patch"] + "er")], [CODE], 0, ["changed after"]),
        (SIGNED, [CODE, file("app/b.py", lines=1)], [CODE], 0, ["changed after"]),
        (SIGNED, [CODE], [CODE, file("app/b.py")], 0, ["changed after"]),
        (SIGNED, [CODE], [], 0, ["changed after"]),
        # The last signature is the one that counts.
        (SIGNED + "**Soát:** An · `fffffff` · không còn lỗi chặn", [CODE], [], 0, []),
        (None, [file("docs/a.md")], [], 0, ["No proof"]),
        ("## Not checked\n\nthe phone", [file("docs/a.md")], [], 0, ["No proof"]),
        ("## What I did not check\n\n## The latest version", [file("docs/a.md")], [], 0, ["No proof"]),
        ("## Run and seen\n\n12 passed", [file("docs/a.md")], [], 0, []),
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


def run(monkeypatch, body, kind="User", at_review=()):
    """main() on a pull request with one code file, two older ones and one by a bot."""
    pr = {"user": {"type": kind}, "changed_files": 1, "head": {"sha": HEAD}, "base": {"ref": "master"}, "body": body}
    pulls = [{"number": n, "user": {"type": who}} for n, who in ((9, "User"), (7, "User"), (6, "User"), (5, "Bot"))]
    answers = {
        "repos/o/r/pulls/9": pr,
        "repos/o/r/pulls/9/files?per_page=100&page=1": [CODE],
        "repos/o/r/pulls?state=open&per_page=100": pulls,
        "repos/o/r/compare/master...abc1234": {"files": list(at_review)},
    }
    monkeypatch.setattr(gate, "api", answers.__getitem__)
    for name, value in {"GITHUB_REPOSITORY": "o/r", "PR": "9", "REVIEW_FROM": "50"}.items():
        monkeypatch.setenv(name, value)
    gate.main()


def test_the_check_is_red_without_a_review(monkeypatch, capsys):
    with pytest.raises(SystemExit) as stop:
        run(monkeypatch, PROOF)
    assert stop.value.code == 1
    assert (
        capsys.readouterr().out == "::error::60 lines of code and no separate review: see .github/REVIEW_PROMPT.md.\n"
    )


def test_the_check_is_green_when_the_reviewed_code_is_unchanged(monkeypatch):
    run(monkeypatch, SIGNED, at_review=[CODE])


def test_the_check_is_red_when_the_reviewed_code_changed(monkeypatch):
    with pytest.raises(SystemExit):
        run(monkeypatch, SIGNED, at_review=[MOVED, file("app/b.py")])


def test_a_bot_is_not_checked(monkeypatch):
    run(monkeypatch, "", kind="Bot")
