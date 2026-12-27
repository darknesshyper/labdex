# AGENTS.md

Guidance for AI coding agents (Claude Code, Codex, Copilot, Cursor and others) working on
Labdex. Humans should start with [CONTRIBUTING.md](CONTRIBUTING.md); this file repeats its
rules in a form that is quick to act on and adds what an agent tends to miss.

## What Labdex is

Self-hosted documentation for a homelab. It reads Proxmox, Docker, Linux hosts (SSH),
reverse proxies and DNS servers, stores what it finds in SQLite and shows inventory,
topology, changes, runbooks and a Markdown/Mermaid export. One Docker image serves the API
and the static UI.

Three rules are never negotiable:

1. **Read-only.** Labdex never changes anything in the homelab. A collector only reads.
2. **No secrets stored.** Anything that could hold a secret is masked before it reaches
   the database or an export (`backend/app/masking.py`). Touching masking means a test.
3. **English** for code, comments, commits, issues, pull requests and docs. The UI is
   translated, with English as the source and the fallback.

## Layout

```
backend/                 Python 3.13, FastAPI, SQLModel, Alembic, managed with uv
  app/main.py            app, lifespan, scheduler, static UI
  app/config.py          settings (env vars LABDEX_*) and config.yaml parsing
  app/models.py          database models (change -> add an Alembic migration)
  app/api/routes.py      REST API under /api
  app/auth.py            login: none, password or proxy header
  app/collectors/        collectors grouped by family (proxy.py, dns.py, ...), registered in __init__.py
  app/masking.py         masks secrets; kinds.py names entity kinds and relations
  app/compose_files.py   reads Compose files, for the collector and app/agent.py on other hosts
  app/core/              what works on several of these packages: pipeline, schedule, config editor, backup, ...
    scan/                one scan: read the sources, match and store what they found
    analysis/            what the stored scans mean: inventory, diff, network, security, runbooks, ...
    output/              what leaves Labdex: Markdown export, handbook, notifications, ...
  migrations/versions/   Alembic migrations
  tests/                 pytest, no network
frontend/                SvelteKit (static adapter), Svelte 5, Tailwind 4, TypeScript
  src/routes/            one folder per page
  src/lib/api.ts         API types and calls (some generated into api-schema.d.ts)
  src/lib/i18n/messages/ en.json, de.json
  e2e/                   Playwright end-to-end tests against the demo backend
install/                 Proxmox VE script, Unraid template, TrueNAS file; bundle.sh packs a release
demo/homelab.yaml        demo data used with LABDEX_DEMO=1
docs/                    releasing, translating, homelab test setup, images
config.example.yaml      every source type with its options
```

## Commands

Backend (from `backend/`):

```bash
uv sync
LABDEX_DEMO=1 uv run uvicorn app.main:app --reload   # API on :8000 with demo data
uv run pytest -q                                      # tests
uv run ruff check . && uv run ruff format --check .   # lint and format (line length 100)
```

Frontend (from `frontend/`):

```bash
npm ci
npm run dev          # UI on :5173, proxies /api to :8000
npm run check        # svelte-check / TypeScript
npm test             # Vitest: unit tests next to the code, src/**/*.test.ts
npm run i18n:check   # en.json and de.json have the same keys
npm run api:check    # api-schema.d.ts matches openapi.json (a backend test checks openapi.json)
npm run build
npm run e2e          # Playwright against the built UI and the demo backend (needs the build)
```

End-to-end tests live in `frontend/e2e/`: `demo/` (demo homelab), `auth/` (password login),
`setup/` (first start without a config) and `config/` (editing `config.yaml` in the UI),
each against its own backend started by `e2e/serve.mjs` with an empty data directory. Once: `npx playwright install chromium`.
A change to a main flow (inventory, search, runbook, scan, config editor, login, export) gets or updates a spec
there. Select elements by role and visible English text, not by CSS class.

CI (`.github/workflows/ci.yml`) runs exactly these checks. Run the ones for the side you
touched before you push. For a single failing test, run only that test while you fix it.

## How to make a change

