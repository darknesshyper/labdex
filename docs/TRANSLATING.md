# Translating Labdex

The web UI is available in several languages. English is the default and the fallback: any text that is missing in a language is shown in English, so a partial translation never breaks the UI.

Users pick the language in the header. On first visit Labdex uses the browser language if it is supported; the choice is stored in the browser (`localStorage`).

## Where the texts live

```
frontend/src/lib/i18n/messages/
  en.json   source of truth, every key must exist here
  de.json   German
  it.json   Italian
```

Keys are nested JSON, for example `changes.scan_now` or `field.restart_policy`. Placeholders in curly braces such as `{id}` or `{name}` are filled in by the UI and must stay exactly as in `en.json`.

Some groups map data from the backend to labels: `field.*` (attribute names), `section.*`, `kind.*`, `relation.*`, `compose_error.*`, `ips_source.*`. The backend only sends codes, never translated text.

## Improve a translation

1. Edit the value in `frontend/src/lib/i18n/messages/<code>.json`. Keep the key and the placeholders.
2. Run the check (below) and open a pull request.

## Add a language

1. Copy `en.json` to `<code>.json`, using the two-letter code (`fr`, `es`, …), and translate the values. You can leave keys out; they fall back to English.
2. Register it in `frontend/src/lib/i18n/index.svelte.ts`: import the file, add it to `catalogs` and to `languages` with its own name (`{ code: "fr", name: "Français" }`).
3. Run the check and open a pull request.

## Add a new text in code

Add the key to `en.json` first, then use `t("group.key")` in the component. Other languages may lag behind; the check only warns about that.

## Check

```bash
cd frontend
npm run i18n:check
```

It fails when a key used in code is missing in `en.json`, when an `en.json` key is no longer used, when another language has keys or placeholders that `en.json` does not, or when a message file is not registered. It warns about untranslated keys. CI runs the same check on every pull request.
