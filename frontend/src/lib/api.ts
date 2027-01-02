import type { components } from "./api-schema";

/** Answers whose types are generated from the backend's response models (#135):
 * see "API types" in CONTRIBUTING.md. Do not edit api-schema.d.ts by hand. */
type Schemas = components["schemas"];
export type EntityDetail = Schemas["EntityDetail"];
export type RunbookTask = Schemas["RunbookTask"];
export type RunbookSummary = Schemas["RunbookSummary"];
export type RebuildStep = Schemas["RebuildStep"];
export type RunbookGuest = Schemas["Guest"];
export type Runbook = Schemas["Runbook"];
export type NetworkInfo = Schemas["NetworkInfo"];
export type PublicHost = Schemas["PublicHost"];
export type ImageUpdate = Schemas["ImageUpdate"];
export type ImageUpdates = Schemas["ImageUpdates"];
export type ContainerUpdate = Schemas["ContainerUpdate"];
export type Device = Schemas["DeviceOut"];
export type DeviceDraft = Schemas["DeviceIn"];
export type DeviceRelationDraft = Schemas["DeviceRelationIn"];
export type SourceStatus = Schemas["SourceStatus"];
export type ApiToken = Schemas["ApiTokenOut"];
export type NewApiToken = Schemas["NewApiToken"];
export type RestoreResult = Schemas["RestoreResult"];
export type SourceTest = Schemas["SourceTestOk"] | Schemas["SourceTestFailed"];

/** An error answer from the API; `status` is the HTTP status code. */
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export type Entity = {
  id: number;
  source: string;
  kind: string;
  external_id: string;
  name: string;
  /** Set by hand and from the container label `labdex.tags`. */
  tags: string[];
};

export type FieldDiff = {
  old: unknown;
  new: unknown;
  added?: unknown[];
  removed?: unknown[];
  lines?: string[];
};

export type Change = {
  kind: "added" | "removed" | "modified";
  diff: Record<string, FieldDiff>;
  entity: Pick<Entity, "id" | "kind" | "name">;
};

export type Finding = Schemas["Finding"];


export type Topology = {
  scan_id: number | null;
  nodes: Pick<Entity, "id" | "kind" | "name" | "source" | "tags">[];
  edges: { from: number; to: number; type: string }[];
};

export type Scan = {
  id: number;
  started_at: string;
  finished_at: string | null;
  status: "running" | "ok" | "partial" | "failed";
  errors: string[];
  changes: number;
};

export type AuthInfo = {
  mode: "none" | "password" | "proxy";
  user: string | null;
};






export type SetupInfo = {
  state: "demo" | "missing" | "invalid" | "empty" | "ok";
  config_file: string;
  /** Sources can be added on the sources page. */
  editable: boolean;
  error: string | null;
  sources: number;
};
export type NotifyTarget = {
  name: string;
  type: string;
  events: ("changes" | "security")[];
};
export type ScheduleInfo = { interval_hours: number; next_run: string | null };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    // The header proves the request comes from this UI (see backend app/auth.py).
    headers: { "Content-Type": "application/json", ...init?.headers, "X-Labdex-CSRF": "1" },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    // Only password mode has a login page; in proxy mode the proxy must log the user in.
    if (
      res.status === 401 &&
      body?.mode === "password" &&
      !path.startsWith("/auth/")
    ) {
      const next = location.pathname + location.search;
      location.href = `/login/?next=${encodeURIComponent(next)}`;
    }
    const detail = Array.isArray(body?.detail)
      ? body.detail
          .map((d: { loc?: unknown[]; msg?: string }) =>
            [d.loc?.slice(1).join("."), d.msg].filter(Boolean).join(": "),
          )
          .join(", ")
      : body?.detail;
    throw new ApiError(res.status, detail ?? `${res.status} ${res.statusText}`);
  }
  return res.json();
}

