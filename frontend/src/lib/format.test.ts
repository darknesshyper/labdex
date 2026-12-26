import { afterEach, expect, test } from "vitest";
import { fieldLabel, formatValue, isEmpty, relationLabel, sourceLabel } from "./format.js";
import { i18n } from "./i18n/index.svelte.js";

afterEach(() => {
  i18n.locale = "en";
});

test("empty values show a dash, but no and 0 are values", () => {
  for (const v of [null, undefined, "", [], {}]) {
    expect(isEmpty(v)).toBe(true);
    expect(formatValue("os", v)).toBe("–");
  }
  expect(formatValue("running", false)).toBe("no");
  expect(formatValue("cores", 0)).toBe("0");
});

test("sizes get a unit by the name of the field", () => {
  expect(formatValue("size_bytes", 0)).toBe("0 B");
  expect(formatValue("size_bytes", 1023)).toBe("1023 B");
  expect(formatValue("size_bytes", 1536)).toBe("1.5 KB");
  expect(formatValue("size_bytes", 10 * 1024 ** 3)).toBe("10 GB");
  expect(formatValue("size_bytes", 5000 * 1024 ** 4)).toBe("5000 TB");
  expect(formatValue("memory_mb", 1536)).toBe("1536");
});

test("dates follow the language; text that is no date stays as it is", () => {
  const at = "2026-12-24T18:30:00Z";
  expect(formatValue("started_at", at)).toBe(new Date(at).toLocaleString("en"));
  i18n.locale = "de";
  expect(formatValue("started_at", at)).toBe(new Date(at).toLocaleString("de"));
  expect(formatValue("started_at", "yesterday")).toBe("yesterday");
});

test("lists are joined and nested values shown as JSON", () => {
  expect(formatValue("ips", ["10.0.0.1", "10.0.0.2"])).toBe("10.0.0.1, 10.0.0.2");
  expect(formatValue("upstreams", [{ port: 80 }])).toBe('[{"port":80}]');
});

test("an upstream without a match says so instead of showing a dash", () => {
  expect(formatValue("matched", null)).not.toBe("–");
  expect(formatValue("matched", "nextcloud")).toBe("nextcloud");
});

test("unknown names fall back to the raw key", () => {
  expect(fieldLabel("no_such_field")).toBe("no_such_field");
  expect(relationLabel("no_such_relation", "in")).toBe("no_such_relation");
});

test("an entry added by hand does not show its internal source", () => {
  expect(sourceLabel({ kind: "device", source: "manual" })).not.toBe("manual");
  expect(sourceLabel({ kind: "vm", source: "pve" })).toBe("pve");
});
