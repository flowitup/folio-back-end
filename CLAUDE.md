# Folio back end

The API behind Folio's web and mobile apps: Flask 3, SQLAlchemy, Alembic, Postgres, Redis, Python 3.12 with uv. Layers:
`app/domain` (rules, no framework) ← `app/application` (use cases and ports) ← `app/infrastructure` (database, SMS,
storage) and `app/api/v1` (routes). `wiring.py` puts them together. The README has the setup and every setting.

## Rules

- **Merging is releasing.** A merge to `master` tags a version and deploys it to production, migrations included. The
  label `version:none` on the pull request stops that: use it for docs, tests and CI, and add it when you open the request.
- **No proof, no merge.** Every pull request says what was run and what was seen. The `verify` skill has the steps.
- **Someone else reviews.** A pull request with more than 50 lines of code is reviewed by an agent that did not write
  it and has not read the chat: `.github/REVIEW_PROMPT.md`. It blocks only on a bug it made appear, for 2 rounds at
  most, then signs in the description. The check "Proof and separate review" stays red without it.
- **An agent may merge** docs, tests, wording, and changes behind a setting that is off, once every check is green.
  Everything else waits for the owner, and so does anything that touches money, sign-in, permissions, migrations,
  deletions, or a message sent to a person.
- At most 3 open pull requests. After 7 days, one is merged or closed with the reason.
- This repo is public: no secret, key or customer data in any file, commit or pull request text.
- **Money rules are the owner's decisions.** They are pinned in `tests/fixtures/money_golden_cases.json`. Never change a
  figure there to make a test pass.
- **A change must not break the app that is already live.** The web app deploys minutes after the API and phones update
  days later: add fields and values, don't rename or remove them in the same release (see `CONTRIBUTING.md` in
  `flowitup/folio`).
- Every route checks that the caller may see that company and that project. Test it with someone who may not.
- **A test must still pass next year.** No fixed date that has to be in the future or in the current year: build it from
  `business_today()` (`app/domain/time.py`, the day in Paris), never `date.today()` or UTC's day.
- One Alembic head: `python3 scripts/check_migration_heads.py`.

## Before a commit

```bash
uv sync --frozen --extra dev
uv run ruff check . && uv run black --check . && python3 scripts/check_migration_heads.py
uv run pytest -n auto --dist loadfile
```
