#!/usr/bin/env bash
# Run on the Proxmox host, as root.
#
#   ./setup.sh /mnt/pve/media/movies   create the container
#   ./setup.sh --update 105            copy this version into container 105
#
# Optional settings, as environment variables:
#   CTID, CT_HOSTNAME, ROOTFS_STORAGE, TEMPLATE_STORAGE, BRIDGE, DISK_GB,
#   MEMORY_MB, CORES, IP (e.g. 192.168.1.50/24, with GATEWAY)
set -euo pipefail

die() { echo "error: $*" >&2; exit 1; }

src=$(cd "$(dirname "$0")" && pwd)

push_and_install() {
    local ctid=$1
    pct exec "$ctid" -- mkdir -p /tmp/frame-a-day
    tar -C "$src" -cf - frame_a_day.py config.example.ini web deploy |
        pct exec "$ctid" -- tar -C /tmp/frame-a-day --no-same-owner -xf -
    pct exec "$ctid" -- bash /tmp/frame-a-day/deploy/install.sh
    pct exec "$ctid" -- rm -rf /tmp/frame-a-day
}

[[ $EUID -eq 0 ]] || die "run this as root on the Proxmox host"
command -v pct >/dev/null || die "pct not found: this must run on the Proxmox host"

if [[ ${1:-} == --update ]]; then
    [[ -n ${2:-} ]] || die "usage: $0 --update CTID"
    push_and_install "$2"
    echo "Updated container $2."
    exit 0
fi

movies=${1:-}
[[ -n $movies ]] || die "usage: $0 /path/to/movie/folder"
[[ -d $movies ]] || die "$movies is not a folder on this host; mount the share first"
movies=$(cd "$movies" && pwd)

ctid=${CTID:-$(pvesh get /cluster/nextid)}
hostname=${CT_HOSTNAME:-frame-a-day}
template_storage=${TEMPLATE_STORAGE:-local}
net="name=eth0,bridge=${BRIDGE:-vmbr0}"
if [[ -n ${IP:-} ]]; then
    net+=",ip=$IP,gw=${GATEWAY:?set GATEWAY when you set IP}"
else
    net+=",ip=dhcp"
fi

pveam update >/dev/null
# The list can hold several architectures; only the host's own will start.
arch=$(dpkg --print-architecture)
template=$(pveam available --section system | awk '{print $2}' |
    grep -E "^debian-[0-9]+-standard_.*_${arch}\." | sort -V | tail -n 1)
[[ -n $template ]] || die "no Debian template available for $arch"
pveam list "$template_storage" | grep -q "$template" ||
    pveam download "$template_storage" "$template"

pct create "$ctid" "$template_storage:vztmpl/$template" \
    --hostname "$hostname" \
    --unprivileged 1 \
    --features nesting=1 \
    --cores "${CORES:-2}" \
    --memory "${MEMORY_MB:-1024}" \
    --rootfs "${ROOTFS_STORAGE:-local-lvm}:${DISK_GB:-8}" \
    --net0 "$net" \
    --mp0 "$movies,mp=/movies,ro=1" \
    --timezone host \
    --onboot 1
pct start "$ctid"

echo "Waiting for the network..."
for _ in $(seq 60); do
    pct exec "$ctid" -- getent hosts deb.debian.org >/dev/null 2>&1 && break
    sleep 2
done

push_and_install "$ctid"

address=$(pct exec "$ctid" -- hostname -I | awk '{print $1}')
cat <<EOF

Done. Container $ctid is serving https://$address/

Choose a movie (it is under /movies inside the container):
  pct exec $ctid -- ls /movies
  pct exec $ctid -- nano /etc/frame-a-day/config.ini
EOF