export type FieldSpec = {
  key: string;
  kind: "text" | "secret" | "bool" | "int" | "map";
  required: boolean;
  default: unknown;
  placeholder: string;
};
export type ConfigSchema = Record<string, FieldSpec[]>;
export type SecretState = { set: boolean; env: string | null };
export type ConfigSource = {
  name: string;
  type: string;
  enabled: boolean;
  options: Record<string, unknown>;
  secrets: Record<string, SecretState>;
};
export type ExportSettings = {
  dir?: string | null;
  git?: { commit?: boolean; push?: boolean; message?: string };
};
export type ConfigView = {
  editable: boolean;
  demo?: boolean;
  auth?: string;
  version: string;
  path: string;
  exists: boolean;
  sources: ConfigSource[];
  export: ExportSettings;
  rack: { height?: number };
};
export type SourceDraft = {
  name: string;
  type: string;
  enabled: boolean;
  options: Record<string, unknown>;
  /** New secret values; null removes one; a missing key keeps the stored value. */
  secrets: Record<string, string | null>;
};
export type SshKey = { exists: boolean; path: string; public_key: string | null };



export type StorageInfo = {
  scans: number;
  oldest_scan: string | null;
  database_bytes: number | null;
  keep_days: number;
};

export type SearchHit = {
  entity: { id: number; kind: string; name: string };
  score: number;
  matches: { field: string; text: string }[];
  more: number;
};

