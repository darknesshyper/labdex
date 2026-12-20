// Generates src/lib/api-schema.d.ts from src/lib/openapi.json (#135), or with --check fails
// when the committed file is not what the generator makes. The schema itself comes from the
// backend: `uv run python -m app.openapi` (backend/tests/test_schemas.py checks it is current).
// openapi-typescript runs through npx at a pinned version instead of being a dependency: it
// still declares TypeScript 5 as its peer, which would conflict with the project's TypeScript.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const GENERATOR = "openapi-typescript@7.13.0";
const root = fileURLToPath(new URL("..", import.meta.url));
const schema = join(root, "src/lib/openapi.json");
const target = join(root, "src/lib/api-schema.d.ts");
const check = process.argv.includes("--check");

const generate = (out) =>
  execFileSync("npx", ["-y", GENERATOR, schema, "-o", out], { stdio: "ignore" });

if (!check) {
  generate(target);
  console.log(`Wrote ${target}`);
} else {
  const dir = mkdtempSync(join(tmpdir(), "labdex-api-"));
  try {
    const fresh = join(dir, "api-schema.d.ts");
    generate(fresh);
    if (readFileSync(fresh, "utf8") !== readFileSync(target, "utf8")) {
      console.error("src/lib/api-schema.d.ts is out of date: run `npm run api:types`.");
      process.exit(1);
    }
    console.log("API types are up to date.");
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}
