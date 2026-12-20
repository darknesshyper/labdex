// Generates src/lib/api-schema.d.ts from src/lib/openapi.json (#135), or with --check fails
// when the committed file is not what the generator makes. The schema itself comes from the
// backend: `uv run python -m app.openapi` (backend/tests/test_schemas.py checks it is current).
// openapi-typescript runs through `npm exec` at a pinned version instead of being a dependency:
// it still declares TypeScript 5 as its peer, which would conflict with the project's TypeScript.
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const GENERATOR = "openapi-typescript@7.13.0";
const root = fileURLToPath(new URL("..", import.meta.url));
const schema = "src/lib/openapi.json";
const target = "src/lib/api-schema.d.ts";
const check = process.argv.includes("--check");

// npm's own JavaScript entry point, run with this Node: works on Windows too, where `npx` is
// a .cmd shim that execFile cannot start. `npm run` sets npm_execpath.
const npm = process.env.npm_execpath;
if (!npm) {
  console.error("Run this through npm: `npm run api:types` or `npm run api:check`.");
  process.exit(1);
}

// The schema goes in on stdin and the result comes back on stdout: the generator turns file
// paths (and the working folder) into URLs, so a checkout path with "#" in it would break.
const generate = () =>
  execFileSync(process.execPath, [npm, "exec", "--yes", "--", GENERATOR], {
    cwd: root,
    encoding: "utf8",
    input: readFileSync(new URL(`../${schema}`, import.meta.url)),
    stdio: ["pipe", "pipe", "inherit"],
  });

const lf = (text) => text.replace(/\r\n/g, "\n");

if (!check) {
  writeFileSync(new URL(`../${target}`, import.meta.url), generate());
  console.log(`Wrote ${target}`);
} else if (lf(generate()) !== lf(readFileSync(new URL(`../${target}`, import.meta.url), "utf8"))) {
  console.error(`${target} is out of date: run \`npm run api:types\`.`);
  process.exitCode = 1;
} else {
  console.log("API types are up to date.");
}
