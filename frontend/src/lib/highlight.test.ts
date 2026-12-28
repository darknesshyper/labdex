import { expect, test } from "vitest";
import { highlight, searchTerms, type Segment } from "./highlight.js";

const joined = (parts: Segment[]) => parts.map((p) => p.text).join("");

test("the query is split on whitespace, lower-cased and de-duplicated", () => {
  expect(searchTerms("  IMMICH   Postgres ")).toEqual(["immich", "postgres"]);
  expect(searchTerms("Immich immich IMMICH")).toEqual(["immich"]);
  expect(searchTerms("\tpostgres\nimmich")).toEqual(["postgres", "immich"]);
  expect(searchTerms("   ")).toEqual([]);
});

test("the query is split where Python's str.split() splits it", () => {
  expect(searchTerms("immich\u0085postgres")).toEqual(["immich", "postgres"]);
  expect(searchTerms("immich\u0085postgres")).toEqual(searchTerms("immich postgres"));
  expect(searchTerms("immich\u001c\u001d\u001e\u001fpostgres")).toEqual(["immich", "postgres"]);
  // U+FEFF is not whitespace to Python, so it stays part of the word.
  expect(searchTerms("immich\ufeffpostgres")).toEqual(["immich\ufeffpostgres"]);
});

test("terms follow the server limits: at most 100 characters each and 20 words", () => {
  expect(searchTerms("a".repeat(100))).toEqual(["a".repeat(100)]);
  expect(searchTerms("a".repeat(101))).toEqual([]);
  expect(searchTerms(`${"a".repeat(101)} keep`)).toEqual(["keep"]);
  const many = Array.from({ length: 25 }, (_, i) => `w${i}`).join(" ");
  expect(searchTerms(many)).toEqual(Array.from({ length: 20 }, (_, i) => `w${i}`));
});

test("the 100-character limit counts code points like Python, not UTF-16 units", () => {
  const emoji = "😀".repeat(51); // 51 code points, but 102 UTF-16 units
  expect(searchTerms(emoji)).toEqual([emoji]);
  expect(searchTerms("😀".repeat(100))).toEqual(["😀".repeat(100)]);
  expect(searchTerms("😀".repeat(101))).toEqual([]);
  const many = ["😀".repeat(101), ...Array.from({ length: 20 }, (_, i) => `w${i}`)].join(" ");
  expect(searchTerms(many)).toEqual(Array.from({ length: 20 }, (_, i) => `w${i}`));
});

test("case is folded as the server does, mapping the match back to the original text", () => {
  // "İ" lower-cases to "i̇" (two code points); the server matches this query, so it is marked.
  expect(highlight("İstanbul", searchTerms("İstanbul"))).toEqual([
    { text: "İstanbul", match: true },
  ]);
  expect(highlight("…İstanbul, Turkey…", searchTerms("İstanbul"))).toEqual([
    { text: "…", match: false },
    { text: "İstanbul", match: true },
    { text: ", Turkey…", match: false },
  ]);
  // Final sigma is context-sensitive: "ΟΣ" lower-cases to "ος", not "οσ".
  expect(highlight("ΟΣ", searchTerms("ΟΣ"))).toEqual([{ text: "ΟΣ", match: true }]);
  expect(highlight("ΟΣ home", searchTerms("ΟΣ"))).toEqual([
    { text: "ΟΣ", match: true },
    { text: " home", match: false },
  ]);
});

test("a single word is marked regardless of case and the original text stays intact", () => {
  const parts = highlight("immich-server", ["IMMICH"]);
  expect(parts).toEqual([
    { text: "immich", match: true },
    { text: "-server", match: false },
  ]);
  expect(joined(parts)).toBe("immich-server");
});

test("every search word is marked in the same text", () => {
  expect(highlight("immich-postgres", ["immich", "postgres"])).toEqual([
    { text: "immich", match: true },
    { text: "-", match: false },
    { text: "postgres", match: true },
  ]);
  expect(highlight("…DB_HOSTNAME: immich-postgres…", ["postgres", "immich"])).toEqual([
    { text: "…DB_HOSTNAME: ", match: false },
    { text: "immich", match: true },
    { text: "-", match: false },
    { text: "postgres", match: true },
    { text: "…", match: false },
  ]);
});

test("special characters are taken literally, not as a pattern", () => {
  expect(highlight("10.0.10.21", ["10.0.10.21"])).toEqual([
    { text: "10.0.10.21", match: true },
  ]);
  expect(highlight("10x0x10x21", ["10.0.10.21"])).toEqual([
    { text: "10x0x10x21", match: false },
  ]);
  expect(highlight("x.*(y)", [".*("])).toEqual([
    { text: "x", match: false },
    { text: ".*(", match: true },
    { text: "y)", match: false },
  ]);
  expect(highlight("axb", [".*"])).toEqual([{ text: "axb", match: false }]);
  expect(highlight("(unclosed", ["("])).toEqual([
    { text: "(", match: true },
    { text: "unclosed", match: false },
  ]);
  expect(highlight("a+b?[c]", ["+", "?", "["])).toEqual([
    { text: "a", match: false },
    { text: "+", match: true },
    { text: "b", match: false },
    { text: "?[", match: true },
    { text: "c]", match: false },
  ]);
});

test("overlapping and touching matches are joined without losing or repeating text", () => {
  expect(highlight("abcdef", ["abc", "cde"])).toEqual([
    { text: "abcde", match: true },
    { text: "f", match: false },
  ]);
  expect(joined(highlight("abcdef", ["abc", "cde"]))).toBe("abcdef");
  expect(highlight("abab", ["ab"])).toEqual([{ text: "abab", match: true }]);
  expect(highlight("immich-server", ["immich", "immich-server"])).toEqual([
    { text: "immich-server", match: true },
  ]);
});

test("masked values can be marked as they are shown", () => {
  expect(highlight("********", ["****"])).toEqual([{ text: "********", match: true }]);
});

test("without terms or matches the whole text is returned unchanged", () => {
  expect(highlight("immich-server", [])).toEqual([{ text: "immich-server", match: false }]);
  expect(highlight("immich-server", ["postgres"])).toEqual([
    { text: "immich-server", match: false },
  ]);
  expect(highlight("", ["immich"])).toEqual([]);
});

test("the pieces always add up to the original text", () => {
  const text = "…immich-postgres:10.0.10.21 (öäü İstanbul)…";
  for (const terms of [["immich", "10.0.10.21"], ["İ", "ö"], ["postgres", "postgres"], ["("]]) {
    expect(joined(highlight(text, terms))).toBe(text);
  }
});
