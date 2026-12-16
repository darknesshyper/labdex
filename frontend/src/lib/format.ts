/** Labels and formatting for entity attributes. Unknown keys fall back to the raw key. */

export const sectionLabel: Record<string, string> = {
  unit: "Unit",
  image: "Image",
  runtime: "Runtime",
  network: "Network",
  storage: "Storage",
  config: "Configuration",
  compose: "Compose",
};

export const fieldLabel: Record<string, string> = {
  reference: "Image",
  digest: "Digest",
  created: "Built",
  state: "State",
  health: "Healthcheck",
  started_at: "Started",
  restart_policy: "Restart policy",
  restart_count: "Restarts",
  user: "User",
  command: "Command",
  entrypoint: "Entrypoint",
  privileged: "Privileged",
  memory_limit_bytes: "Memory limit",
  cpu_limit: "CPU limit",
  ports: "Published ports",
  exposed_only: "Internal only",
  networks: "Networks",
  volumes: "Volumes",
  binds: "Bind mounts",
  env: "Environment variables",
  project: "Project",
  service: "Service",
  file: "Compose file",
  working_dir: "Working directory",
  depends_on: "Depends on",
  address: "Address",
  docker_version: "Docker version",
  os: "Operating system",
  cpus: "CPUs",
  memory_bytes: "Memory",
  memory_mb: "Memory (MB)",
  cores: "Cores",
  status: "Status",
  vmid: "VMID",
  ips: "IP addresses",
  ips_source: "IP source",
  ips_error: "IP lookup failed",
  tls: "TLS",
  name: "Name",
  source: "Source",
  target: "Target in container",
  read_only: "Read-only",
  files: "Files",
  description: "Description",
  origin: "Origin",
  enabled: "Starts at boot",
  restart: "Restart",
  exec_start: "ExecStart",
  group: "Group",
  environment_files: "EnvironmentFile",
  kernel: "Kernel",
  listening_ports: "Listening ports",
  manual_packages: "Manually installed packages",
  process: "Process",
  port: "Port",
};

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
  return isNaN(d.getTime()) ? s : d.toLocaleString();
}

export function formatValue(key: string, v: unknown): string {
  if (key === "origin") return v === "custom" ? "custom" : "from package";
  if (key === "ips_source")
    return (
      {
        guest_agent: "QEMU guest agent",
        lxc_interfaces: "container interfaces",
        config: "static, from config",
      }[String(v)] ?? String(v)
    );
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "number" && key.endsWith("_bytes")) return bytes(v);
  if (typeof v === "string" && /(_at|created)$/.test(key)) return date(v);
  if (Array.isArray(v) && v.every((x) => typeof x !== "object"))
    return v.join(", ");
  if (typeof v === "object" && v !== null) return JSON.stringify(v);
  return String(v);
}

export const composeError: Record<string, string> = {
  service_not_found:
    "This service is not defined in any of the Compose files that were read.",
  no_file: "No Compose file is known for this project.",
  no_path_map:
    'This Docker source has no path_map in config.yaml. See the README, section "Compose files".',
  not_mounted:
    "No path_map entry matches this path. Check the host path on the left of path_map and the mount in compose.example.yaml.",
  not_found: "The file does not exist at the mounted path.",
  too_large: "The file is larger than 256 KB.",
  invalid_yaml:
    "The file is not valid YAML. It is not stored because secrets in it could not be masked.",
};

/** How a relation reads from the point of view of the entity being shown. */
export function relationLabel(type: string, direction: "in" | "out"): string {
  const labels: Record<string, [string, string]> = {
    runs_on: ["Runs on", "Runs"],
    depends_on: ["Needs", "Needed by"],
    routes_to: ["Routes to", "Reachable via"],
    member_of: ["Part of", "Contains"],
    mounts: ["Uses", "Used by"],
  };
  const pair = labels[type];
  return pair ? pair[direction === "out" ? 0 : 1] : type;
}
