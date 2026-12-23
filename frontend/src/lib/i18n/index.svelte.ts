/**
 * Tiny i18n layer. Messages live in ./messages/<code>.json; en.json is the source of truth.
 * Lookup order: chosen language -> English -> the key itself, so nothing ever renders empty.
 */
import en from "./messages/en.json";
import de from "./messages/de.json";
import it from "./messages/it.json";

type Messages = { [key: string]: string | Messages };

export const languages = [
  { code: "en", name: "English" },
  { code: "de", name: "Deutsch" },
  { code: "it", name: "Italiano" },
] as const;

const catalogs: Record<string, Messages> = { en, de, it };
const STORAGE_KEY = "labdex.locale";

// Storage can be blocked (privacy settings, sandboxed frames); the UI must still load.
function readStored(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function detect(): string {
  const stored = readStored();
  if (stored && stored in catalogs) return stored;
  for (const tag of navigator.languages ?? [navigator.language]) {
    const code = tag.toLowerCase().split("-")[0];
    if (code in catalogs) return code;
  }
  return "en";
}

export const i18n = $state({
  locale: typeof window === "undefined" ? "en" : detect(),
});

if (typeof document !== "undefined") document.documentElement.lang = i18n.locale;

export function setLocale(code: string) {
  i18n.locale = code in catalogs ? code : "en";
  try {
    localStorage.setItem(STORAGE_KEY, i18n.locale);
  } catch {
    // Not persisted; the choice still applies to this page.
  }
  document.documentElement.lang = i18n.locale;
}

function lookup(messages: Messages | undefined, key: string): string | undefined {
  let node: string | Messages | undefined = messages;
  for (const part of key.split(".")) {
    if (typeof node !== "object" || node === null) return undefined;
    node = node[part];
  }
  return typeof node === "string" ? node : undefined;
}

/** True if English has this key; used where a missing label should fall back to raw data. */
export function has(key: string): boolean {
  return lookup(en, key) !== undefined;
}

/** Translate `key`, replacing `{name}` placeholders with `params.name` (null shows as a dash). */
export function t(key: string, params: Record<string, string | number | null> = {}): string {
  const text = lookup(catalogs[i18n.locale], key) ?? lookup(en, key) ?? key;
  return text.replace(/\{(\w+)\}/g, (m, name) => (name in params ? String(params[name] ?? "—") : m));
}
