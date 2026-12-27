import { afterEach, expect, test } from "vitest";
import { has, i18n, t } from "./index.svelte.js";
import de from "./messages/de.json";
import en from "./messages/en.json";

afterEach(() => {
  i18n.locale = "en";
});

test("uses the chosen language", () => {
  i18n.locale = "de";
  expect(t("value.yes")).toBe(de.value.yes);
});

test("falls back to English, then to the key", () => {
  i18n.locale = "xx";
  expect(t("value.yes")).toBe(en.value.yes);
  expect(t("no.such.key")).toBe("no.such.key");
  expect(has("no.such.key")).toBe(false);
});

test("a group of messages is not a message", () => {
  expect(has("value")).toBe(false);
  expect(t("value")).toBe("value");
});

test("fills placeholders; null shows as a dash and an unknown one stays", () => {
  // A key that does not exist is returned as the text, so it can carry placeholders.
  expect(t("{a} and {b}", { a: 0, b: null })).toBe("0 and —");
  expect(t("{a} and {b}", { a: "x" })).toBe("x and {b}");
});
