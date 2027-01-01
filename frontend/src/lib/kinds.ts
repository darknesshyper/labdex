/** Color and icon per entity kind, shared by the inventory, entity pages and the topology.
 *  Colors are CSS variables (layout.css) with a light and a dark value, each at least 3:1
 *  against the card surface. */

type KindStyle = { color: string; icon: string };

// Icons: 24x24 stroke paths (lucide-style), drawn with stroke="currentColor".
const ICONS = {
  server: "M3 4h18v6H3zM3 14h18v6H3zM7 7h.01M7 17h.01",
  monitor: "M3 4h18v12H3zM8 20h8M12 16v4",
  box: "M21 8 12 3 3 8v8l9 5 9-5zM3 8l9 5 9-5M12 13v8",
  layers: "M12 3 2 8l10 5 10-5zM2 13l10 5 10-5M2 18l10 5 10-5",
  terminal: "M4 17l6-5-6-5M12 19h8",
  cube: "M16.5 9.4 7.5 4.2M21 16V8l-9-5-9 5v8l9 5zM3.3 7 12 12l8.7-5M12 22V12",
  gear: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z",
  globe:
    "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18",
  files:
    "M15 2H8a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7zM15 2v5h5M4 6v14a2 2 0 0 0 2 2h10",
  hash: "M4 9h16M4 15h16M10 3 8 21M16 3l-2 18",
  plug: "M12 22v-5M9 8V2M15 8V2M18 8v5a6 6 0 0 1-12 0V8z",
  archive: "M3 4h18v5H3zM5 9v11h14V9M10 13h4",
  router: "M3 14h18v6H3zM7 17h.01M11 17h.01M12 14v-4M8.5 7.5a5 5 0 0 1 7 0M5.5 4.5a9.2 9.2 0 0 1 13 0",
  shield: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z",
  pulse: "M3 12h4l3-8 4 16 3-8h4",
  cloud: "M7 19h10.5a4.5 4.5 0 0 0 .6-8.96A6.5 6.5 0 0 0 5.6 11.2 4 4 0 0 0 7 19z",
  dot: "M12 12h.01",
};

export const KINDS: Record<string, KindStyle> = {
  node: { color: "var(--kind-node)", icon: ICONS.server },
  device: { color: "var(--kind-device)", icon: ICONS.router },
  vm: { color: "var(--kind-vm)", icon: ICONS.monitor },
  lxc: { color: "var(--kind-lxc)", icon: ICONS.box },
  docker_host: { color: "var(--kind-docker-host)", icon: ICONS.layers },
  linux_host: { color: "var(--kind-linux-host)", icon: ICONS.terminal },
  container: { color: "var(--kind-container)", icon: ICONS.cube },
  service: { color: "var(--kind-service)", icon: ICONS.gear },
  domain: { color: "var(--kind-domain)", icon: ICONS.globe },
  compose_project: { color: "var(--kind-compose-project)", icon: ICONS.files },
  dns_record: { color: "var(--kind-dns-record)", icon: ICONS.hash },
  dns_server: { color: "var(--kind-dns-server)", icon: ICONS.shield },
  dhcp_lease: { color: "var(--kind-dhcp-lease)", icon: ICONS.plug },
  monitor: { color: "var(--kind-monitor)", icon: ICONS.pulse },
  public_host: { color: "var(--kind-public-host)", icon: ICONS.cloud },
  backup_store: { color: "var(--kind-backup-store)", icon: ICONS.archive },
};

/** Order of kinds in the inventory and the legend: infrastructure first, names last. */
export const KIND_ORDER = Object.keys(KINDS);

export const kindStyle = (kind: string): KindStyle =>
  KINDS[kind] ?? { color: "var(--color-subtle)", icon: ICONS.dot };
