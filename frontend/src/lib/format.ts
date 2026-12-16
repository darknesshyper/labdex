/** Labels and formatting for entity attributes. Unknown keys fall back to the raw key. */

export const sectionLabel: Record<string, string> = {
  unit: "Unit",
  image: "Image",
  runtime: "Laufzeit",
  network: "Netzwerk",
  storage: "Daten",
  config: "Konfiguration",
  compose: "Compose",
};

export const fieldLabel: Record<string, string> = {
  reference: "Image",
  digest: "Digest",
  created: "Gebaut am",
  state: "Status",
  health: "Healthcheck",
  started_at: "Gestartet",
  restart_policy: "Restart-Policy",
  restart_count: "Neustarts",
  user: "Benutzer",
  command: "Command",
  entrypoint: "Entrypoint",
  privileged: "Privileged",
  memory_limit_bytes: "RAM-Limit",
  cpu_limit: "CPU-Limit",
  ports: "Veröffentlichte Ports",
  exposed_only: "Nur intern",
  networks: "Netzwerke",
  volumes: "Volumes",
  binds: "Bind-Mounts",
  env: "Umgebungsvariablen",
  project: "Projekt",
  service: "Service",
  file: "Compose-Datei",
  working_dir: "Arbeitsverzeichnis",
  depends_on: "Hängt ab von",
  address: "Adresse",
  docker_version: "Docker-Version",
  os: "Betriebssystem",
  cpus: "CPUs",
  memory_bytes: "RAM",
  memory_mb: "RAM (MB)",
  cores: "Kerne",
  status: "Status",
  vmid: "VMID",
  ips: "IP-Adressen",
  tls: "TLS",
  name: "Name",
  source: "Quelle",
  target: "Ziel im Container",
  read_only: "Nur lesen",
  files: "Dateien",
  description: "Beschreibung",
  origin: "Herkunft",
  enabled: "Autostart",
  restart: "Restart",
  exec_start: "ExecStart",
  group: "Gruppe",
  environment_files: "EnvironmentFile",
  kernel: "Kernel",
  listening_ports: "Lauschende Ports",
  manual_packages: "Manuell installierte Pakete",
  process: "Prozess",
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
  return isNaN(d.getTime()) ? s : d.toLocaleString("de-DE");
}

export function formatValue(key: string, v: unknown): string {
  if (key === "origin") return v === "custom" ? "selbst angelegt" : "aus Paket";
  if (typeof v === "boolean") return v ? "ja" : "nein";
  if (typeof v === "number" && key.endsWith("_bytes")) return bytes(v);
  if (typeof v === "string" && /(_at|created)$/.test(key)) return date(v);
  if (Array.isArray(v) && v.every((x) => typeof x !== "object"))
    return v.join(", ");
  if (typeof v === "object" && v !== null) return JSON.stringify(v);
  return String(v);
}

export const composeError: Record<string, string> = {
  service_not_found:
    "Dieser Service steht in keiner der eingelesenen Compose-Dateien.",
  no_file: "Für dieses Projekt ist keine Compose-Datei bekannt.",
  no_path_map:
    "Für diese Docker-Quelle ist in config.yaml kein path_map eingetragen. Siehe README, Abschnitt „Compose files“.",
  not_mounted:
    "Kein Eintrag in path_map passt zu diesem Pfad. Prüfe den Pfad links im path_map und den Mount in compose.example.yaml.",
  not_found: "Die Datei existiert unter dem gemounteten Pfad nicht.",
  too_large: "Die Datei ist größer als 256 KB.",
  invalid_yaml:
    "Die Datei ist kein gültiges YAML. Sie wird nicht gespeichert, weil Secrets darin nicht maskiert werden könnten.",
};

/** How a relation reads from the point of view of the entity being shown. */
export function relationLabel(type: string, direction: "in" | "out"): string {
  const labels: Record<string, [string, string]> = {
    runs_on: ["Läuft auf", "Darauf läuft"],
    depends_on: ["Braucht", "Wird gebraucht von"],
    routes_to: ["Leitet weiter an", "Erreichbar über"],
    member_of: ["Teil von", "Enthält"],
    mounts: ["Nutzt", "Genutzt von"],
  };
  const pair = labels[type];
  return pair ? pair[direction === "out" ? 0 : 1] : type;
}
