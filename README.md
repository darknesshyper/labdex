# Labdex

**Homelab documentation that writes itself.** Labdex reads your Proxmox cluster, Docker hosts and reverse proxy, read-only, and turns them into always-current documentation: what runs, how it runs, and how to rebuild it when a server dies.

> Status: early development (v0.1 in progress). Not ready for production use yet.

![Topology](docs/screenshot-topology.png)

## Why

Every homelab has documentation that is out of date the day after it was written. Network scanners only see open ports from the outside. Labdex looks from the inside: container configs, Compose files, systemd units, VM settings and proxy routes, and keeps a history of what changed.

| | What Labdex captures |
| --- | --- |
| **What runs** | Proxmox nodes, VMs, LXCs, Docker hosts, containers, domains |
| **How it runs** | Images and tags, ports, volumes, networks, env vars (secrets masked), Compose project, VM resources, which domain routes where |
| **How to rebuild it** *(planned)* | A generated runbook per host: VM config, packages, Compose and unit files, proxy routes, and which paths belong in your backup |

Your own notes on every service survive every scan.

## Quick start (demo data)

```bash
docker build -t labdex .
docker run --rm -p 8000:8000 -e LABDEX_DEMO=1 labdex
```

Open http://localhost:8000.

## Connect your homelab

1. Copy `config.example.yaml` to `data/config.yaml` and fill in your sources.
2. Proxmox: create an API token with the **PVEAuditor** role.
3. Docker: expose the socket through [docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy) with `POST=0`. See `compose.example.yaml`.
4. `docker compose -f compose.example.yaml up -d`

### Compose files

Docker only tells Labdex *where* a Compose file is, not what is in it. To show the file:

1. Mount the folder that holds your Compose projects read-only into Labdex (see the commented lines in `compose.example.yaml`).
2. Tell Labdex how host paths map to that mount, per Docker source in `config.yaml`:

```yaml
options:
  path_map:
    /srv: /hostfs/srv                    # Linux
    "C:\\Users\\you": /hostfs/home    # Windows (Docker Desktop)
```

Each Compose project then gets its own page with the file, every secret-looking value masked, and changes to it show up in the history. Files that are not valid YAML are not stored at all, because their secrets could not be masked. YAML comments are not kept.

Labdex has no login yet: run it on your LAN or behind your reverse proxy with authentication.

## Security

- Read-only everywhere: PVEAuditor role, socket proxy without POST.
- Values of variables that look like secrets (`*PASSWORD*`, `*TOKEN*`, `*KEY*`, …) are masked before they are stored.
- No telemetry. Everything stays on your machine.

## Roadmap

- **v0.1 Core:** Proxmox and Docker collectors, matcher, SQLite, API, demo homelab
- **v0.2 UI:** reverse-proxy and systemd (SSH) collectors, topology, page per service, notes
- **v0.3 History:** scheduled scans, change view, Markdown and Mermaid export to a Git repo, rebuild runbooks
- **v1.0:** polished release

## Development

```bash
cd backend && uv sync && LABDEX_DEMO=1 uv run uvicorn app.main:app --reload
cd frontend && npm install && npm run dev   # proxies /api to :8000
```

Tests: `cd backend && uv run pytest`

## License

[MIT](LICENSE)
