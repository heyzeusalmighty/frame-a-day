#!/usr/bin/env bash
# Runs inside the Debian container. Safe to run again after an update.
set -euo pipefail

src=$(cd "$(dirname "$0")/.." && pwd)
app=/opt/frame-a-day
etc=/etc/frame-a-day
data=/var/lib/frame-a-day
log=/var/log/frame-a-day.log

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends ffmpeg nginx openssl python3 cron logrotate >/dev/null

id frameaday >/dev/null 2>&1 || useradd --system --home-dir "$data" --shell /usr/sbin/nologin frameaday

install -d "$app" "$app/web" "$etc" "$etc/tls"
[[ $src == "$app" ]] || {
    install -m 755 "$src/frame_a_day.py" "$app/"
    install -m 644 "$src"/web/*.html "$app/web/"
}
install -d -o frameaday -g frameaday -m 755 "$data" "$data/www"
[[ -f $etc/config.ini ]] || install -m 644 "$src/config.example.ini" "$etc/config.ini"
touch "$log"
chown frameaday:frameaday "$log"

if [[ ! -f $etc/tls/cert.pem ]]; then
    names="DNS:$(hostname),DNS:$(hostname).local"
    for ip in $(hostname -I); do
        names+=",IP:$ip"
    done
    openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
        -subj "/CN=$(hostname)" -addext "subjectAltName=$names" \
        -keyout "$etc/tls/key.pem" -out "$etc/tls/cert.pem" 2>/dev/null
    chmod 600 "$etc/tls/key.pem"
fi

cat >/etc/cron.d/frame-a-day <<EOF
# Publish the next frame when one is due (the interval is in $etc/config.ini).
* * * * * frameaday /usr/bin/python3 $app/frame_a_day.py advance >>$log 2>&1
# Extract the day's frames. Keep this earlier than active_start.
0 5 * * * frameaday /usr/bin/python3 $app/frame_a_day.py generate >>$log 2>&1
EOF
chmod 644 /etc/cron.d/frame-a-day

cat >/etc/logrotate.d/frame-a-day <<EOF
$log {
    weekly
    rotate 4
    missingok
    notifempty
    compress
    su root root
    create 0644 frameaday frameaday
}
EOF

install -m 644 "$src/deploy/nginx.conf" /etc/nginx/sites-available/frame-a-day
ln -sf ../sites-available/frame-a-day /etc/nginx/sites-enabled/frame-a-day
rm -f /etc/nginx/sites-enabled/default
nginx -t -q
systemctl enable -q --now nginx cron
systemctl reload nginx

# Publish the page straight away rather than waiting for cron.
runuser -u frameaday -- /usr/bin/python3 "$app/frame_a_day.py" advance ||
    echo "warning: could not publish a frame yet; see the message above" >&2
