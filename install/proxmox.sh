#!/usr/bin/env bash
# Installs Labdex on a Proxmox VE node, in a new Debian container. Run as root on the node:
#
#   bash -c "$(curl -fsSL https://github.com/darknesshyper/labdex/releases/latest/download/proxmox.sh)"
#
# It shows the settings and asks before it changes anything. The settings can also be given
# as variables, see "Proxmox VE" in the README. Their names are those of the community
# scripts for Proxmox VE where both have the same setting.
set -euo pipefail
umask 022             # pct create unpacks the template with it
export LC_ALL=C.UTF-8 # goes along into the container, which has no other locale yet

download=https://github.com/darknesshyper/labdex/releases/latest/download

die() {
  echo "$*" >&2
  exit 1
}

quiet() { # show the output of a command only if it fails
  "$@" >"$tmp/log" 2>&1 || {
    cat "$tmp/log" >&2
    return 1
  }
}

in_ct() { # through a pipe, because lxc-attach takes over a terminal it can see
  pct exec "$var_ctid" -- "$@" 2>&1 | cat
}

storages() { # the active storages for a kind of content
  pvesm status --content "$1" | awk '$3 == "active" { print $1 }'
}

default_storage() { # the usual one for a kind of content, or else the first
  local active name
  active=$(storages "$1")
  for name in local-lvm local-zfs local $active; do
    if grep -qxF "$name" <<<"$active"; then
      echo "$name"
      return
    fi
  done
}

show_settings() {
  local password="a new one, shown at the end" proxmox="not read by Labdex"
  [[ -z $var_password ]] || password="the one you entered"
  [[ $var_proxmox != yes ]] || proxmox="read by Labdex, as a new read-only user labdex@pve"
  cat <<END

  This installs Labdex in a new container on this node:

    Container    $var_ctid ($var_hostname), Debian 13, unprivileged
    Size         $var_cpu CPU cores, $var_ram MB memory, $var_disk GB on $var_container_storage
    Network      $var_brg${var_vlan:+, VLAN $var_vlan}, $var_net${var_gateway:+, gateway $var_gateway}
    Password     $password
    Proxmox VE   $proxmox

END
}

ask() { # variable, question; Enter keeps the value
  local answer
  read -r -u 3 -p "  $2 [${!1}]: " answer
  printf -v "$1" '%s' "${answer:-${!1}}"
}

change_settings() {
  echo
  ask var_ctid "Container ID"
  ask var_hostname "Host name"
  ask var_cpu "CPU cores"
  ask var_ram "Memory in MB"
  ask var_disk "Disk in GB"
  ask var_container_storage "Storage ($(storages rootdir | paste -sd ' '))"
  ask var_brg "Bridge"
  ask var_vlan "VLAN tag, empty for none"
  ask var_net "IPv4 address like 10.0.10.50/24, or dhcp"
  if [[ $var_net == dhcp ]]; then var_gateway=; else ask var_gateway "Gateway"; fi
  ask var_proxmox "Let Labdex read this Proxmox VE, yes or no"
  IFS= read -r -s -u 3 -p "  Password for the web UI, empty for a new one: " var_password
  echo
}

confirm_settings() {
  local answer
  while true; do
    show_settings
    read -r -u 3 -p "  Enter to install, c to change something, q to quit: " answer
    case $answer in
      "") break ;;
      c) change_settings ;;
      q) exit ;;
    esac
  done
  echo
}

create_container() {
  local storage template
  storage=$(default_storage vztmpl)
  [[ -n $storage ]] || die "No storage takes container templates (Datacenter > Storage > Content)."
  quiet pveam update
  template=$(pveam available --section system | awk '{ print $2 }' |
    grep "^debian-13-standard_.*_$(dpkg --print-architecture)\." | sort -V | tail -n 1) ||
    die "Proxmox VE offers no Debian 13 template, see: pveam available"
  if [[ $(pveam list "$storage") != *"$template"* ]]; then
    echo "Downloading $template"
    quiet pveam download "$storage" "$template"
  fi

  echo "Creating container $var_ctid"
  quiet pct create "$var_ctid" "$storage:vztmpl/$template" \
    --hostname "$var_hostname" --unprivileged 1 --features nesting=1 \
    --cores "$var_cpu" --memory "$var_ram" --rootfs "$var_container_storage:$var_disk" \
    --net0 "name=eth0,bridge=$var_brg,ip=$var_net${var_gateway:+,gw=$var_gateway}${var_vlan:+,tag=$var_vlan}" \
    --onboot 1 --timezone host --tags labdex \
    --description "Labdex, homelab documentation: https://github.com/darknesshyper/labdex"
  created=yes
  quiet pct start "$var_ctid"
  for _ in {1..30}; do
    if in_ct timeout 2 getent hosts pypi.org >/dev/null; then
      address=$(in_ct ip -4 -o address show dev eth0 scope global |
        awk '{ sub("/.*", "", $4); print $4; exit }')
      return
    fi
    sleep 1
  done
  die "The container has no internet access. Check bridge, VLAN, address and gateway."
}

