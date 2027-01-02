<p align="center"><img src="docs/logo.svg" alt="" width="96" height="96"></p>

<h1 align="center">Labdex</h1>

<p align="center"><b>Homelab documentation that writes itself.</b></p>

Labdex reads your Proxmox cluster, Docker hosts, systemd services and reverse proxies, read-only, and turns them into always-current documentation: an inventory, a topology, a rebuild runbook per host and a Markdown export for your docs repo.

> Status: early releases (0.x). Expect rough edges and changes between versions, and please [report problems](https://github.com/darknesshyper/labdex/issues/new/choose).

```bash
docker run --rm -p 8000:8000 -e LABDEX_DEMO=1 ghcr.io/darknesshyper/labdex:latest   # then open http://localhost:8000
```

![Labdex: inventory, topology, a container page, a rebuild runbook and security hints](docs/demo.gif)

## Why

Every homelab has documentation that is out of date the day after it was written. Network scanners only see open ports from the outside. Labdex looks from the inside: container configs, Compose files, systemd units, VM settings and proxy routes, and keeps a history of what changed.

| | What Labdex captures |
| --- | --- |
| **What runs** | Proxmox nodes, VMs, LXCs, Docker and Linux hosts, containers, systemd services, domains, DNS servers, DNS records and DHCP leases |
| **How it runs** | Images and tags, ports, volumes, networks, env vars (secrets masked), Compose project, VM resources, which domain routes where |
| **How to rebuild it** | A generated runbook per host: VM config, packages, Compose and unit files, proxy routes, and which paths belong in your backup |

Your own notes on every service survive every scan.

## Quick start (demo data)

```bash
docker run --rm -p 8000:8000 -e LABDEX_DEMO=1 ghcr.io/darknesshyper/labdex:latest
```

Images are built for `linux/amd64` and `linux/arm64` (e.g. Raspberry Pi 4/5). Tags: `main` follows the main branch, `X.Y.Z` / `X.Y` are releases, `latest` is the newest release, `sha-…` pins a single commit. To build it yourself: `docker build -t labdex .`

Open http://localhost:8000.

## Install

| On | How |
| --- | --- |
| [Proxmox VE](#proxmox-ve) | One command creates a container with Labdex |
| [Docker](#docker-compose) | Compose file with a read-only socket proxy |
| [Unraid](#unraid) | Template for the Docker page |
| [TrueNAS](#truenas) | YAML for a custom app |

### Proxmox VE

From version 0.4.0. In the shell of a Proxmox VE 9 node:

```bash
bash -c "$(curl -fsSL https://github.com/darknesshyper/labdex/releases/latest/download/proxmox.sh)"
```

The script shows what it will do and asks before it starts. It creates an unprivileged Debian container (2 CPU cores, 1 GB memory, 4 GB disk, address from DHCP) and installs Labdex in it as a systemd service, without Docker. Labdex gets a password and a new read-only user on this Proxmox VE (`labdex@pve`, role PVEAuditor), then runs its first scan. The script prints the address and the password at the end.

- **Update:** `pct exec <ID> -- labdex update` on the node. Settings and data stay. If the new version does not start, the one before comes back.
- **New password:** `pct exec <ID> -- labdex password`
- **Files:** `pct enter <ID>` opens a shell in the container. `/data` is the data folder with `config.yaml`. The [settings](#settings) are in `/etc/labdex.env`; run `systemctl restart labdex` after a change.
- **Remove:** destroy the container, then run `pveum user delete labdex@pve`.

To install without questions, set `var_unattended=yes` and what should differ from the defaults:

```bash
export var_unattended=yes var_net=10.0.10.50/24 var_gateway=10.0.10.1
bash -c "$(curl -fsSL https://github.com/darknesshyper/labdex/releases/latest/download/proxmox.sh)"
```

The others are `var_ctid`, `var_hostname`, `var_cpu`, `var_ram` (MB), `var_disk` (GB), `var_container_storage`, `var_brg` (bridge), `var_vlan`, `var_password`, and `var_proxmox=no` if Labdex should not read this Proxmox VE.

### Docker Compose

1. Copy `compose.example.yaml` to a new folder and create the folder `data` next to it.
2. Labdex runs as user id 1000 inside the image, so `data/` must belong to it: `sudo chown -R 1000:1000 data`. If it does not, Labdex stops at startup and says so.
3. `docker compose -f compose.example.yaml up -d`

### Unraid

1. Fetch the template in the terminal of Unraid:
   ```bash
   wget -O /boot/config/plugins/dockerMan/templates-user/my-Labdex.xml https://raw.githubusercontent.com/darknesshyper/labdex/main/install/unraid/labdex.xml
   ```
2. Under **Docker > Add Container**, choose **Labdex** as the template, enter a password and click **Apply**.

### TrueNAS

1. Create a dataset for the data and let the user `apps` (568) write to it.
2. Under **Apps > Discover Apps**, open the menu ⋮, choose **Install via YAML** and name the app `labdex`.
3. Paste [this file](install/truenas/compose.yaml), with the path of your dataset and a password.

On Unraid and TrueNAS, Labdex runs with the user id of the system. Git does not push over SSH that way, so use an HTTPS remote for the [Git export](#markdown-export).

## Connect your homelab

With a [login](#login), which every install above except Docker Compose turns on, add your sources on the [Sources page](#sources-page). Or copy `config.example.yaml` to `config.yaml` in the data folder and fill them in.

- Proxmox: create an API token with the **PVEAuditor** role.
  VM and LXC IP addresses come from the running guest: for VMs via the QEMU guest agent (enable it in the VM options and install `qemu-guest-agent`), for LXCs via the container's interfaces. On Proxmox VE 9, PVEAuditor already includes the `VM.GuestAgent.Audit` privilege needed for the agent. On Proxmox VE 8 the agent call needs `VM.Monitor`, which PVEAuditor lacks; without it Labdex falls back to static addresses from the guest config (`ipconfigN`, `netN ip=`) and shows the error on the guest page.
  Nodes show their storages, ZFS pools, disks, bridges and VLANs; the same role covers that. Disks are listed without SMART data, so a scan does not wake sleeping disks. How full a storage is counts as a reading, not as a change.
- Docker: expose the socket through [docker-socket-proxy](https://github.com/Tecnativa/docker-socket-proxy) with `POST=0`. See `compose.example.yaml`.

Until the first scan, the inventory page shows what is still missing: no `config.yaml`, a file that cannot be read (with line and column, never option values), or no sources yet. Each source's options are checked when the file is loaded: a missing required option, a value of the wrong kind or an option the source type does not know (a typo) is named in the message. `GET /api/setup` returns the same state.

### Settings

Everything about the sources lives in `config.yaml`. Labdex itself is configured with environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `LABDEX_DATA_DIR` | `/data` in the image | Database, SSH keys and `known_hosts`, session key |
| `LABDEX_CONFIG_FILE` | `/data/config.yaml` in the image | The sources and the export |
| `LABDEX_SCAN_INTERVAL_HOURS` | `24` | Time between scheduled scans; can also be changed in the UI |
| `LABDEX_KEEP_SCANS_DAYS` | `180` | Scans older than this are deleted after each scan; `0` keeps everything |
| `LABDEX_KEEP_SCANS_MIN` | `30` | The newest scans that are always kept |
| `LABDEX_RUNBOOK_MAX_AGE_DAYS` | `14` | When a runbook kept from an older scan is marked as outdated |
| `LABDEX_DEMO` | off | `1` shows the demo homelab instead of your sources |
| `LABDEX_AUTH` and related | `none` | Optional login, see [Login](#login) |
| `LABDEX_API_TOKEN` | none | A read-only API token for scripts, see [API tokens](#api-tokens) |
| `LABDEX_SCAN_HOOK_TOKEN` | none | Lets other tools start a scan, see [Start a scan from outside](#start-a-scan-from-outside) |
| `LABDEX_METRICS` | off | `1` turns on `/metrics` for Prometheus, see [Metrics](#metrics) |
| `LABDEX_MCP` | off | `1` lets AI assistants read Labdex at `/mcp`, see [AI assistants (MCP)](#ai-assistants-mcp) |
| `LABDEX_CONFIG_EDIT` | off | `true` allows editing `config.yaml` on the sources page without a login (with a login it is always on) |
| `LABDEX_ALLOWED_HOSTS` | any | Host names Labdex answers to, comma-separated (`labdex.home.lan,*.example.org`). Set it to stop web pages from reaching Labdex through DNS rebinding; `localhost` always works |

### Linux hosts (SSH)

For services that run directly on a host (systemd), Labdex logs in over SSH as a dedicated user **without sudo** (one optional rule, see below) and runs read-only commands: `systemctl list-units/show/cat`, `ss -tln`, `apt-mark showmanual`, `/etc/os-release`, `nproc`, `/proc/meminfo`.

1. Create a key in the data folder: `ssh-keygen -t ed25519 -N "" -f data/ssh/id_ed25519`
2. On each host:
   ```bash
   sudo useradd --system --create-home --shell /bin/bash labdex
   sudo install -d -m 700 -o labdex -g labdex ~labdex/.ssh
   echo "<content of data/ssh/id_ed25519.pub>" | sudo tee ~labdex/.ssh/authorized_keys
   sudo chown labdex:labdex ~labdex/.ssh/authorized_keys && sudo chmod 600 ~labdex/.ssh/authorized_keys
   ```
3. Add a `linux` source to `config.yaml` (see `config.example.yaml`).

What you get: every service you created yourself (units outside `/lib/systemd`), plus package services that listen on a port, with their unit file and drop-ins (secrets in `Environment=` masked), user, working directory and ports. The host page lists OS, kernel, CPU cores, memory, listening ports and manually installed packages. Host keys are trusted on first use and stored in `data/ssh/known_hosts`; a changed key is refused.

Without root, `ss` cannot see which process owns a port of another user, so services running as root show no ports. The host's port list is always complete. To link ports to every service, allow exactly one read-only command through sudo and set `sudo_ss: true` on the source:

```bash
echo 'labdex ALL=(root) NOPASSWD: /usr/bin/ss -tlnpH' | sudo tee /etc/sudoers.d/labdex
sudo chmod 440 /etc/sudoers.d/labdex
```

Labdex calls `sudo -n`, so it never waits for a password and falls back to the plain call if the rule is missing.

### Compose files

Docker only tells Labdex *where* a Compose file is, not what is in it. To show the files on Labdex's own host:

1. Mount the folder that holds your Compose projects read-only into Labdex (see the commented lines in `compose.example.yaml`).
2. Tell Labdex how host paths map to that mount, per Docker source in `config.yaml`:

```yaml
options:
  path_map:
    /srv: /hostfs/srv                    # Linux
    "C:\\Users\\you": /hostfs/home    # Windows (Docker Desktop)
```

Each Compose project then gets its own page with the file, every secret-looking value masked, and changes to it show up in the history. Files that are not valid YAML are not stored at all, because their secrets could not be masked. YAML comments are not kept.

For **other Docker hosts**, run the Labdex agent there, next to the socket proxy. It is the same image with another command:

```yaml
services:
  labdex-agent:
    image: ghcr.io/darknesshyper/labdex:latest
    command: uvicorn app.agent:serve --factory --host 0.0.0.0 --port 8000
    ports:
      - "8010:8000"
    environment:
      LABDEX_AGENT_TOKEN: "..."          # at least 32 characters: openssl rand -hex 32
    volumes:
      - /srv:/hostfs/srv:ro              # each folder under its own path below /hostfs
      - /home/you/docker:/hostfs/home/you/docker:ro
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    restart: unless-stopped
```

Then add the agent to the `docker` source of that host, instead of a `path_map`:

```yaml
options:
  url: tcp://10.0.10.21:2375
  agent_url: http://10.0.10.21:8010
  agent_token: "..."
```

- **What it sends:** one Compose file at a time, and only if Labdex asks for its path with the token. Secrets are masked before the file leaves the host. The agent lists no folders, refuses paths and links that lead out of the mounts, and does not send files that are not Compose files, such as `.env`.
- **Keep port 8010 on your LAN**, like port 2375. The token crosses the network unencrypted unless you put the agent behind HTTPS.
- **File permissions:** the agent runs as user id 1000. If only root may read your Compose files, add `user: "0:0"` to the service.
- **Other paths:** Docker Desktop on Windows reports paths like `C:\Users\you\app\compose.yaml`. Mount the folder and name it in the agent's `LABDEX_AGENT_PATH_MAP`: `'{"C:/Users/you": "/hostfs/home"}'`.
- If the agent does not answer, the scan reports the source as failed and keeps what it knew, so the files do not look removed.

### Image updates

Labdex can show which containers run an image that has a newer version: on the Updates page, on the container's page and as `GET /api/updates`. It only shows them and never pulls or updates anything.

This is off by default, because it is the one thing for which Labdex asks servers outside your homelab. Turn it on per Docker source with `check_updates: true` in `config.yaml`, or with "Look for newer images" on the Sources page.

- **What leaves your network:** requests for the tags and the digest of each image, sent to the registry it comes from (Docker Hub, GHCR, ...). The registry sees the image name, its tag and your public IP address. No login is sent. Labdex needs outgoing HTTPS for this.
- **How often:** after a scan, at most about once a day per image; after a temporary failure at the earliest an hour later. Docker Hub does not count these requests as pulls. If a registry reports too many requests, Labdex stops asking it and tries again after a later scan.
- **What is compared:** tags that look the same apart from their numbers, so `16.4-alpine` is compared with `16.6-alpine` and `17.2-alpine`, but not with `17.2`. A new major version is listed separately. Tags follow no standard, so treat the result as a hint and read the release notes.
- **Tags without a version**, such as `latest`: Labdex compares the digest and says when the tag has a different build now. This needs `IMAGES=1` in the socket proxy, as in `compose.example.yaml`.
- **Not compared:** private images, images built locally, and images pinned to a digest without a tag.

The answers are kept apart from the scans: a new release is no change in your homelab, so it appears neither under Changes nor in notifications or the export.

### Your own notes as container labels

Labels starting with `labdex.` end up in a "Documentation" block on the container page and in the Markdown export, so the description lives next to the service it describes:

```yaml
services:
  immich-server:
    labels:
      labdex.description: "Photo library for the family"
      labdex.url: "https://photos.example.lan"
      labdex.owner: "homelab admin"
      labdex.docs: "https://immich.app/docs"
      labdex.tags: "media, family"
```

Any key works (`labdex.backup`, `labdex.notes` …); values that look like links are clickable. Keys that look like secrets (`token`, `password` …) are masked. `labdex.ignore: "true"` hides a container from Labdex completely.

### Tags

Tags group entries, for example "production", "test", "media" or "family". There are two ways to set them:

- **In the UI:** on the page of any entry, under "Tags". They are stored in Labdex and survive every scan.
- **As a container label:** `labdex.tags` with commas between the tags, as in the example above. These follow the label with every scan.

The inventory, topology and network pages filter by tag, and several tags narrow the result down to entries that have all of them. In the topology you also see what the tagged entries run on. The search finds tags, and the Markdown export lists them on each page. Upper and lower case make no difference.

### Devices without an API

A router, a switch, a UPS or a smart plug often has nothing Labdex could read. Add it with **Add device** on the inventory page: name, type, IP addresses and links, for example to its web page. Notes work as on every other entry. A scan never changes or removes a device; only you do.

On the device's page, connect it to other entries:

- **Supplies / Connected to:** power and network. A UPS supplies `pve1`; `pve1` is connected to a switch, and the switch to the router.
- **Needed by / Needs:** any other dependency, such as a container that needs a NAS.
- **Runs / Runs on:** for a machine Labdex also reads another way. If you add a NAS by hand and Labdex reads its Docker, say that the NAS runs that Docker host; the two then count as one machine in the network overview.

The direction matters: "If this goes down" on the UPS lists `pve1` and everything on it. Runbooks list the devices a host needs, and the Markdown export has a page per device. If a connected entry disappears from the scans, the connection is hidden until it is back; you can remove it on the device's page. Devices are part of the [backup](#backup), but not of the change history.

The API is `POST /api/devices`, `PUT` and `DELETE /api/devices/{id}`, and `POST /api/devices/{id}/relations`; see `/api/docs`.

### Reverse proxies

Labdex reads which domain goes where and links each upstream to the container, systemd service or VM that answers it. Upstreams it cannot place are shown as "not found" on the domain page.

```yaml
- name: traefik
  type: traefik
  options:
    url: http://10.0.10.21:8080     # Traefik API (api.insecure, or basic auth below)
    # username: labdex
    # password: "..."
- name: npm
  type: nginx_proxy_manager
  options:
    url: http://10.0.10.21:81
    email: labdex@example.com       # view-only user, item visibility "All Items", no 2FA
    password: "..."
- name: caddy
  type: caddy
  options:
    url: http://10.0.10.21:2019     # admin API
```

- **Traefik:** needs the API enabled (`--api.insecure=true` on a port only your LAN reaches, or the `api@internal` router behind basic auth). Labdex reads `/api/http/routers` and `/api/http/services`.
- **Nginx Proxy Manager:** has no read-only API token. Create a separate user, set its item visibility to *All Items* (otherwise it only sees hosts it created itself, i.e. none), give it *View* on proxy hosts and certificates and nothing else, and do not enable 2FA for it. Certificate expiry dates are shown. Custom locations (e.g. `/api` to another backend) are listed as extra upstreams.
- **Caddy:** the admin API listens on `localhost:2019` by default and can also *change* the config. If you expose it to Labdex, keep it on a private network (e.g. a Docker network shared only with Labdex). Labdex only sends `GET /config/`.

**Credentials over plain HTTP:** with an `http://` URL, the Traefik basic-auth password and the NPM password (and its session token) cross the network unencrypted. That is fine on a trusted LAN segment or a Docker network shared only with Labdex; otherwise put the API behind HTTPS and use an `https://` URL (`verify_ssl: false` for self-signed certificates). Passwords in upstream URLs are masked before they are stored.

**Certificates:** for every active HTTPS domain Labdex starts a TLS connection to `<domain>:443` during a scan and reads issuer, names and expiry of the certificate that is really served. It requests nothing after the handshake. From 14 days before expiry the domain is listed under the security hints. Labdex must be able to resolve and reach the domain itself; if it cannot, the domain page says so. Wildcard hosts, switched-off hosts and other ports are not checked. If a service such as Cloudflare sits in front, you see its certificate, as your visitors do. Set `check_certificates: false` on a proxy source to skip this.

Matching works best when upstreams use container names or the Docker host's address with a published port; container bridge IPs work too as long as they are unique across your Docker hosts.

### Proxmox Backup Server

Shows for each VM and LXC when it was last backed up, whether that backup was verified, how long backups are kept and which one to restore.

```yaml
- name: pbs
  type: proxmox_backup
  options:
    host: 10.0.10.61                # port 8007 unless you add one
    user: labdex@pbs
    token_name: labdex
    token_value: "..."
    verify_ssl: false
```

On the backup server, create a user and a token. Both need the **DatastoreAudit** role: it lists backups but cannot read what is in them.

```bash
proxmox-backup-manager user create labdex@pbs --comment "Labdex, read-only"
proxmox-backup-manager acl update /datastore DatastoreAudit --auth-id labdex@pbs
proxmox-backup-manager user generate-token labdex@pbs labdex
proxmox-backup-manager acl update /datastore DatastoreAudit --auth-id 'labdex@pbs!labdex'
```

- **Datastores** are entries of their own, with usage, prune and verify jobs and every backup group in all namespaces. They are not drawn in the topology.
- **Runbooks** start with the `qmrestore` or `pct restore` command for the newest backup that did not fail verification, and remind you to keep the encryption key if the backup is encrypted.
- **Security hints** name guests without a backup, with a newest backup older than eight days, or whose newest backup failed verification. If part of the backups cannot be read, Labdex does not claim that one is missing.
- Backups are matched by VMID. If two Proxmox clusters in Labdex use the same VMID, the backup's comment has to be the guest name, which is what Proxmox writes there by default. If the server also holds backups of a cluster Labdex does not read, compare the comment before you restore.
- A new backup every night is not reported as a change.

### Uptime Kuma

Shows which services are monitored: the page of a domain, container, service or host names the monitors that watch it and their status, and the security hints list domains nobody monitors.

```yaml
- name: kuma
  type: uptime_kuma
  options:
    url: http://10.0.10.21:3001
    api_key: "..."                  # Settings > API Keys
```

The API key opens nothing but Uptime Kuma's metrics, and Labdex reads nothing else. Note that Uptime Kuma permanently stops accepting your user name and password for the metrics once the first API key exists. If you already read them with Prometheus that way, switch it to a key too.

- **Matching:** a URL is matched to the domain of that name. Any other address is matched like the target of a reverse proxy: container name, published port, service, then the machine. Local DNS names work if Labdex reads your DNS server. Monitors of something outside your homelab, and push, group or database monitors, have no address to match; groups are left out.
- **Hint "No monitor":** for active domains without a monitor of their own or of the container or service behind them. Paused monitors are not in the metrics, so they count as missing.
- **Status:** as of the last scan. A service that goes down is not reported as a change; that is what Uptime Kuma is for.
- Monitors are entries of their own but not drawn in the topology. Devices you added by hand are not matched.

### Cloudflare Tunnel

Shows what is reachable from the internet: the Security page lists every public hostname of your tunnels with the proxy, domain and service behind it, and the page of each of them says so too.

```yaml
- name: cloudflare
  type: cloudflare_tunnel
  options:
    account_id: "..."               # dash.cloudflare.com/<account ID>
    api_token: "..."                # permission: Account > Cloudflare Tunnel > Read
```

Create the token under *My Profile > API Tokens > Create Custom Token* with that single permission, limited to your account. It is not the token `cloudflared` runs with, which Labdex never needs. Labdex asks `api.cloudflare.com` for the tunnels and their rules. It stores hostnames, target addresses, paths and the status of the tunnel, but no token, account ID or public IP address.

- **Matching:** a target address is matched like the target of a reverse proxy: container name, published port, service, then the machine. Local DNS names work if Labdex reads your DNS server. If the tunnel leads to your reverse proxy, the proxy's domain of the same name and the service behind it count as public too; a wildcard covers every domain below it except names with a tunnel or a rule of their own (a rule for just one path does not count). If nothing in Labdex matches the target address, only the domain of exactly the same name counts. `localhost` is only matched if there is one tunnel and Labdex sees the one `cloudflared` that runs as a service or with the host network.
- **Rules in a file:** Cloudflare does not know the rules of a tunnel you configure with a `config.yml` on the host. Labdex lists such a tunnel without hostnames and says where to look.
- **Login required:** shown if the tunnel itself refuses requests without a login (*Protect with Access* in its settings). An Access application without that setting is not seen.
- **Not covered:** port forwards on your router, other tunnels and VPNs. A service that is not listed is not proven to be private.
- A tunnel that goes down is not reported as a change. Public addresses are entries of their own but not drawn in the topology.

### DNS and DHCP (AdGuard Home, Pi-hole)

Local DNS records and DHCP leases complete the picture of names and addresses. Each record and lease is linked to the VM, LXC, Linux host or Docker host with that IP (in that order); a CNAME is linked to the record of its target. Both show up in the inventory and on entity pages, not in the topology diagram, where they would crowd everything else.

```yaml
- name: adguard
  type: adguard_home
  options:
    url: http://10.0.10.2:3000      # web UI address
    username: labdex
    password: "..."
- name: pihole
  type: pihole
  options:
    url: http://10.0.10.3           # Pi-hole v6
    password: "..."                 # an app password (Settings > Web interface / API)
```

- **AdGuard Home:** reads DNS rewrites (`/control/rewrite/list`) and, if AdGuard is your DHCP server, dynamic and static leases (`/control/dhcp/status`). The API has no read-only role; Labdex only sends GET requests. It also reads block and allow lists with your own rules (`/control/filtering/status`), the DNS settings (`/control/dns_info`) and the clients you set up (`/control/clients`).
- **Pi-hole v6:** reads local DNS records (`dns.hosts`), CNAME records and DHCP leases. Labdex logs in with the password, reads, and logs out again, because Pi-hole allows only a few API sessions at once. Pi-hole v5 is not supported. It also reads lists, allowed and denied domains, groups and the DNS settings.

The server itself becomes a **DNS server** entry, linked to the machine it runs on (by the address in `url`). The runbook of that machine lists the lists, rules and settings to enter again. The change view reports added or removed lists and changed rules, but not that a list was updated or how many rules it has. Upstream addresses are kept as they are, including a profile id in a NextDNS or ControlD address; only credentials are masked. The address of a private list is kept too: Labdex masks `user:password@` and `token=…` in it, but cannot recognise a secret that is part of the path.

If two instances are kept in sync (for example with AdGuardHome-sync), one of them as a source is enough: the second would only repeat the same records and lists.

The same note on plain HTTP applies: the password crosses the network unencrypted with an `http://` URL.

Labdex has no login by default: run it on your LAN, behind your reverse proxy with authentication, or turn on the built-in login (see [Login](#login)).

### Sources page

Under **Sources** Labdex lists every source from `config.yaml` with the result of the last scan: OK, error, disabled or not scanned yet, when it was last read and how many items it delivered. **Test connection** runs one source right away without storing anything, and errors come with a hint (wrong token, refused connection, unknown host, changed SSH host key, …). Options from the config, such as tokens and passwords, are never shown.

With a login (or `LABDEX_CONFIG_EDIT=true`) the same page adds, edits and deletes sources and sets the Markdown export and the rack height, so you do not need to edit `config.yaml` by hand:

- Labdex writes every change back to `config.yaml`. Comments and order stay, the previous file is kept as `config.yaml.bak`, and a change is refused if the file was edited by hand since the page loaded it.
- Each source type has a form and a **How to set this up** box with the commands to run on the other side (Proxmox token, socket proxy, SSH user, sudoers rule). For Linux hosts Labdex can create its own SSH key and fills the public key into those commands.
- Passwords and tokens are write-only: the page only shows whether one is stored. To keep them out of the file, write `${LABDEX_SECRET_NAME}` as the value and set that variable in the container; Labdex reads it at scan time. This works for password and token options only. The page accepts only `LABDEX_SECRET_*` variables, so a page user cannot pick other variables of the container; in `config.yaml` any variable works except Labdex's own other `LABDEX_*` settings. When you change a source's host or URL, enter its password or token again; the stored one is not sent to a new address. From the UI, key files and the export folder must lie in the data directory, Compose folders must be mounted under `/hostfs`, and options the form does not show (such as `known_hosts_file`) can only be set in `config.yaml`.
- **Test connection** in the form tests the source as typed, before saving. For a Linux host it does not add the host key to `known_hosts`; the first scan does. No restart is needed: the next scan reads the new file.

### Scans and history

Labdex scans every 24 hours by default, counted from the last scan, also across restarts. Change the interval under **Changes** (0 turns scheduled scans off; the setting is kept in the database) or start Labdex with `LABDEX_SCAN_INTERVAL_HOURS`, which applies until the interval is changed in the UI. The same page shows the next run, lets you pick any earlier scan, compares any two kept scans (for example now and before an upgrade, also as `GET /api/changes?from=12&to=48`), and shows readable diffs: old → new values, added and removed list entries, and line diffs for Compose and unit files. Each item's page lists its own timeline of changes.

Scans older than 180 days are deleted after each scan, together with their snapshots and changes (`LABDEX_KEEP_SCANS_DAYS`, 0 keeps everything). The newest 30 scans (`LABDEX_KEEP_SCANS_MIN`) always stay, and so does the last scan in which each item was seen, so removed items keep their last state. Items, notes and runbook tasks are never deleted. The **Changes** page shows how many scans are kept and how big the database is.

Notes, runbook tasks and history belong to an item of one source. When you rename a source in `config.yaml`, the first scan that reads it under the new name recognises it by what it finds and keeps its items. If much changed at the same time, or two old names fit, the items are listed as new; the old ones are not deleted, and renaming the source back brings them up again.

### What depends on what

Every page that has dependents shows "If this goes down": everything that runs on the entity, needs it, routes or resolves to it, as a tree. A Proxmox node lists its VMs, their Docker hosts, the containers on them, and the domains and DNS records that point there. Runbooks list the same as "Down while rebuilding", and the Markdown export has it on the same pages.

### Network overview

The Network page lists every IP address Labdex knows, who uses it (VMs, LXCs, Docker and SSH hosts, devices added by hand) and which DNS records or DHCP leases name it, plus the ports in use on each machine. A Docker or SSH host inside a VM counts as that VM, so it is not reported twice. It flags two machines with the same IP and two services on the same port; listeners like `docker-proxy` that only forward for a container are not counted. The export has the same as `network.md`.

### Rebuild runbooks

"If this server dies tomorrow, here is how to rebuild it." Labdex writes a runbook for every VM and LXC container (and every Docker or Linux host that does not run on one), under **Runbooks** in the UI and as `runbook/<host>.md` in the Markdown export:

- Machine: node, cores, memory, IP addresses, OS, Docker version, packages installed by hand.
- Devices it depends on: the switch, UPS and other [devices added by hand](#devices-without-an-api) that the host needs.
- Restore data: bind mounts and named volumes that hold data (system paths like the Docker socket are left out).
- Services in start order: your own systemd units, then Compose projects ordered by their dependencies, each with its files and the command to start it.
- Reverse proxy routes that point to the host.
- Open tasks for what Labdex cannot know: secret values, files it could not read, programs outside packages, router and firewall settings. Tick them off and add your own; they survive every scan.

**Can I rebuild this?** The Runbooks page shows what is still missing for each host: Compose and unit files Labdex could not read, a VM or LXC without a known backup, secrets to store elsewhere and other open tasks. The hosts with the most gaps come first, and a host without open tasks is marked as complete, unless the last scan could not read every source.

**What first?** If more than one machine is gone, the rebuild order on the same page says where to start: Proxmox nodes, then DNS servers, then reverse proxies, then the rest. A host comes after what it depends on, also when you [entered that by hand](#devices-without-an-api); only if two hosts need each other, one of them has to go first. Labdex recognizes a DNS server by its source, and AdGuard Home, Pi-hole, Traefik, Caddy and Nginx Proxy Manager by their container image or systemd unit. If it knows which proxy serves your domains, other proxies do not count. The emergency handbook and the `README.md` of the export have the same order.

If a scan cannot read one of a host's sources, the export keeps that host's last complete runbook instead of overwriting it with a partial one, and notes which scan it comes from. Hosts whose sources were all read are refreshed as usual. A kept runbook is marked as outdated after 14 days (`LABDEX_RUNBOOK_MAX_AGE_DAYS`). The UI shows the latest scan, with a warning when it was incomplete; the kept runbook appears there while its host is missing because a source could not be read.

**Your notes.** A runbook shows the notes you wrote on the host and on everything that runs on it. On the Runbooks page you can also write one page of **emergency information**, such as where the password manager is or whom to call. It comes first in the emergency handbook and is exported as `emergency.md`. Do not write passwords there: the handbook and the export are plain files.

**Databases.** For PostgreSQL, MariaDB, MySQL and MongoDB containers the runbook has the command that dumps every database and the one that loads the dump again. The commands take passwords from the container's own environment. Labdex only shows them and never runs them. Bitnami images are not covered.

**Emergency handbook.** When the homelab is down, Labdex is down with it. The **Emergency handbook** button on the Runbooks page downloads every runbook as one self-contained HTML file (no scripts, no external requests). Keep a copy on your phone or in the cloud, or print it to PDF from the browser: each host starts on a new page. The Markdown export writes the same file as `handbook.html`, so your docs repo always has a current copy.

### Markdown export

Labdex can write its documentation as plain Markdown: an overview `README.md` with a Mermaid topology diagram, and one page per host, VM, container, Compose project, service and domain, linked to each other. Your notes are included; masked secrets stay masked. The files render on GitHub, GitLab and Gitea and open as a vault in Obsidian.

- **Download:** "Export" in the header, or `GET /api/export.zip`.
- **After every scan:** set `export.dir` in `config.yaml`. Use an empty folder (or a subfolder of your docs repository): Labdex only writes, replaces and removes files it wrote itself (listed in `.labdex-export`), and stops with an error if a file it would write already exists without being its own.
- **Git:** clone your docs repository first (e.g. `git clone git@github.com:you/homelab-docs.git /path/to/data/docs-repo`), point `export.dir` to a subfolder of it (`/data/docs-repo/homelab`), then set `export.git.commit` and `export.git.push`. Labdex runs `git add`, `git commit` and `git push` in it, committing only the files of the export (other changes in the repository stay out of the commit), and uses the working copy's own remote, identity and credentials; mount an SSH key and a `known_hosts` file for the `labdex` user, or use an HTTPS remote with a credential helper. Labdex never stores Git credentials. A failed push is logged and does not stop scanning.

### Topology as an image or draw.io file

**Download as** in the topology saves the whole diagram, with the boxes where you moved them:

- **SVG** for wikis and documents. It stays sharp at any size, so take it for a large homelab; browsers limit the size of a PNG.
- **PNG** for slides and chats.
- **draw.io** to edit it further in [draw.io](https://www.drawio.com/) (diagrams.net). The lines stay attached to the boxes.

SVG and PNG use the colors of the theme you see, light or dark; draw.io has a dark mode of its own. Your browser creates the files, nothing is sent anywhere.

### Notifications

After a scan that found changes or new security hints, Labdex can send a short message. Add the targets under `notify:` in `config.yaml`:

```yaml
notify:
  link: https://labdex.example.org   # address of Labdex, for links in the messages
  targets:
    - type: ntfy
      url: https://ntfy.example.org/labdex   # server and topic
      token: ${LABDEX_SECRET_NTFY}           # optional
    - type: discord
      url: ${LABDEX_SECRET_DISCORD_URL}
      events: [security]
      min_severity: medium
```

| `type` | `url` | `token` |
| --- | --- | --- |
| `ntfy` | Server and topic | Access token, if the topic needs one |
| `gotify` | Server, without `/message` | Token of a Gotify application (required) |
| `discord`, `slack` | The webhook address from the channel settings; also for services that accept the same format | – |
| `webhook` | Any address; gets a JSON `POST` with `title`, `text`, `scan_id`, `status`, `url`, `changes` and `findings` | Optional, sent as `Authorization: Bearer` |

- Filters per target: `events` (`changes`, `security`; default both), `kinds` (such as `vm`, `lxc`, `container`, `domain`; default all) and `min_severity` of security hints (`low`, `medium`, `high`). `name` is shown instead of the type, `verify_ssl: false` accepts a self-signed certificate.
- Messages name the entries and the fields that changed, never old or new values. For a list, such as mounts or upstreams, only the list is named. A security hint says what it is about, such as the open port or the image. The first scan sends nothing, since everything would be new.
- Keep addresses and tokens out of the file with `${VARIABLE}`, as in sources. They are never shown in the UI or the log.
- **Send test message** on the Sources page (or `POST /api/notifications/test`) checks every target. A target that does not answer is logged and does not stop the scan.

### Rack layout for Rackula

"Rack layout for Rackula" on the inventory page (or `GET /api/export/rackula.zip?height=42`) downloads `homelab.Rackula.zip`, which [Rackula](https://github.com/RackulaLives/Rackula) opens as a layout. It contains your physical machines: Proxmox nodes, and Linux or Docker hosts that do not run on a VM, an LXC or another known host (a host with the same name as a Proxmox node counts as that node). Labdex does not know where they sit or how tall they are, so each one is a 1U server stacked from the top of a 19" rack, with what Labdex knows about it in its notes (CPUs and RAM for Proxmox nodes and Linux hosts, plus OS, kernel and address for Linux hosts). Move and resize them in Rackula. Placement ids stay the same between exports. The rack is 42U unless you set your own height in `config.yaml` (`rack: {height: 12}`) or pass `?height=`.

### Ansible inventory

"Ansible inventory" on the inventory page (or `GET /api/export/ansible.yaml`) downloads your Proxmox nodes, VMs, LXCs and hosts as an inventory. A VM that Labdex also reads over SSH or as a Docker host is one host in it.

| Group | Hosts |
|---|---|
| `proxmox_nodes`, `vms`, `lxcs`, `docker_hosts`, `linux_hosts` | By kind; a VM with Docker is in `vms` and `docker_hosts` |
| `node_<name>` | The VMs and LXCs on a Proxmox node |
| `compose_<project>` | The machines a Compose project runs on |
| `not_running` | VMs, LXCs and nodes that were off during the last scan |

For example, update the packages of every running Debian or Ubuntu LXC. The [API token](#api-tokens) is only needed if Labdex has a login:

```bash
curl -fsS -H "Authorization: Bearer $TOKEN" -o labdex.yaml https://labdex.home.lan/api/export/ansible.yaml
ansible 'lxcs:!not_running' -i labdex.yaml -u root -m ansible.builtin.apt -a 'update_cache=true upgrade=dist'
```

- `ansible_host` is the address Labdex uses itself to reach the host, else its first IPv4 address. Labdex does not export users, keys or passwords; set them in `group_vars/` and `host_vars/` next to the file, which stay when you download it again.
- Machines with the same name get their VMID or kind added, and their source if that is not enough, such as `web-101` and `web-102`. In group names, everything but letters and digits becomes `_`: the project `my-photos` is `compose_my_photos`.

### NetBox import

"NetBox import" on the inventory page (or `GET /api/export/netbox.zip`) downloads a ZIP with CSV files for the import of [NetBox](https://github.com/netbox-community/netbox) and a `README.txt` that lists them in order. Labdex never connects to NetBox: you import the files yourself, one after the other.

| In Labdex | In NetBox |
|---|---|
| Proxmox nodes, other physical hosts, devices entered by hand | Devices with their role; nodes with their bridges, bonds and VLANs |
| VMs and LXCs | Virtual machines with CPUs, memory and disk, in one cluster per Proxmox source |
| IP addresses | IP addresses on an interface; the main one is the primary address |
| Published container ports and listening ports | Services; ports that only listen on the machine itself are left out |

For example, for the virtual machines: open **Virtualization > Virtual Machines**, choose **Import**, then **Upload File**, and pick `09-virtual-machines.csv`. A row looks like this:

```csv
name,status,cluster,device,role,vcpus,memory,disk,description
docker-01,active,proxmox,pve1,Virtual machine,4,8192,65536,"VMID 101, from Labdex"
```

- Tested with NetBox 4.7. Other versions can want other columns, above all for services.
- The import is meant for a first fill. NetBox refuses a file with an object that exists already, so remove those rows when you import again.
- No scan can tell the manufacturer, the model or the site: everything is `Generic` in the site `Homelab` until you change it in NetBox.
- A device entered by hand that [runs on](#devices-without-an-api) a VM, LXC or host is the same machine as that one, so it gets no row of its own.


## Login

Set `LABDEX_AUTH` to choose how Labdex is protected:

| `LABDEX_AUTH` | What happens |
| --- | --- |
| `none` (default) | No login. Only for a trusted network or behind a proxy that already asks for a login. |
| `password` | One user, one password. Labdex shows a sign-in page. |
| `proxy` | A reverse proxy with forward auth (Authelia, Authentik, oauth2-proxy, …) logs you in and passes the user name in a header. |

**Password:** create a hash and put it into `LABDEX_PASSWORD_HASH` (in Compose, write every `$` as `$$`):

```sh
docker run --rm -it ghcr.io/darknesshyper/labdex:latest python -m app.auth
```

`LABDEX_PASSWORD` (plain text) works too, but the hash keeps the password out of your Compose file. Labdex refuses to start in `password` mode without one of them. Sessions last 14 days in an HttpOnly, SameSite=Strict cookie signed with a key in the data folder (`session.key`); logging out ends that session, and a new password ends all of them. Write requests also need a header that only the Labdex UI sends. After five wrong passwords from one address, logins from it pause for a minute; behind a proxy listed in `LABDEX_AUTH_TRUSTED_PROXIES` the address comes from its `X-Forwarded-For`, so one person's typos do not lock out everyone. If TLS ends at your proxy, set `LABDEX_SECURE_COOKIES=true` so the cookie is only sent over HTTPS.

**Forward auth:** Labdex trusts the header named in `LABDEX_AUTH_PROXY_HEADER` (default `Remote-User`). Anyone who can reach Labdex directly could send that header too, so make Labdex reachable only through the proxy, or list the proxy's address in `LABDEX_AUTH_TRUSTED_PROXIES` (comma-separated IPs or CIDRs, e.g. `172.18.0.0/16`). Without that list Labdex logs a warning at startup.

### API tokens

With a login (`password` or `proxy`), scripts and tools such as Home Assistant read Labdex with a token instead of a session. Create and revoke tokens under **API tokens** on the Sources page, where you also see when each one was last used. Labdex shows a token once and stores only its hash.

```sh
curl -H "Authorization: Bearer $TOKEN" https://labdex.home.lan/api/entities
```

- In the API, a token only works for GET requests (`/mcp` takes POST, but only reads, too). It cannot start a scan, change anything, or read `config.yaml` settings and the token list. `/api/docs` lists all routes.
- It does read everything else in Labdex, such as the inventory, runbooks and exports, so treat it like a password.
- Tokens keep working after a password change. Revoke those you no longer trust.
- To set a token without the UI, use `LABDEX_API_TOKEN` with at least 32 characters, for example from `openssl rand -hex 32`.
- With forward auth, the proxy asks for its own login first, so let the script reach Labdex directly and set `LABDEX_AUTH_TRUSTED_PROXIES`, or anyone on that path can pretend to be logged in. If you exempt API requests from the login in the proxy instead, that route must remove the `Remote-User` header a client sends.

A sensor for Home Assistant with the number of security hints:

```yaml
rest:
  - resource: https://labdex.home.lan/api/security
    headers:
      Authorization: !secret labdex_token   # "Bearer labdex_..."
    scan_interval: 3600
    sensor:
      - name: Labdex security hints
        value_template: "{{ value_json | length }}"
```

## Start a scan from outside

A webhook starts a scan right after something changed, for example after a deployment. Set `LABDEX_SCAN_HOOK_TOKEN` to at least 32 characters (`openssl rand -hex 32`) and call:

```sh
curl -fsS -X POST -H "Authorization: Bearer $LABDEX_SCAN_HOOK_TOKEN" https://labdex.home.lan/api/hooks/scan
```

- The scan runs in the background: the answer `{"status":"started"}` comes right away, the result is on the changes page.
- If a scan is already running, the answer is `{"status":"already_running"}` and no second one starts. That scan may have read a source before your change.
- The hook starts at most one scan per minute; earlier calls get status 429 with `Retry-After`.
- The token can do nothing else, not even read the inventory. It is separate from the login and works without one too.
- With forward auth, let this path through your proxy without a login.

**GitHub Actions**, as the last step of a deployment. The runner must reach Labdex, so use a self-hosted runner or a VPN:

```yaml
- name: Update the Labdex documentation
  run: curl -fsS -X POST -H "Authorization: Bearer $TOKEN" https://labdex.home.lan/api/hooks/scan
  env:
    TOKEN: ${{ secrets.LABDEX_SCAN_HOOK_TOKEN }}
```

**Watchtower** calls the hook through its notifications (add `&disabletls=yes` if Labdex has no HTTPS). It also sends one when it starts:

```yaml
environment:
  WATCHTOWER_NOTIFICATIONS: shoutrrr
  WATCHTOWER_NOTIFICATION_URL: "generic://labdex.home.lan/api/hooks/scan?@authorization=Bearer%20YOUR_TOKEN"
```

## AI assistants (MCP)

With `LABDEX_MCP=1`, an AI assistant that speaks the [Model Context Protocol](https://modelcontextprotocol.io) can look things up in Labdex at `/mcp`, for example "Which VM runs Immich?" or "What stops working if docker-01 is down?". It needs an [API token](#api-tokens), also if Labdex has no login: set one with `LABDEX_API_TOKEN` then.

Claude Code:

```sh
claude mcp add --transport http labdex https://labdex.home.lan/mcp --header "Authorization: Bearer $TOKEN"
```

Most other clients take the address and the header in a JSON file:

```json
{
  "mcpServers": {
    "labdex": {
      "type": "http",
      "url": "https://labdex.home.lan/mcp",
      "headers": { "Authorization": "Bearer YOUR_TOKEN" }
    }
  }
}
```

| Tool | Answer |
| --- | --- |
| `search` | Entries by name, port, image, IP address, path and more, with their ids |
| `get_entry` | What the page of an entry shows, except what depends on it |
| `get_dependencies` | What an entry needs, and what stops working without it |
| `list_runbooks`, `get_runbook` | The hosts with what is missing to rebuild them, and the runbook of a host. For a container, that of the host it runs on |
| `list_changes` | What changed in the last days |

- **Read-only:** no tool starts a scan, changes anything or returns settings from `config.yaml`. The answers hold what the API returns to a token, with secrets masked.
- **Privacy:** the assistant sends what it reads to its model. With a hosted model, names, IP addresses, Compose files and your notes leave your network. Use a local model if they should not.
- The assistant has to reach Labdex itself. Clients that only accept a public address or an OAuth login, such as the connectors of web chats, do not work.
- With forward auth, let `/mcp` through your proxy without a login; the token protects it.

## Metrics

With `LABDEX_METRICS=1`, Prometheus can watch Labdex itself at `/metrics`. With a login, it needs an [API token](#api-tokens):

```yaml
scrape_configs:
  - job_name: labdex
    scheme: https
    authorization:
      credentials_file: /etc/prometheus/labdex_token   # leave out without a login
    static_configs:
      - targets: [labdex.home.lan]
```

| Metric | Meaning |
| --- | --- |
| `labdex_last_scan_timestamp_seconds`, `labdex_last_scan_duration_seconds` | When the last scan finished and how long it took |
| `labdex_last_scan_status{status}` | `1` for the result of the last scan: `ok`, `partial` or `failed` |
| `labdex_scan_running` | `1` while a scan runs |
| `labdex_source_up{source}` | `0` if the last scan could not read the source |
| `labdex_source_last_success_timestamp_seconds{source}`, `labdex_source_duration_seconds{source}` | When the source was last read, and how long the last scan took to read it |
| `labdex_entities{kind}` | Entries in the last scan |
| `labdex_scans_stored`, `labdex_database_size_bytes` | Size of the history |
| `labdex_build_info{version}` | The running version |

Two alerts that make sense: `labdex_source_up == 0`, and `time() - labdex_last_scan_timestamp_seconds > 2 * 86400` with the default interval of 24 hours.

## Backup

Your notes, runbook tasks and the scan history exist only in Labdex. There are two ways to back them up:

- **The data folder** (`./data`, mounted as `/data`) is the complete backup: database, `config.yaml` with its secrets, SSH keys and session key. Stop Labdex while you copy it, or a scan could change the database halfway through. Keep the copy as safe as the passwords in it.
- **Download backup** at the bottom of the Sources page gives you one ZIP file while Labdex keeps running. It holds the database (`labdex.db`) and, with a login or `LABDEX_CONFIG_EDIT=true`, a copy of `config.yaml` with passwords and tokens masked. API tokens, SSH keys and the session key are not in it.

With an [API token](#api-tokens), a script can fetch the ZIP file every night (without `config.yaml`):

```bash
curl -fsS -H "Authorization: Bearer $TOKEN" -o "labdex-$(date +%F).zip" https://labdex.home.lan/api/backup
```

**Restore** the ZIP file on the same page. This needs a login or `LABDEX_CONFIG_EDIT=true`. Labdex checks the file, brings a backup from an older version up to date and refuses one from a newer version. It then replaces the database, so everything added since the backup is gone; the previous database is kept as `labdex.db.before-restore` in the data folder. `config.yaml` and the API tokens stay as they are.

On a new server, put the `config.yaml` from the ZIP file into the new data folder, fill in the masked values and create new SSH keys, then start Labdex and restore the file. Without the UI, stop Labdex and copy `labdex.db` from the ZIP file into the data folder.

## Upgrading

1. [Back up](#backup) the data folder.
2. Pull the new image and restart, in the folder with your Compose file: `docker compose -f compose.example.yaml pull && docker compose -f compose.example.yaml up -d` (leave out `-f …` if you renamed it to `compose.yaml`).
3. The database is migrated automatically on start. Check `docker compose -f compose.example.yaml logs labdex` if the UI does not come up.

On Proxmox VE, run `pct exec <ID> -- labdex update` instead (see [Proxmox VE](#proxmox-ve)). On Unraid and TrueNAS, update the app there.

The example Compose file pins the minor version (`:0.3`): you get bug fixes, and decide yourself when to move to the next minor version. `:latest` always follows the newest release, `:main` the main branch. What changed is listed in the [changelog](CHANGELOG.md). Downgrading is not supported: restore the backup instead.

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).

- Read-only everywhere: PVEAuditor role, socket proxy without POST, view-only proxy accounts, only GET requests.
- Values of variables that look like secrets (`*PASSWORD*`, `*TOKEN*`, `*KEY*`, …) are masked before they are stored.
- No telemetry. Everything stays on your machine, except what you send out yourself with the Git export or notifications, and the image names sent to their registries if you turn on [image updates](#image-updates) (off by default).

### Security hints

The Security page (and a box on the page of each entry, `GET /api/security`) lists things from the latest scan that are worth a second look. Labdex is not a vulnerability scanner: it only uses what it already knows from the inside.

| Severity | Hint |
| --- | --- |
| High | Privileged container; Docker socket mounted read-write; host root folder (`/`) mounted read-write; certificate expired; newest backup failed verification |
| Medium | Host network; sensitive host folder (`/etc`, `/root`, `/boot`, `/var/lib/docker`) mounted read-write; port published on all interfaces without a reverse-proxy route; certificate expires within 14 days; guest without a backup, or its newest one is older than eight days |
| Low | Port published on all interfaces although a proxy route exists (bypass); image without version tag or digest (`latest`); image built more than a year before the scan; domain without a monitor in Uptime Kuma |

Ports 80 and 443 are not reported, since that is usually the proxy itself. Ports bound to a single address (e.g. `127.0.0.1`) are not reported either.

If something is on purpose, accept its hint, with a reason if you like. It moves to a closed list at the end, sends no notification and stays accepted after the next scans and when the container is created again. Undo it there at any time. An accepted hint covers only what it says: another port, another mounted folder or a new certificate that runs out is shown again.

## Roadmap

Next up: [more sources](https://github.com/darknesshyper/labdex/issues/61) (TrueNAS, Unraid, OPNsense, Portainer, k3s) and [more UI languages](https://github.com/darknesshyper/labdex/issues/65). See the [milestones](https://github.com/darknesshyper/labdex/milestones) for the full list, and the [changelog](CHANGELOG.md) for what is already in.

## Development

```bash
cd backend && uv sync && LABDEX_DEMO=1 uv run uvicorn app.main:app --reload
cd frontend && npm install && npm run dev   # proxies /api to :8000
```

Tests: `cd backend && uv run pytest`

Database changes go through Alembic migrations in `backend/migrations`. After changing a model, run `cd backend && LABDEX_DATA_DIR=/tmp/labdex-dev uv run alembic upgrade head && LABDEX_DATA_DIR=/tmp/labdex-dev uv run alembic revision --autogenerate -m "what changed"`, review the generated file, and commit it. Labdex applies pending migrations on startup; `tests/test_migrations.py` fails if the models and the migrations disagree.

Pull requests that touch the UI or backend get a comment with screenshots of the main pages (demo data, light and dark theme), updated on every push. The images live on the `pr-screenshots` branch. To take them locally: start Labdex with `LABDEX_DEMO=1`, then `cd frontend && npm install --no-save playwright && npx playwright install chromium && node scripts/screenshots.mjs http://127.0.0.1:8000 screenshots`.

Code, comments, commits, issues, pull requests and docs are in English. English is also the default UI language and the fallback for translations. The UI can be switched to other languages in the header; see [docs/TRANSLATING.md](docs/TRANSLATING.md) to add or improve one.

## License

[MIT](LICENSE)
