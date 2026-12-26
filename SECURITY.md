# Security policy

Labdex reads a lot about your homelab: API tokens for Proxmox and your reverse proxy, SSH
access to Linux hosts and the Docker socket (through a socket proxy). A weakness in Labdex
can expose all of that, so reports are very welcome.

## Reporting a vulnerability

Please **do not open a public issue**. Report it privately instead:

1. Go to the [Security tab](https://github.com/darknesshyper/labdex/security) of the
   repository and choose **Report a vulnerability**.
2. Describe what is affected, how to reproduce it and what an attacker could do.

You get an answer within a week. Once a fix is released, the advisory is published and you
are credited, unless you prefer not to be.

## Supported versions

Only the latest release gets security fixes. Labdex is young, so please upgrade rather than
waiting for backports.

## What Labdex stores and what it does not

- **Never stored:** credentials from your config (tokens, passwords, SSH keys). They are
  read from the config file or environment at runtime and only used to talk to the source.
- **Masked before storing:** values that look like secrets in container environment
  variables, Compose files, unit files and command lines (names containing `PASS`, `TOKEN`,
  `SECRET`, `KEY` and similar, passwords in URLs, and options such as `--password=`).
- **Stored in the database (`/data/labdex.db`):** the inventory itself: host names, IP
  addresses, ports, images, routes, file contents after masking, and your notes and runbook
  tasks. Treat the database and any export as internal documentation of your network.
- **Login:** with `LABDEX_AUTH=password`, set `LABDEX_PASSWORD_HASH` (create it with
  `python -m app.auth`) rather than a plain `LABDEX_PASSWORD`. Labdex keeps only a random
  session key on disk (`session.key`, mode 0600).
- **API tokens:** only a SHA-256 hash of each token, its name, and when it was created and last used.
- **Scan hook:** `LABDEX_SCAN_HOOK_TOKEN` is only read from the environment. It can start a scan,
  at most one per minute, and read nothing.
- **Agent** (`app.agent`, optional, on other Docker hosts): sends one masked Compose file per
  request to whoever holds `LABDEX_AGENT_TOKEN`, and stores nothing.
- **Backups** (`/api/backup`): the database without API tokens and, for people who may edit it,
  `config.yaml` with its secrets masked. A restore keeps the replaced database in the data folder.

## Hardening tips

- Run Labdex behind your reverse proxy and turn on its login (`LABDEX_AUTH`), or keep it
  on a network only you can reach.
- Give it read-only access everywhere: a Proxmox user with the `PVEAuditor` role, a
  Docker socket proxy with `POST=0`, an SSH user without sudo.
- If masking misses a secret, that is a security bug: please report it as above.
