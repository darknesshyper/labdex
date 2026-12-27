# Testing Labdex against a real homelab

A ready-made setup for issue #56: run the newest image from `main` against every source
in your homelab, check what it finds, and report what is wrong. Labdex only reads; none of
the steps below give it write access anywhere.

## 1. Start Labdex

On a Docker host in your homelab (for example a Debian VM):

```sh
mkdir -p ~/labdex-test/data/ssh && cd ~/labdex-test
# copy compose.yaml here and config.yaml to data/config.yaml
sudo chown -R 1000:1000 data   # Labdex runs as user id 1000 in the image
docker compose pull && docker compose up -d
```

Open `http://<host>:8000`. With an empty or missing `config.yaml` the inventory page tells
you what is missing. Scheduled scans are off (`LABDEX_SCAN_INTERVAL_HOURS: "0"`), so you
start each scan yourself under **Changes**.

`compose.yaml` mounts `/srv` read-only so Labdex can show your Compose files. If your
projects live elsewhere, change the mount and the matching `path_map` in `config.yaml`.

## 2. Set up the sources

Fill in `data/config.yaml` one source at a time. After each one, open **Sources** and press
**Test connection**: it runs that source once without saving anything and shows a hint if
it fails.

### Proxmox VE

On a Proxmox node:

```sh
pveum user add labdex@pve --comment "Labdex, read-only"
pveum aclmod / -user labdex@pve -role PVEAuditor
pveum user token add labdex@pve labdex --privsep 0
```

Copy the token secret from the output into `token_value`. For VM IP addresses, the VM
needs the QEMU guest agent (enabled in the VM options and `qemu-guest-agent` installed).
On Proxmox VE 8 the agent call also needs `VM.Monitor`; without it Labdex uses the static
addresses from the guest config.

### Docker

- The host running Labdex: nothing to do, `compose.yaml` already starts a socket proxy.
- Every other Docker host: copy `socket-proxy.compose.yaml` there and run
  `docker compose -f socket-proxy.compose.yaml up -d`, then add a `docker` source with
  `url: tcp://<ip>:2375`. Port 2375 must stay inside your LAN. To see the Compose files of
  that host too, turn on the commented `labdex-agent` in the same file.
- `address` is the host's IP; it links the Docker host to its Proxmox VM.

### Linux hosts (SSH)

Once, in `~/labdex-test`:

```sh
ssh-keygen -t ed25519 -N "" -f data/ssh/id_ed25519
```

On each host (as root or with sudo):

```sh
useradd --system --create-home --shell /bin/bash labdex
install -d -m 700 -o labdex -g labdex ~labdex/.ssh
echo "<content of data/ssh/id_ed25519.pub>" > ~labdex/.ssh/authorized_keys
chown labdex:labdex ~labdex/.ssh/authorized_keys && chmod 600 ~labdex/.ssh/authorized_keys
```

The user has no sudo. Host keys are trusted on first use and kept in `data/ssh/known_hosts`.

### Reverse proxy

- **Traefik:** enable the API (`--api.insecure=true` on a port only your LAN reaches, or the
  `api@internal` router behind basic auth, then add `username`/`password`).
- **Nginx Proxy Manager:** create a separate user, item visibility *All Items*, *View* on
  proxy hosts and certificates, no 2FA.
- **Caddy:** the admin API (`:2019`) must be reachable from Labdex, ideally only on a Docker
  network shared with it.

### DNS and DHCP

- **AdGuard Home:** use your admin login or a separate user.
- **Pi-hole v6:** create an app password under Settings > Web interface / API.

## 3. What to check

After a scan, go through these pages and note anything missing or wrong:

- [ ] **Sources:** every source is *OK*. For errors, note the message and hint.
- [ ] **Inventory:** all nodes, VMs, LXCs, Docker hosts, containers and Linux hosts are there,
      none twice.
- [ ] **A VM page:** correct IP, the Docker host / Linux host inside it is linked, "If this
      goes down" lists what really runs there.
- [ ] **A container page:** ports, volumes, networks, Compose file, secrets masked.
- [ ] **Topology:** domains point to the right containers or services.
- [ ] **Network:** IPs and ports look right; conflicts are real.
- [ ] **Runbooks:** for one host, would the runbook be enough to rebuild it?
- [ ] **Security:** hints make sense, no false alarms you would not expect.
- [ ] **Export:** the ZIP and the emergency handbook open and are readable.
- [ ] **Changes:** after a second scan with one small change (stop a container), the change
      shows up and nothing else.

## 4. Report

For each problem: a screenshot, the page address, the message from the Sources page if
there is one, and what you expected instead. Remove IPs or names you do not want to share.
Logs: `docker compose logs labdex`.

## Clean up

`docker compose down` stops it. `data/` holds the database, SSH key and config; delete it
when you are done, and remove the `labdex` users and token if you no longer need them
(`pveum user delete labdex@pve`, `userdel -r labdex`).
