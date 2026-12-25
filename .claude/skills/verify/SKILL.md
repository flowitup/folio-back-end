---
name: verify
description: Prove that a change to the Folio API works, by running it with a real database and the real web app and calling what changed. Use it before opening or merging a pull request, before saying that a change is done, and when asked to test or check the API.
---

# Verify a change

`pytest` runs on SQLite with most services replaced. This runs your working copy with Postgres, Redis, file storage and
the built web app.

## 1. Start the stack

The script lives in the web app's repo and uses the `folio-back-end` folder next to it, so your changes are what runs.

```bash
[ -d ../folio-front-end ] || git clone --depth 1 https://github.com/flowitup/folio-front-end ../folio-front-end
cd ../folio-front-end && npm ci && scripts/e2e/stack.sh up     # about 2 minutes; BACKEND_DIR=... for another folder
```

After an edit: `scripts/e2e/stack.sh api` (it applies new migrations too). For an empty database: `reset`. The API's log is
`../folio-front-end/.e2e/api.log`.

## 2. Call what you changed

```bash
API=http://localhost:5100/api/v1 PHONE=+33612345678            # admin; +33600000003 manager, +33600000007 member
curl -s -X POST $API/auth/otp/request -H 'Content-Type: application/json' -d "{\"phone\":\"$PHONE\"}"
TOKEN=$(curl -s -X POST $API/auth/otp/verify -H 'Content-Type: application/json' \
  -d "{\"phone\":\"$PHONE\",\"code\":\"424242\"}" | jq -r .access_token)
curl -s $API/projects -H "Authorization: Bearer $TOKEN" | jq '.projects[].name'
```

For the route you touched: the normal call, one bad input (it answers 400 or 422 with a message, never 500), and the same
call as someone who may not (403 or 404). Then look in `api.log` for a traceback.

A new migration, a lock or a cascade gets a test that reads `TEST_DATABASE_URL`, like those in `tests/migrations/`:
pytest alone runs on SQLite and skips them. Go up, down one step and up again on the seeded database, from this folder:

```bash
(
  export DATABASE_URL=postgresql://folio:folio@localhost:55432/folio FLASK_ENV=development
  uv run flask db upgrade && uv run flask db downgrade && uv run flask db upgrade     # downgrade goes one step
)
```

## 3. Run everything

```bash
uv run ruff check . && uv run black --check .
uv run pytest -n auto --dist loadfile            # about 10 minutes on two cores
uv run python scripts/test_on_postgres.py        # the ones that need Postgres, on the stack's server
npm run test:e2e                                 # in ../folio-front-end: the web app still works
```

A test that fails now and passes before your change is a finding, not noise. Never skip or loosen one to get to green.
For a bug fix, run the new test without the fix first. It has to fail.

## 4. Say what you proved

In the pull request, under "Proof": the commands, the answers you got (status and the part that matters), and what you could
not check. Without this the pull request does not get merged.
