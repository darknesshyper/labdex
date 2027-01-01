/** Labels and formatting for entity attributes. Unknown keys fall back to the raw key. */

import { has, i18n, t } from "./i18n/index.svelte.js";

export const sectionLabel = (key: string) =>
  has(`section.${key}`) ? t(`section.${key}`) : t("entity.details");

/** Nested attribute objects with a known section name are shown as their own block. */
export const isSection = (key: string) => has(`section.${key}`);

export const fieldLabel = (key: string) => (has(`field.${key}`) ? t(`field.${key}`) : key);

export const kindLabel = (kind: string) => (has(`kind.${kind}`) ? t(`kind.${kind}`) : kind);

export function isEmpty(v: unknown): boolean {
  if (v === null || v === undefined || v === "") return true;
  if (Array.isArray(v)) return v.length === 0;
  if (typeof v === "object") return Object.keys(v as object).length === 0;
  return false;
}

function bytes(n: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(n < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
}

function date(s: string): string {
  const d = new Date(s);
  return isNaN(d.getTime()) ? s : d.toLocaleString(i18n.locale);
}

export function formatValue(key: string, v: unknown): string {
  // Before the empty check: an upstream without a match says so instead of showing a dash.
  if (key === "matched" && !v) return t("proxy.unmatched");
  if (isEmpty(v)) return "–";
  if (key === "origin") return t(v === "custom" ? "origin.custom" : "origin.package");
  if (key === "ips_source" && has(`ips_source.${v}`)) return t(`ips_source.${v}`);
  if (key === "verify_state" && has(`verify_state.${v}`)) return t(`verify_state.${v}`);
  if (key === "monitor_status" && has(`monitor_status.${v}`)) return t(`monitor_status.${v}`);
  if (key === "tunnel_status" && has(`public.status.${v}`)) return t(`public.status.${v}`);
  if (key === "public_via" && has(`public.via.${v}`)) return t(`public.via.${v}`);
  if (key === "check" && has(`tls_check.${v}`)) return t(`tls_check.${v}`);
  if (key === "device_type" && has(`device.type.${v}`)) return t(`device.type.${v}`);
  if (key === "type" && has(`proxy.${v}`)) return t(`proxy.${v}`);
  if (typeof v === "boolean") return t(v ? "value.yes" : "value.no");
  if (typeof v === "number" && key.endsWith("_bytes")) return bytes(v);
  if (typeof v === "string" && /(_at|_on|created)$/.test(key)) return date(v);
  if (Array.isArray(v) && v.every((x) => typeof x !== "object"))
    return v.join(", ");
  if (typeof v === "object" && v !== null) return JSON.stringify(v);
  return String(v);
}

export const composeError = (code: string) =>
  has(`compose_error.${code}`) ? t(`compose_error.${code}`) : code;

/** Where an entry comes from: the name of its source, or that it was entered by hand. */
export const sourceLabel = (entity: { kind: string; source: string }) =>
  entity.kind === "device" ? t("device.by_hand") : entity.source;

/** How a relation reads from the point of view of the entity being shown. */
export function relationLabel(type: string, direction: "in" | "out"): string {
  return has(`relation.${type}.${direction}`) ? t(`relation.${type}.${direction}`) : type;
}
