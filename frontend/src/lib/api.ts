export type Entity = {
  id: number;
  source: string;
  kind: string;
  external_id: string;
  name: string;
};

export type Change = {
  kind: "added" | "removed" | "modified";
  diff: Record<string, { old: unknown; new: unknown }>;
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
  related: {
    type: string;
    direction: "in" | "out";
    entity: Pick<Entity, "id" | "kind" | "name">;
  }[];
  changes: {
    scan_id: number;
    kind: string;
    diff: Record<string, { old: unknown; new: unknown }>;
  }[];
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
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json();
}

export const api = {
  entities: () => request<Entity[]>("/entities"),
  entity: (id: number) => request<EntityDetail>(`/entities/${id}`),
  topology: () => request<Topology>("/topology"),
  changes: () => request<Change[]>("/changes"),
  scans: () => request<Scan[]>("/scans"),
  scan: () =>
    request<{ id: number; status: string }>("/scans", { method: "POST" }),
  saveNote: (id: number, markdown: string) =>
    request(`/entities/${id}/note`, {
      method: "PUT",
      body: JSON.stringify({ markdown }),
    }),
};

export const kindLabel: Record<string, string> = {
  node: "Proxmox-Nodes",
  vm: "VMs",
  lxc: "LXC-Container",
  docker_host: "Docker-Hosts",
  container: "Container",
  service: "systemd-Dienste",
  domain: "Domains",
  compose_project: "Compose-Projekte",
  linux_host: "Linux-Hosts",
};
