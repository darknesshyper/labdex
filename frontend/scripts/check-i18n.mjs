// Checks the UI message files against each other and against the code.
// Errors (exit 1): a key used in code is missing in en.json, an en.json key is never used,
// another language has keys or placeholders that en.json does not, or a message file is not
// registered in src/lib/i18n/index.svelte.ts.
// Warnings: keys still untranslated in another language (they fall back to English).
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const msgDir = join(root, "src/lib/i18n/messages");

const flatten = (obj, prefix = "") =>
  Object.entries(obj).flatMap(([k, v]) =>
    typeof v === "object" ? flatten(v, `${prefix}${k}.`) : [[`${prefix}${k}`, v]],
  );
const placeholders = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(",");

const catalogs = Object.fromEntries(
  readdirSync(msgDir)
    .filter((f) => f.endsWith(".json"))
    .map((f) => [f.slice(0, -5), new Map(flatten(JSON.parse(readFileSync(join(msgDir, f), "utf8"))))]),
);
const en = catalogs.en;

function* files(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) yield* files(p);
    // Unit tests use made-up keys, and a key that only a test uses is unused.
    else if (/\.(ts|svelte)$/.test(name) && !name.endsWith(".test.ts")) yield p;
  }
}
const used = new Set(); // keys passed to t()/has() directly: must exist in en.json
const literals = new Set(); // any dotted string literal, e.g. { key: 'nav.inventory' }
const prefixes = new Set();
for (const file of files(join(root, "src"))) {
  const src = readFileSync(file, "utf8");
  for (const m of src.matchAll(/\b(?:t|has)\(\s*['"]([\w.]+)['"]/g)) used.add(m[1]);
  for (const m of src.matchAll(/['"]([a-z_]+(?:\.\w+)+)['"]/g)) literals.add(m[1]);
  // Ternaries like t(cond ? 'a.b' : 'a.c')
  for (const m of src.matchAll(/\bt\([^)]*?\?\s*['"]([\w.]+)['"]\s*:\s*['"]([\w.]+)['"]/g)) {
    used.add(m[1]);
    used.add(m[2]);
  }
  // Dynamic keys like t(`field.${key}`) mark the whole prefix as used.
  for (const m of src.matchAll(/\b(?:t|has)\(\s*`([\w.]+?)\.?\$\{/g)) prefixes.add(m[1].replace(/\.$/, ""));
}

const errors = [];
const warnings = [];
for (const key of used) if (!en.has(key)) errors.push(`en.json is missing "${key}" (used in code)`);
for (const key of en.keys()) {
  const dynamic = [...prefixes].some((p) => key.startsWith(`${p}.`));
  if (!used.has(key) && !literals.has(key) && !dynamic) errors.push(`en.json key "${key}" is not used in code`);
}

const registry = readFileSync(join(root, "src/lib/i18n/index.svelte.ts"), "utf8");
const listed = [...registry.matchAll(/code: "(\w+)"/g)].map((m) => m[1]);
const loaded = (registry.match(/const catalogs[^=]*=\s*\{([^}]*)\}/)?.[1] ?? "").split(/[\s,]+/).filter(Boolean);
for (const code of listed) {
  if (!(code in catalogs)) errors.push(`languages lists "${code}", but ${code}.json does not exist`);
  if (!loaded.includes(code)) errors.push(`languages lists "${code}", but it is missing in catalogs`);
}
for (const [code, cat] of Object.entries(catalogs)) {
  if (!listed.includes(code)) errors.push(`${code}.json is not listed in languages`);
  if (code === "en") continue;
  let missing = 0;
  for (const [key, text] of cat) {
    if (!en.has(key)) errors.push(`${code}.json has "${key}", which en.json does not`);
    else if (placeholders(text) !== placeholders(en.get(key)))
      errors.push(`${code}.json "${key}": placeholders differ from en.json`);
  }
  for (const key of en.keys()) if (!cat.has(key)) missing++;
  if (missing) warnings.push(`${code}.json: ${missing} of ${en.size} keys untranslated (English is shown)`);
}

for (const w of warnings) console.warn(`warning: ${w}`);
for (const e of errors) console.error(`error: ${e}`);
console.log(`i18n: ${en.size} keys, ${Object.keys(catalogs).length} languages, ${errors.length} errors`);
process.exit(errors.length ? 1 : 0);
