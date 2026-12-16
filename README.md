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
   VM and LXC IP addresses come from the running guest: for VMs via the QEMU guest agent (enable it in the VM options and install `qemu-guest-agent`), for LXCs via the container's interfaces. On Proxmox VE 9, PVEAuditor already includes the `VM.GuestAgent.Audit` privilege needed for the agent. On Proxmox VE 8 the agent call needs `VM.Monitor`, which PVEAuditor lacks; without it Labdex falls back to static addresses from the guest config (`ipconfigN`, `netN ip=`) and shows the error on the guest page.
3. Docker: expose the socket through [docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy) with `POST=0`. See `compose.example.yaml`.
4. `docker compose -f compose.example.yaml up -d`

### Linux hosts (SSH)

For services that run directly on a host (systemd), Labdex logs in over SSH as a dedicated user **without sudo** and runs read-only commands: `systemctl list-units/show/cat`, `ss -tln`, `apt-mark showmanual`, `/etc/os-release`.

1. Create a key in the data folder: `ssh-keygen -t ed25519 -N "" -f data/ssh/id_ed25519`
2. On each host:
   ```bash
   sudo useradd --system --create-home --shell /bin/bash labdex
   sudo install -d -m 700 -o labdex -g labdex ~labdex/.ssh
   echo "<content of data/ssh/id_ed25519.pub>" | sudo tee ~labdex/.ssh/authorized_keys
   sudo chown labdex:labdex ~labdex/.ssh/authorized_keys && sudo chmod 600 ~labdex/.ssh/authorized_keys
   ```
3. Add a `linux` source to `config.yaml` (see `config.example.yaml`).

What you get: every service you created yourself (units outside `/lib/systemd`), plus package services that listen on a port, with their unit file and drop-ins (secrets in `Environment=` masked), user, working directory and ports. The host page lists OS, kernel, listening ports and manually installed packages. Host keys are trusted on first use and stored in `data/ssh/known_hosts`; a changed key is refused.

Without root, `ss` cannot see which process owns a port of another user, so some services show no ports. The host's port list is always complete.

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

Code, comments, commits, issues, pull requests and docs are in English. English is also the default UI language and the fallback for translations.

## License

[MIT](LICENSE)