export const api = {
  me: () => request<AuthInfo>("/auth/me"),
  health: () => request<{ status: string; version: string }>("/health"),
  login: (password: string) =>
    request("/auth/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),
  logout: () => request("/auth/logout", { method: "POST" }),
  tokens: () => request<Schemas["ApiTokens"]>("/auth/tokens"),
  createToken: (name: string) =>
    request<NewApiToken>("/auth/tokens", { method: "POST", body: JSON.stringify({ name }) }),
  revokeToken: (id: number) => request(`/auth/tokens/${id}`, { method: "DELETE" }),
  entities: () => request<Entity[]>("/entities"),
  entity: (id: number) => request<EntityDetail>(`/entities/${id}`),
  device: (id: number) => request<Device>(`/devices/${id}`),
  /** Creates a device without an id, else changes the one with it. */
  saveDevice: (id: number | null, draft: DeviceDraft) =>
    request<Device>(id === null ? "/devices" : `/devices/${id}`, {
      method: id === null ? "POST" : "PUT",
      body: JSON.stringify(draft),
    }),
  deleteDevice: (id: number) => request(`/devices/${id}`, { method: "DELETE" }),
  addDeviceRelation: (id: number, relation: DeviceRelationDraft) =>
    request<Device>(`/devices/${id}/relations`, {
      method: "POST",
      body: JSON.stringify(relation),
    }),
  deleteDeviceRelation: (id: number, relationId: number) =>
    request<Device>(`/devices/${id}/relations/${relationId}`, { method: "DELETE" }),
  topology: () => request<Topology>("/topology"),
  changes: (scanId?: number) =>
    request<Change[]>(scanId ? `/changes?scan_id=${scanId}` : "/changes"),
  /** Everything that differs between two scans, each entry once. */
  compare: (from: number, to: number) =>
    request<Change[]>(`/changes?from=${from}&to=${to}`),
  setup: () => request<SetupInfo>("/setup"),
  schedule: () => request<ScheduleInfo>("/schedule"),
  storage: () => request<StorageInfo>("/storage"),
  saveSchedule: (interval_hours: number) =>
    request<ScheduleInfo>("/schedule", {
      method: "PUT",
      body: JSON.stringify({ interval_hours }),
    }),
  scans: (include: number[] = []) =>
    request<Scan[]>(`/scans?limit=500${include.map((id) => `&include=${id}`).join("")}`),
  publicHosts: () => request<PublicHost[]>("/public"),
  security: () => request<Finding[]>("/security"),
  /** Marks a security hint as on purpose and returns it. */
  acceptHint: (id: number, key: string, reason: string) =>
    request<Finding>(`/entities/${id}/accepted-hints`, {
      method: "PUT",
      body: JSON.stringify({ key, reason }),
    }),
  undoAcceptHint: (id: number, key: string) =>
    request<Finding>(`/entities/${id}/accepted-hints?key=${encodeURIComponent(key)}`, {
      method: "DELETE",
    }),
  updates: () => request<ImageUpdates>("/updates"),
  sources: () => request<SourceStatus[]>("/sources"),
  testSource: (name: string) =>
    request<SourceTest>(`/sources/${encodeURIComponent(name)}/test`, {
      method: "POST",
    }),
  notifications: () => request<NotifyTarget[]>("/notifications"),
  testNotifications: () =>
    request<(NotifyTarget & { error: string | null })[]>("/notifications/test", { method: "POST" }),
  config: () => request<ConfigView>("/config"),
  configSchema: () => request<ConfigSchema>("/config/schema"),
  saveSource: (original: string | null, version: string, draft: SourceDraft) =>
    request<ConfigView>(`/config/sources/${encodeURIComponent(original ?? "_new")}`, {
      method: "PUT",
      body: JSON.stringify({ version, ...draft }),
    }),
  deleteSource: (name: string, version: string) =>
    request<ConfigView>(
      `/config/sources/${encodeURIComponent(name)}?version=${encodeURIComponent(version)}`,
      { method: "DELETE" },
    ),
  saveConfigSection: (section: "export" | "rack", version: string, value: object | null) =>
    request<ConfigView>(`/config/${section}`, {
      method: "PUT",
      body: JSON.stringify({ version, value }),
    }),
  testDraft: (original: string | null, draft: SourceDraft) =>
    request<SourceTest>("/config/test", {
      method: "POST",
      body: JSON.stringify({ original, ...draft }),
    }),
  sshKey: () => request<SshKey>("/config/ssh-key"),
  createSshKey: () => request<SshKey>("/config/ssh-key", { method: "POST" }),
  restoreBackup: (file: File) =>
    request<RestoreResult>("/backup/restore", {
      method: "POST",
      headers: { "Content-Type": "application/zip" },
      body: file,
    }),
  network: () => request<NetworkInfo>("/network"),
  search: (q: string) =>
    request<SearchHit[]>(`/search?q=${encodeURIComponent(q)}`),
  scan: () =>
    request<{ id: number; status: string }>("/scans", { method: "POST" }),
  emergency: () => request<{ markdown: string }>("/emergency"),
  saveEmergency: (markdown: string) =>
    request<{ markdown: string }>("/emergency", {
      method: "PUT",
      body: JSON.stringify({ markdown }),
    }),
  runbooks: () => request<RunbookSummary[]>("/runbooks"),
  rebuildOrder: () => request<RebuildStep[]>("/rebuild-order"),
  runbook: (id: number) => request<Runbook>(`/runbooks/${id}`),
  saveTask: (
    id: number,
    task: { key?: string; text?: string; done: boolean },
  ) =>
    request<Runbook>(`/runbooks/${id}/tasks`, {
      method: "PUT",
      body: JSON.stringify(task),
    }),
  deleteTask: (id: number, key: string) =>
    request<Runbook>(`/runbooks/${id}/tasks?key=${encodeURIComponent(key)}`, {
      method: "DELETE",
    }),
  /** Replaces the tags set by hand and returns them as stored. */
  saveTags: (id: number, tags: string[]) =>
    request<string[]>(`/entities/${id}/tags`, {
      method: "PUT",
      body: JSON.stringify({ tags }),
    }),
  saveNote: (id: number, markdown: string) =>
    request(`/entities/${id}/note`, {
      method: "PUT",
      body: JSON.stringify({ markdown }),
    }),
};

/** The list with one hint in its new state, after it was accepted or taken back. */
export const withFinding = (findings: Finding[], changed: Finding) =>
  findings.map((f) => (f.entity.id === changed.entity.id && f.key === changed.key ? changed : f));
