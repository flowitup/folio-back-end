#!/usr/bin/env python3
"""Red when a pull request has no proof, no separate review, or is the fourth one open.

More than REVIEW_FROM lines of code (docs, tests, lock files and version numbers do not count) need this line in the description,
from an agent that did not write the code (REVIEW_PROMPT.md, next to this file):
    Reviewed: <who> · <commit> · no blocking bug
Code changed after that commit needs a new review. A rebase that leaves the code as it was does not.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

MAX_OPEN = 3
NOT_CODE = re.compile(
    r"(^|/)(docs?|tests?|__tests__|e2e|design|production/qa)/|(^|/)test_|[._](test|spec)\."
    r"|\.(md|txt|png|jpe?g|webp|svg|gif|mp4)$"
    r"|(^|/)(package-lock\.json|pnpm-lock\.yaml|uv\.lock|Cargo\.lock)$",
    re.I,
)
VERSION = re.compile(r"""[+-]\s*["']?(__)?version(__)?["']?\s*[:=]""")
PROOF = re.compile(
    r"^(?![^\n]*\b(?:not|chưa) (?:check|test|verif|run|seen|kiểm|chạy))[ \t]*(#+|\*\*)"
    r"[^\n]{0,60}\b(proof|evidence|check|verif|test|run\b|seen\b|bằng chứng|đã chạy|kiểm)",
    re.I | re.M,
)
REVIEW = re.compile(
    r"^\W*(?:reviewed|soát)\W*:.+?·\s*`?([0-9a-f]{7,40})`?\s*·\s*(?:no blocking bug|không còn lỗi chặn)", re.I | re.M
)


def edits(files):
    """What each code file adds and removes, without the lines around it, which a rebase may change."""
    found = {}
    for f in files:
        if NOT_CODE.search(f["filename"]):
            continue
        # GitHub sends no patch for a file that is binary or very large.
        lines = f["patch"].splitlines() if f.get("patch") else [f"+{f['sha']}"] * (f["additions"] + f["deletions"] or 1)
        if kept := [line for line in lines if line[:1] in "+-" and not VERSION.match(line)]:
            found[f["filename"]] = kept
    return found


def check(body, files, head, files_at, older, review_from):
    """The reasons to be red. files_at(commit) gives the files of this pull request as they were at that commit."""
    body, bad = re.sub(r"<!--.*?-->", "", body or "", flags=re.S), []
    if not PROOF.search(body):
        bad.append("No proof: add a section that says what was run and what was seen.")
    if re.search(r"^\s*[-*] \[ \]", body, re.M):
        bad.append("The description still has a box that is not ticked.")
    lines = sum(map(len, edits(files).values()))
    if lines > review_from:
        reviews = REVIEW.findall(body)
        if not reviews:
            bad.append(f"{lines} lines of code and no separate review: see .github/REVIEW_PROMPT.md.")
        elif not head.startswith(reviews[-1]) and edits(files_at(reviews[-1])) != edits(files):
            bad.append(f"The code changed after the reviewed commit ({reviews[-1][:7]}): have the new part reviewed.")
    if older >= MAX_OPEN:
        bad.append(f"{older} older pull requests are open, the limit is {MAX_OPEN}: finish one, then re-run this.")
    return bad


def api(path):
    headers = {"Authorization": f"Bearer {os.environ['GH_TOKEN']}"}
    with urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/{path}", headers=headers)) as answer:
        return json.load(answer)


def main():
    repo, number = f"repos/{os.environ['GITHUB_REPOSITORY']}", int(os.environ["PR"])
    pr = api(f"{repo}/pulls/{number}")
    if pr["user"]["type"] == "Bot":
        return print("Opened by a bot: nothing to check.")
    pages = range(1, pr["changed_files"] // 100 + 2)
    files = [f for page in pages for f in api(f"{repo}/pulls/{number}/files?per_page=100&page={page}")]

    def files_at(commit):
        try:
            return api(f"{repo}/compare/{pr['base']['ref']}...{commit}")["files"]
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            return []  # no such commit: nothing was reviewed

    pulls = api(f"{repo}/pulls?state=open&per_page=100")
    older = sum(p["user"]["type"] != "Bot" and p["number"] < number for p in pulls)
    bad = check(pr["body"], files, pr["head"]["sha"], files_at, older, int(os.environ["REVIEW_FROM"]))
    for reason in bad:
        print(f"::error::{reason}")
    if bad:
        sys.exit(1)
    print("Proof, review and number of open pull requests: all fine.")


if __name__ == "__main__":
    main()
