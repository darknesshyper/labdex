# Changelog

All notable changes to Labdex are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/). Releases are cut as described in
[docs/RELEASING.md](docs/RELEASING.md).

## [Unreleased]

### Added
- Compose files of Docker hosts Labdex does not run on, read through a small agent there that masks secrets before it sends a file (`agent_url` and `agent_token` on the `docker` source, #110).
- Uptime Kuma as a source: entries show which monitor watches them and its status, and the security hints list domains without a monitor (#103).
- Tags such as "production" or "media" on every entry, set in the UI or with the container label `labdex.tags`, to filter the inventory, topology and network pages (#100).
- Add devices without an API by hand, such as a router, switch or UPS, and connect them to what they supply. They survive every scan and appear in the inventory, topology, network overview, export, runbooks and under "If this goes down" (#98).
- Rebuild runbooks give the dump and restore commands for PostgreSQL, MariaDB, MySQL and MongoDB containers.
- Rebuild runbooks and the emergency handbook include your notes on the host and everything on it, and a page of emergency information that you write on the Runbooks page.
- Traefik domains list their middlewares (names only), so forward auth, IP allow lists and rate limits are visible on the domain page and in the export (#184).
- Proxmox Backup Server as a source: last backup, verification and retention per VM and LXC, the restore command in the runbook, and hints for missing, old or failed backups (#60).
- The inventory page offers the whole inventory as a CSV download for a spreadsheet (#182).
- Updates page and a box on each container's page show newer versions of the images in use. Off by default, because it asks the registries on the internet; turn it on per Docker source with `check_updates` (#75).
- Start a scan from outside, for example after a deployment, with `POST /api/hooks/scan` and its own token `LABDEX_SCAN_HOOK_TOKEN` (#91).
- Prometheus metrics about the last scan, the sources and the database at `/metrics`, turned on with `LABDEX_METRICS=1` (#92).
- Download a backup of everything Labdex stores and restore it on the sources page, or with `/api/backup` (#93).
- HTTPS domains show who issued their certificate and when it expires, read with a TLS handshake; a security hint warns 14 days before. Turn it off per proxy source with `check_certificates: false` (#76).
- Italian translation of the web UI (#186).
- AdGuard Home and Pi-hole appear as DNS servers with their blocklists, custom rules, upstream servers and clients or groups; the runbook of their host lists what to enter again (#112).
- Download the topology as SVG, PNG or draw.io file, with the boxes where you moved them (#77).
- Proxmox nodes show their storages, ZFS pools, disks, bridges and VLANs, and the runbook of a VM or LXC lists the storages and bridges it needs on the node (#89).
- Install on Proxmox VE with one command, without Docker; a template for Unraid and a file for TrueNAS (#101).
- With a login, the first start leads to the Sources page instead of asking for a config file (#101).
- Linux hosts show their CPU cores and memory, read over SSH from `nproc` and `/proc/meminfo` (#185).
- Keyboard users can skip the header and jump straight to the main content (#156).
- Download the machines as an Ansible inventory, grouped by kind, Proxmox node and Compose project, or as CSV files to import in NetBox (#78).
- The Runbooks page shows for every host what is missing to rebuild it, such as files Labdex could not read, a missing backup or secrets to store, with the most gaps first (#229).
- A rebuild order over all hosts, on the Runbooks page, in the emergency handbook and in the export: nodes, DNS servers and reverse proxies first, and every host after what it needs (#230).
- Accept a security hint that is on purpose, with an optional reason: it is hidden and sends no notification until you undo it (#231).
- Cloudflare Tunnel as a source: the Security page lists what is reachable from the internet, with the public hostname and the services behind it, and entries say when they are public (#232).
- AI assistants can look things up in Labdex through a read-only MCP server at `/mcp`: search, details, dependencies, runbooks and recent changes. Off by default, turned on with `LABDEX_MCP=1`, and only with an API token (#233).

### Changed
- Large homelabs and long scan histories are much faster: a scan no longer reads every kept scan and reads up to 8 sources at the same time, and entry pages, runbooks, the export and the search take less time.
- The pages of the Markdown export no longer carry the scan number and time, only the overview and the handbook do. The Git history of an export now shows which pages really changed; the first export after the update changes every page once.
- When a source cannot be read, the inventory names it, and the Runbooks page keeps showing the last complete runbook of a host that is missing for that reason.
- The emergency handbook shows the sections of a runbook in the same order as the Markdown export, and Proxmox notes keep their line breaks there. In both, the Docker version to install has its own heading.

### Fixed
- A page removed from the Git export is also removed from the repository when the commit failed the first time.
- Renaming a source in `config.yaml` no longer turns its entries into new ones; notes and runbook tasks stay.
- A renewed DHCP lease is no longer listed as a change or sent as a notification.
- In the topology, Tab highlights each box, screen readers announce its name and kind, and Enter opens the entry (#188).
- The note editor keeps the draft and shows an error when a save fails (#176).
- Traefik routers with `tls: true` and no further TLS settings are shown as HTTPS (#76).
- Masking covers more ways to write a secret in commands, headers, addresses and config files, and more names of variables. The next scan may list the affected entries as changed; scans stored earlier keep their values. Switches in unit files such as `PrivateTmp=yes` are no longer masked.
- Changes: an item that disappears while its source cannot be read is recorded as removed once the source answers again, and one that comes back unchanged is recorded as added. A scan that was cut off by a restart no longer looks like it is still running.
- A restart no longer postpones the scheduled scan: the interval counts from the last scan, and an overdue scan runs two minutes after the start.
- The page of a container no longer fails when its Compose file has `services` as a list.
- A restart of a container, service or host is no longer listed as a change or sent as a notification. A container that stopped still is.
- A Proxmox node that is switched off no longer fails the whole cluster: its guests keep what was last known about them.
- A container that is removed while it is being read no longer fails its Docker source.
- SSH connections to Linux hosts are closed after each scan.
- A missing `config.yaml`, for example because a folder is not mounted, stops the scan with a message instead of recording everything as removed.

## [0.3.0] - 2026-12-21

### Added
- Read-only API tokens for scripts and tools such as Home Assistant, created and revoked on the sources page or set with `LABDEX_API_TOKEN` (#63).
- Security hint for containers that mount a sensitive host folder (`/`, `/etc`, `/root`, `/boot`, `/var/lib/docker`) read-write (#160).
- Notifications after a scan with changes or new security hints, to ntfy, Gotify, Discord, Slack or a webhook, set under `notify:` in `config.yaml` (#62).
- Compare any two scans on the changes page, or with `GET /api/changes?from=&to=` (#99).

### Changed
- A Compose or unit file that is new or gone shows its lines in the changes view, like a changed one (#90).

### Fixed
- Signing in again within a second of the previous sign-in could end at the login page if that session was signed out.
- An unknown entry or runbook id, or a failed request, shows a message instead of an empty page (#136).

## [0.2.0] - 2026-12-20

### Security
- Write requests need the UI's `X-Labdex-CSRF` header in every login mode, not only with a
  password. Scripts that call the API with POST, PUT or DELETE must send `X-Labdex-CSRF: 1`.
- New `LABDEX_ALLOWED_HOSTS` limits the host names Labdex answers to (DNS rebinding).
- Security headers (CSP, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`).
- The API docs moved to `/api/docs` and `/api/openapi.json`, behind the login.
- `LABDEX_AUTH=proxy` without `LABDEX_AUTH_TRUSTED_PROXIES` logs a warning at startup.
- Logging out ends the session on the server side too, a new password ends all sessions, and
  sessions last 14 days instead of 30. Everyone logs in once more after the update.
- Behind a proxy listed in `LABDEX_AUTH_TRUSTED_PROXIES`, the login pause after five wrong
  passwords applies per forwarded address instead of to everyone.
- Scheduled scans run at most every 5 minutes; list limits, ids, notes (100,000 characters)
  and runbook tasks (2,000) are checked, so bad input gets a 422 instead of a server error.
- Masking now also covers credentials in URLs inside any value, secret options in container
  commands, Compose files and unit files, and names with `PWD` or `DSN`. Scans stored before
  this version keep what they recorded; the next scan stores masked values and lists them
  once as changed.
- Compose file paths from container labels are only read inside the mounted folder, and only
  files that are a YAML mapping are stored. Non-UTF-8 files no longer fail the Docker source.

### Added
- Search across everything in the last scan (names, ports, images, IPs, env var names, paths, Compose and unit files, notes), from a box in the header or with the `/` key (#64).
- Add, edit and delete sources and set the export and rack height on the sources page; changes are written back to `config.yaml` with comments kept, a backup and a check for edits by hand. Needs a login or `LABDEX_CONFIG_EDIT=true` (#119).
- Password and token options written as `${VARIABLE}` in `config.yaml` are read from the environment; on the sources page only `${LABDEX_SECRET_*}` variables can be entered (#119).
- Labdex can create its own SSH key for Linux sources and shows the setup commands per source type (#119).

### Fixed
- Only one scan runs at a time; "Scan now" during a running scan says so instead of
  starting a second one (#128).
- The last complete runbook of each host is kept after every scan, not only when the
  export runs or is downloaded; downloads no longer change it (#129).
- Changes page no longer scrolls sideways on a phone when a scan has a long label.

### Changed
- The result of each source is stored per scan (status, error, number of items, duration);
  the database is migrated on startup. Source names containing ": " no longer confuse
  which runbooks count as complete (#131).
- Source options in `config.yaml` are checked on load: a missing option, a wrong value
  or an unknown option (typo) is named. An unknown source type is now an error too (#133).

## [0.1.0] - 2026-12-19

First public release. Everything below is new.

### Sources
- Proxmox VE: nodes, VMs and LXCs with their IP addresses (#20).
- Docker: containers with ports, volumes, networks, labels and Compose metadata;
  Compose files shown with secrets masked (#1, #2, #16).
- Linux hosts over SSH: systemd services and their unit files (#18). Optional
  `sudo_ss` links ports to services that run as root.
- Ports opened by a child process (e.g. node started by `yarn start`) count for the service.
- Reverse proxies: Traefik, Nginx Proxy Manager and Caddy, with each route linked to
  the service it reaches (#25).
- AdGuard Home and Pi-hole: DNS records and DHCP leases linked to their hosts (#39).

### Documentation
- Inventory, topology graph and a page per host, VM, container and service.
- Rebuild runbook per host with a checklist of open tasks (#34).
- Markdown and Mermaid export, optionally committed to a Git repository (#33); the last
  complete runbook is kept when a scan is incomplete (#51).
- Rackula layout export of the physical hosts (#44); rack height from `rack.height` in `config.yaml` (#121).
- Your own notes on a container from `labdex.*` labels (#94).
- "If this goes down": what depends on each host, VM and container (#95).
- Offline emergency handbook: every runbook in one HTML file (#104).
- Runbooks for Proxmox VMs and LXCs: settings, disks and bind mounts, network,
  passthrough devices, backup jobs, snapshots and a `qm create` / `pct create` command.
- Proxmox notes are shown as plain text; the HTML banner of the community scripts is left out.

### Changes and checks
- Change view: compare any scan with the one before it; scan schedule set in the UI (#35).
- Light-weight security hints, such as privileged containers and exposed ports (#36).
- Partial scans keep the last data of a failed source for matching (#40).
- Network overview of IP addresses and ports, with conflicts (#96).

### Interface
- Long lines (package lists, unit files) no longer widen the runbook, entity and
  changes pages.
- Inventory cards stack in columns, without large gaps between rows.
- English by default with a language switcher; German included (#23, #24).
- Light and dark theme, icons per kind, logo and favicon (#30, #42, #67).
- Optional login: a password, or forward auth from a reverse proxy (#43).
- Sources page with the status of every source and a connection test (#82).
- First-run guide when `config.yaml` is missing, broken or lists no sources (#83).
- Help page in the app (#85).

### Operations
- Multi-arch image on GHCR for amd64 and arm64 (#28).
- Database migrations with Alembic, run on startup (#66).
- Version shown in the UI footer and in `GET /api/health`.
- Scan history is pruned: scans older than 180 days are removed, the last 30 are always kept (#81).

[Unreleased]: https://github.com/darknesshyper/labdex/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/darknesshyper/labdex/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/darknesshyper/labdex/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/darknesshyper/labdex/releases/tag/v0.1.0
