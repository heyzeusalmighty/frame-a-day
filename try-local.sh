#!/usr/bin/env bash
# Run deploy/install.sh in a local Debian container, as a rehearsal for Proxmox.
#
#   ./try-local.sh /path/to/movie/folder
#
# HTTP_PORT and HTTPS_PORT change the published ports (8080 and 8443).
# Remove the container with: docker rm -f frame-a-day-local
set -euo pipefail

die() { echo "error: $*" >&2; exit 1; }

src=$(cd "$(dirname "$0")" && pwd)
name=frame-a-day-local
http=${HTTP_PORT:-8080}
https=${HTTPS_PORT:-8443}

movies=${1:-}
[[ -n $movies ]] || die "usage: $0 /path/to/movie/folder"
[[ -d $movies ]] || die "$movies is not a folder"
movies=$(cd "$movies" && pwd)

docker rm -f "$name" >/dev/null 2>&1 || true
docker run -d --name "$name" --hostname frame-a-day \
    -v "$src:/src:ro" -v "$movies:/movies:ro" \
    -p "$http:80" -p "$https:443" \
    debian:13 sleep infinity >/dev/null

# Docker has no systemd: stand in for systemctl, then start the services by hand.
docker exec "$name" bash -c \
    'printf "#!/bin/sh\nexit 0\n" >/usr/local/bin/systemctl && chmod +x /usr/local/bin/systemctl'
docker exec "$name" bash /src/deploy/install.sh
# Use this machine's time zone, so the active hours mean what you expect.
docker cp -L /etc/localtime "$name:/etc/localtime"
docker exec "$name" nginx
docker exec "$name" cron

cat <<EOF

Running: http://localhost:$http/ and https://localhost:$https/

Choose a movie (your folder is /movies inside the container):
  docker exec $name ls /movies
  docker exec $name sed -i 's|^movie =.*|movie = /movies/YOUR_FILE|' /etc/frame-a-day/config.ini
The first frame appears within a minute.

Logs:    docker exec $name cat /var/log/frame-a-day.log
Remove:  docker rm -f $name
EOF