install_labdex() {
  echo "Updating Debian in the container"
  quiet in_ct apt-get update
  quiet in_ct env DEBIAN_FRONTEND=noninteractive apt-get -y dist-upgrade
  quiet pct push "$var_ctid" "$tmp/labdex.tar.gz" /root/labdex.tar.gz
  quiet in_ct tar -xzf /root/labdex.tar.gz -C /root
  in_ct /root/labdex/install/lxc/setup.sh <<<"$var_password"
  quiet in_ct rm -r /root/labdex /root/labdex.tar.gz
  quiet in_ct apt-get clean
}

connect_proxmox() {
  local node token json
  echo "Reading this Proxmox VE for the first time"
  node=$(ip -4 route get "$address" | sed -n 's/.* src \([0-9.]*\).*/\1/p')
  pveum user add labdex@pve --comment "Labdex, read-only" >/dev/null 2>&1 || true # may exist
  quiet pveum acl modify / --users labdex@pve --roles PVEAuditor
  # A token of this name can only be left from an earlier container with the same ID.
  pveum user token remove labdex@pve "labdex-$var_ctid" >/dev/null 2>&1 || true
  token=$(pveum user token add labdex@pve "labdex-$var_ctid" --privsep 0 --output-format json |
    sed -n 's/.*"value":"\([^"]*\)".*/\1/p')
  in_ct sh -c 'umask 077 && cat >/data/config.yaml && chown labdex: /data/config.yaml' <<END
# What Labdex reads. Change it on the Sources page or here; every option is explained in
# https://github.com/darknesshyper/labdex/blob/main/config.example.yaml
sources:
  - name: proxmox
    type: proxmox
    options:
      host: $node
      user: labdex@pve
      token_name: labdex-$var_ctid
      token_value: $token
      verify_ssl: false
END
  json=${var_password//\\/\\\\}
  json="{\"password\": \"${json//\"/\\\"}\"}"
  if ! { api auth/login -H "Content-Type: application/json" -d @- <<<"$json" &&
    api scans -X POST; } | grep '"status":"ok"' >/dev/null; then
    echo "That did not work yet. The Sources page says why."
  fi
  quiet in_ct rm -f /root/cookies
}

api() { # path, curl options: the API of the new Labdex, as the UI uses it
  in_ct curl -fsS -b /root/cookies -c /root/cookies -H "X-Labdex-CSRF: 1" \
    "http://localhost:8000/api/$1" "${@:2}"
}

finish() {
  local status=$?
  rm -rf "$tmp"
  if [[ $status -ne 0 && -n ${created:-} ]]; then
    echo "Container $var_ctid is unfinished. To remove it: pct stop $var_ctid; pct destroy $var_ctid" >&2
  fi
}

main() {
  if [[ $EUID -ne 0 ]] || ! command -v pct >/dev/null; then
    die "Run this as root on a Proxmox VE node."
  fi

  var_ctid=${var_ctid:-$(pvesh get /cluster/nextid)}
  var_hostname=${var_hostname:-labdex}
  var_cpu=${var_cpu:-2}
  var_ram=${var_ram:-1024}
  var_disk=${var_disk:-4}
  var_container_storage=${var_container_storage:-$(default_storage rootdir)}
  var_brg=${var_brg:-vmbr0}
  var_vlan=${var_vlan:-}
  var_net=${var_net:-dhcp}
  var_gateway=${var_gateway:-}
  var_password=${var_password:-}
  var_proxmox=${var_proxmox:-yes}

  # Ask on the terminal, also when the script itself comes through a pipe. Without one, or
  # with var_unattended=yes, the settings are taken as they are.
  if [[ ${var_unattended:-no} != yes ]] && { exec 3</dev/tty; } 2>/dev/null; then
    confirm_settings
    exec 3<&-
  fi
  exec </dev/null

  # What pct create does not check: these only fail once the container exists.
  [[ -d /sys/class/net/$var_brg ]] || die "There is no bridge $var_brg on this node."
  [[ $var_net == dhcp || -n $var_gateway ]] || die "The address $var_net needs a gateway (var_gateway)."

  tmp=$(mktemp -d)
  trap finish EXIT
  if [[ -n ${LABDEX_BUNDLE:-} ]]; then
    cp "$LABDEX_BUNDLE" "$tmp/labdex.tar.gz" # to try a build of install/bundle.sh
  else
    curl -fsSL -o "$tmp/labdex.tar.gz" "$download/labdex.tar.gz"
  fi

  local login="the one you entered"
  if [[ -z $var_password ]]; then
    var_password=$(openssl rand -hex 8)
    login=$var_password
  fi
  create_container
  install_labdex
  if [[ $var_proxmox == yes ]]; then connect_proxmox; fi

  cat <<END

  Labdex runs at http://$address:8000

    Password        $login
    New password    pct exec $var_ctid -- labdex password
    Update          pct exec $var_ctid -- labdex update

  Add Docker hosts, Linux hosts, reverse proxies and DNS servers on the Sources page.

END
}

main # at the end, so a download that breaks off runs nothing