- **One topic per pull request**, branched from `main`. Pull requests are squash-merged.
- Commit messages in the imperative ("Add Pi-hole collector"); reference the issue
  (`Closes #12`) in the pull request.
- Fill in `.github/pull_request_template.md`.
- **CHANGELOG:** add a line under `## [Unreleased]` in `CHANGELOG.md` for anything a user
  will notice. Several open pull requests often edit that section; keep your line short
  and expect to resolve a conflict there.
- Do not bump the version or create tags; releases follow `docs/RELEASING.md` and are cut
  by the maintainer.

### Backend

- **Models:** a change to `app/models.py` needs an Alembic migration in the same pull
  request (see CONTRIBUTING.md for the commands). Give new non-null columns a server
  default so existing databases keep working. `tests/test_migrations.py` fails if models
  and migrations disagree.
- **Tests:** never touch the network. Use recorded API responses and fakes, as the
  existing `tests/test_<source>.py` files do. `tests/conftest.py` gives an in-memory
  database (`engine`, `session`) and an API client.
- **Errors for users:** config and connection problems should end up as a clear message
  (see `ConfigError` in `config.py` and the sources page), never as a stack trace.
- **Settings** come from environment variables with the prefix `LABDEX_` (pydantic
  settings in `config.py`). A new setting gets a sensible default and a line in the README.
- **Imports go one way:** collectors do not import from `app/core/`, `analysis/` does not
  import from `scan/` or `output/`, and those two do not import each other.
  `tests/test_layers.py` checks it.
- **Runbooks:** `core/analysis/runbook.py` builds them. A new section also goes into
  `core/output/runbook_blocks.py` (Markdown export and handbook) and the runbook page of the UI.

### Adding a data source

1. A collector that implements the `Collector` protocol in
   `base.py`: `collect()` returns entities and relations. The connection test on the sources
   page runs `collect()` without storing the result. It must not write anything back to the
   source; a web API is read with the GET helpers in `http.py`.
   Put it in the existing module of its family (a reverse proxy in `proxy.py`, a DNS server
   in `dns.py`); a new family gets its own module in `app/collectors/`.
   Its options are a pydantic model named in `Options` (see `options.py`): it checks
   `config.yaml` on load, builds the form of the config editor and marks secret fields.
   Read options with `parse(...)`, never from `source.options` directly.
2. Register it in `app/collectors/__init__.py` (`REGISTRY`).
3. Options example in `config.example.yaml`.
4. Demo data in `demo/homelab.yaml` so it shows with `LABDEX_DEMO=1`.
5. Tests with recorded responses, including masking of anything secret-looking.
6. A README section on how to connect it, with the minimal permissions it needs.
7. A new entity kind also needs an entry in `frontend/src/lib/kinds.ts` and its UI texts.

### Frontend

- **Every UI text** goes through `t()` from `#lib/i18n/index.svelte.js` and is added to
  **both** `en.json` and `de.json`. No hard-coded strings in components.
- Lists of help texts use numbered keys (`help.sections.<id>.items.0`, `.1`, ...); English
  decides how many there are.
- If a change adds or changes a feature users should know about, update the help page
  (`src/routes/help/`) as well.
- Pages must work in light and dark mode and on a phone width. Pull requests that touch
  the UI get screenshots of the main pages as a comment; check them.
- API types live in `src/lib/api.ts`; keep them in step with `app/api/routes.py`. Answers
  with a response model in `app/api/schemas.py` get generated types: after changing one, run
  `uv run python -m app.openapi` (backend) and `npm run api:types` (frontend), see
  CONTRIBUTING.md "API types".

## Things to avoid

- Writing to a source, running commands on a host other than read-only ones, or adding a
  collector option that changes the homelab.
- Storing, logging or exporting a secret, a password, a token or a private key, even in
  test fixtures copied from a real system. Use made-up values.
- Personal data in the repository: real host names, IP addresses or e-mail addresses from
  someone's homelab. Use the names from `demo/homelab.yaml`.
- New dependencies without need. Explain any new one in the pull request.
- Unrelated refactors or formatting changes in a feature pull request.
- Skipping or weakening a test to get CI green.
