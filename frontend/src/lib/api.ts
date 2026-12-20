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

export type Finding = {
  severity: "high" | "medium" | "low";
  kind: string;
  text: string;
  params: Record<string, string | number>;
  entity: Pick<Entity, "id" | "kind" | "name">;
};

export type EntityDetail = {
  entity: Entity;
  attributes: Record<string, unknown>;
  note: string;
  compose_service: {
    project: Pick<Entity, "id" | "kind" | "name">;
    service: string;
    blocks: { path: string; yaml: string }[];
    reason: string | null;
  } | null;
  impact: {
    id: number;
    depth: number;
    via: string;
    through: number;
    entity: Pick<Entity, "id" | "kind" | "name">;
  }[];
  related: {
    type: string;
    direction: "in" | "out";
    entity: Pick<Entity, "id" | "kind" | "name">;
  }[];
  changes: {
    scan_id: number;
    scan_started_at: string;
    kind: "added" | "removed" | "modified";
    diff: Record<string, FieldDiff>;
  }[];
  findings: Finding[];
};

export type Topology = {
  scan_id: number | null;
  nodes: Pick<Entity, "id" | "kind" | "name" | "source">[];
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

export type RunbookTask = {
  key: string;
  kind: string;
  params: Record<string, string>;
  text: string;
  custom: boolean;
  done: boolean;
};

export type RunbookSummary = Pick<Entity, "id" | "kind" | "name"> & {
  open_tasks: number;
  steps: number;
};

export type RunbookGuest = {
  vmid: string;
  command: string;
  settings: Record<string, string>;
  disks: {
    key: string;
    storage: string | null;
    size_gb: number | null;
    mount: string | null;
    bind: boolean;
    value: string;
  }[];
  network: Record<string, string>;
  passthrough: Record<string, string>;
  cloud_init: Record<string, string>;
  notes: string | null;
  backup_jobs: {
    id: string;
    schedule: string | null;
    storage: string | null;
    mode: string | null;
    enabled: boolean;
    pool: string | null;
    certain: boolean;
  }[] | null;
  snapshots: { name: string; time: number | null; description: string | null }[];
};

export type Runbook = {
  host: Pick<Entity, "id" | "kind" | "name">;
  impact?: (Pick<Entity, "id" | "kind" | "name"> & { depth: number })[];
  scan_id: number | null;
  incomplete: boolean;
  scan_errors: string[];
  machine: Record<string, unknown>;
  /** Proxmox VM or LXC settings for recreating it; null for other hosts. */
  guest: RunbookGuest | null;
  packages: string[];
  steps: {
    type: "compose" | "service";
    id: number;
    name: string;
    working_dir?: string | null;
    unit?: string | null;
    containers?: string[];
    command: string;
    files: { path: string; content: string | null; error?: string | null }[];
  }[];
  backup: {
    container: string;
    type: "bind" | "volume";
    source: string;
    target: string;
    read_only: boolean;
  }[];
  routes: {
    domain: string;
    target: string;
    proxy: string | null;
    upstreams: string[];
  }[];
  tasks: RunbookTask[];
};

type Ref = Pick<Entity, "id" | "kind" | "name">;
export type NetworkInfo = {
  incomplete: boolean;
  errors: string[];
  addresses: {
    ip: string;
    used_by: Ref[];
    named_by: (Ref & { via: "dns" | "dhcp" })[];
    conflict: boolean;
  }[];
  ports: {
    machine: Ref;
    ports: {
      address: string;
      port: number;
      proto: string;
      by: Ref & { process?: string | null };
      conflict: boolean;
    }[];
  }[];
  conflicts: (
    | { type: "ip"; ip: string; entities: Ref[] }
    | { type: "port"; port: number; proto: string; machine: Ref; entities: (Ref & { process?: string | null })[] }
  )[];
};

export type SetupInfo = {
  state: "demo" | "missing" | "invalid" | "empty" | "ok";
  config_file: string;
  error: string | null;
  sources: number;
};
export type ScheduleInfo = { interval_hours: number; next_run: string | null };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    // The header proves the request comes from this UI (see backend app/auth.py).
    headers: { "Content-Type": "application/json", "X-Labdex-CSRF": "1" },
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

export type SourceStatus = {
  name: string;
  type: string;
  enabled: boolean;
  state: "ok" | "error" | "unknown" | "disabled";
  last_success: string | null;
  entities: number;
  error: string | null;
  /** The scan the error comes from. */
  error_scan: number | null;
  hint: string | null;
};

export type SourceTest = {
  ok: boolean;
  seconds: number;
  entities?: number;
  relations?: number;
  kinds?: Record<string, number>;
  error?: string;
  hint?: string | null;
};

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
  entities: () => request<Entity[]>("/entities"),
  entity: (id: number) => request<EntityDetail>(`/entities/${id}`),
  topology: () => request<Topology>("/topology"),
  changes: (scanId?: number) =>
    request<Change[]>(scanId ? `/changes?scan_id=${scanId}` : "/changes"),
  setup: () => request<SetupInfo>("/setup"),
  schedule: () => request<ScheduleInfo>("/schedule"),
  storage: () => request<StorageInfo>("/storage"),
  saveSchedule: (interval_hours: number) =>
    request<ScheduleInfo>("/schedule", {
      method: "PUT",
      body: JSON.stringify({ interval_hours }),
    }),
  scans: (include?: number | null) =>
    request<Scan[]>(include ? `/scans?include=${include}` : "/scans"),
  security: () => request<Finding[]>("/security"),
  sources: () => request<SourceStatus[]>("/sources"),
  testSource: (name: string) =>
    request<SourceTest>(`/sources/${encodeURIComponent(name)}/test`, {
      method: "POST",
    }),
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
  network: () => request<NetworkInfo>("/network"),
  search: (q: string) =>
    request<SearchHit[]>(`/search?q=${encodeURIComponent(q)}`),
  scan: () =>
    request<{ id: number; status: string }>("/scans", { method: "POST" }),
  runbooks: () => request<RunbookSummary[]>("/runbooks"),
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
  saveNote: (id: number, markdown: string) =>
    request(`/entities/${id}/note`, {
      method: "PUT",
      body: JSON.stringify({ markdown }),
    }),
};
