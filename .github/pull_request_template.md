## What and why

<!-- What does this change, and which issue does it address? "Closes #123" -->

## How it was tested

<!-- Tests added or run, manual checks, screenshots for UI changes. -->

## Checklist

- [ ] `uv run pytest` and `uv run ruff check .` pass (backend)
- [ ] `npm run check` and `npm run i18n:check` pass (frontend, if touched)
- [ ] New UI texts are in `en.json` and `de.json`
- [ ] Model changes come with a migration
- [ ] No secrets are stored; anything that could hold one is masked
- [ ] `CHANGELOG.md` updated under `[Unreleased]` if users will notice the change
