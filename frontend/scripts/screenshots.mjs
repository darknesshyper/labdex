// Takes screenshots of every page of a running Labdex (demo data) for pull requests.
// Usage: node scripts/screenshots.mjs <base-url> <out-dir>
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

const [base = "http://127.0.0.1:8000", out = "screenshots"] =
  process.argv.slice(2);
await mkdir(out, { recursive: true });

const entities = await (await fetch(`${base}/api/entities`)).json();
const find = (kind, name) =>
  entities.find((e) => e.kind === kind && (!name || e.name === name));
const container = find("container", "immich-server") ?? find("container");
const host = find("vm", "docker-01") ?? find("vm");
const runbooks = await fetch(`${base}/api/runbooks`)
  .then((r) => (r.ok ? r.json() : []))
  .catch(() => []);
const runbook = runbooks.find((b) => b.name === "docker-01") ?? runbooks[0];

const pages = [
  ["inventory", "/"],
  ["topology", "/topology/"],
  ["changes", "/changes/"],
  ["network", "/network/"],
  ["runbooks", "/runbooks/"],
  ["security", "/security/"],
  ["updates", "/updates/"],
  ["sources", "/sources/"],
  ["search", "/search/?q=postgres"],
  ["help", "/help/"],
  ...(container ? [["container", `/entity/?id=${container.id}`]] : []),
  ...(host ? [["vm", `/entity/?id=${host.id}`]] : []),
  ...(runbook ? [["runbook", `/runbook/?id=${runbook.id}`]] : []),
];

const browser = await chromium.launch();
const background = (page) =>
  page.evaluate(() => getComputedStyle(document.body).backgroundColor);
let darkBackground;
for (const scheme of ["dark", "light"]) {
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 1,
    colorScheme: scheme,
  });
  await page.goto(base + "/", { waitUntil: "networkidle" });
  if (scheme === "dark") darkBackground = await background(page);
  else if ((await background(page)) === darkBackground) {
    // This version of the UI has no light theme: light shots would repeat the dark ones.
    console.log("No light theme, skipping light screenshots");
    await page.close();
    break;
  }
  for (const [name, path] of pages) {
    await page.goto(base + path, { waitUntil: "networkidle" });
    await page.waitForTimeout(500); // topology layout and fitView
    // The topology canvas fills the viewport; the other pages scroll, so take all of them.
    await page.screenshot({
      path: `${out}/${name}-${scheme}.png`,
      fullPage: name !== "topology",
    });
    console.log(`${name}-${scheme}.png`);
  }
  await page.close();
}
await browser.close();
