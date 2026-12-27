# Contributing to Labdex

Thanks for helping. Bug reports, new data sources, translations and fixes are all welcome.

- **Bugs and ideas:** open an [issue](https://github.com/darknesshyper/labdex/issues/new/choose).
  There is a template for a new data source.
- **Security problems:** please report them privately, see [SECURITY.md](SECURITY.md).
- **Bigger changes:** open an issue first so we can agree on the approach before you put
  time into a pull request.

## Ground rules

- Code, comments, commits, issues, pull requests and docs are in **English**. The UI is
  translated; see below.
- **Never store secrets.** Anything read from a source that could hold a secret is masked
  before it reaches the database. Add a test when you touch masking.
- **Read-only.** Labdex never changes anything in the homelab it documents.

## Development setup

You need Python 3.13 (`backend/.python-version`; 3.12 still works) with [uv](https://docs.astral.sh/uv/) and Node.js 22.

```bash
# Backend with demo data on :8000
cd backend && uv sync && LABDEX_DEMO=1 uv run uvicorn app.main:app --reload

# UI on :5173, proxies /api to :8000
cd frontend && npm install && npm run dev
```

## Checks

CI runs these on every pull request; please run them before you push:

```bash
(cd backend && uv run pytest && uv run ruff check . && uv run ruff format --check .)
(cd frontend && npm run check && npm test && npm run i18n:check && npm run api:check && npm run build)
```

End-to-end tests (Playwright, in `frontend/e2e/`) click through the main flows in a real
browser: inventory, search, runbooks, scans, the config editor, exports, login and the
first start. They start their own backend with the demo homelab and need the built UI:

```bash
cd frontend && npx playwright install chromium   # once
npm run build && npm run e2e
```

Pull requests that touch the UI get a comment with screenshots of the main pages.

## API types

The larger API answers (entity detail, runbooks, network, sources) have response models in
`backend/app/api/schemas.py`. The UI's types for them are generated from the OpenAPI schema,
so a renamed field fails `npm run check` instead of showing up in the browser. After changing
a response model:

```bash
(cd backend && uv run python -m app.openapi) && (cd frontend && npm run api:types)
```

The first writes `frontend/src/lib/openapi.json`, the second `src/lib/api-schema.d.ts` from
it. Two checks guard them: `test_openapi_schema_is_current` (backend) fails when
`openapi.json` no longer matches the app, and `npm run api:check` fails when
`api-schema.d.ts` no longer matches the committed `openapi.json`. Do not edit either file by hand.

## Database changes

The schema is managed with [Alembic](https://alembic.sqlalchemy.org/) and migrated on
startup. When you change a model in `backend/app/models.py`, add a migration:

```bash
cd backend
LABDEX_DATA_DIR=/tmp/labdex-dev uv run alembic upgrade head
LABDEX_DATA_DIR=/tmp/labdex-dev uv run alembic revision --autogenerate -m "short description"
```

Check the generated file in `backend/migrations/versions/`, keep existing data working
(give new non-null columns a server default) and commit it with the model change. A test
fails if the models and migrations disagree.

## Translations

English is the source and the fallback. UI texts live in
`frontend/src/lib/i18n/messages/`. New texts always go into `en.json` and `de.json`. To
add or improve a language, see [docs/TRANSLATING.md](docs/TRANSLATING.md).

## Adding a data source

Collectors live in `backend/app/collectors/`. Each one reads a source and returns entities
and relations; it must not write anything back. A good new source comes with:

- a collector, registered in `backend/app/collectors/__init__.py`, and an example of its
  options in `config.example.yaml`,
- demo data in `demo/` so it shows up with `LABDEX_DEMO=1`,
- tests with recorded API responses (no network in tests),
- a short section in the README on how to connect it, with the minimal permissions.

## Commits and pull requests

- Small, focused pull requests are easier to review. One topic per pull request.
- Write commit messages in the imperative ("Add Pi-hole collector"), and reference the
  issue (`Closes #12`).
- Describe what changed and how you tested it in the pull request.
- Pull requests are squash-merged, so the history on `main` stays one commit per change.
- Add a line to `CHANGELOG.md` under `[Unreleased]` for anything users will notice.

Using an AI coding agent? Point it at [AGENTS.md](AGENTS.md); the same rules apply, and you
are responsible for what you submit.

By contributing you agree that your contribution is licensed under the [MIT License](LICENSE).
