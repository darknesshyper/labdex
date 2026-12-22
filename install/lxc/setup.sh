#!/usr/bin/env bash
# Installs Labdex in the Debian container that install/proxmox.sh creates. "labdex update"
# runs the setup.sh of the new version again: settings and data stay as they are.
# Run as root. The first run reads the password for the web UI from standard input.
set -euo pipefail
umask 022

app=/opt/labdex
settings=/etc/labdex.env
bundle=$(cd "$(dirname "$0")/../.." && pwd) # the unpacked labdex.tar.gz
version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$bundle/backend/pyproject.toml")
previous=$(readlink "$app/current" || true)

log=$(mktemp)
trap 'rm -f "$log"' EXIT
quiet() { # show the output of a command only if it fails
  "$@" >"$log" 2>&1 </dev/null || {
    cat "$log" >&2
    return 1
  }
}

start() { # folder of a version: switches to it and waits until Labdex answers
  ln -sfn "$1" "$app/current"
  systemctl enable -q "$app/current/install/lxc/labdex.service"
  systemctl restart labdex
  for _ in {1..60}; do
    if curl -fs -o /dev/null http://localhost:8000/api/health; then return; fi
    sleep 1
  done
  journalctl -u labdex -n 30 --no-pager >&2
  return 1
}

echo "Installing the Debian packages Labdex needs"
export DEBIAN_FRONTEND=noninteractive
quiet apt-get update
quiet apt-get install -y --no-install-recommends \
  python3-venv git openssh-client curl ca-certificates

echo "Installing Labdex $version"
# Next to the running version, which stays untouched if anything here fails.
mkdir -p "$app"
target=$(mktemp -d "$app/$version.XXXX")
cp -R "$bundle/." "$target"
chmod -R u=rwX,go=rX "$target"
quiet python3 -m venv "$target/.venv"
quiet "$target/.venv/bin/pip" install --no-cache-dir --require-hashes \
  -r "$target/backend/requirements.txt"

# Not /usr/local/bin: "pct exec" does not look there.
ln -sf "$app/current/install/lxc/labdex" /usr/bin/labdex
id labdex >/dev/null 2>&1 || useradd --system --create-home labdex
install -d -o labdex -g labdex -m 750 /data
if [[ ! -f $settings ]]; then
  IFS= read -r -p "Password for the web UI: " password
  hash=$(cd "$target/backend" && printf '%s' "$password" | ../.venv/bin/python -c \
    'import sys; from app.auth import hash_password; print(hash_password(sys.stdin.read()))')
  (
    umask 077
    cat >"$settings" <<END
# Settings of Labdex, see "Settings" in the README. After a change: systemctl restart labdex
LABDEX_AUTH=password
LABDEX_PASSWORD_HASH=$hash
END
  )
fi

echo "Starting Labdex"
[[ -f /data/labdex.db ]] || previous= # it never started, so there is no way back to it
if [[ -n $previous ]]; then
  systemctl stop labdex
  # A new version changes the database when it starts, and the one before cannot read that.
  cp -p /data/labdex.db /data/labdex.db.before-update
fi
if start "$target"; then
  find "$app" -mindepth 1 -maxdepth 1 -type d ! -path "$target" -exec rm -rf {} +
  exit
fi

echo "Labdex $version does not start. The log above says why." >&2
if [[ -n $previous ]]; then
  systemctl stop labdex
  rm -f /data/labdex.db-journal # belongs to the changed database
  mv /data/labdex.db.before-update /data/labdex.db
  start "$previous"
  rm -rf "$target"
  echo "The version before runs again, with the data from before the update." >&2
fi
exit 1
