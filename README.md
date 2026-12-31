# Frame a Day

A web page on your network that shows a movie one frame at a time. A new frame
appears every 5 minutes between 6AM and 10PM; the screen is black overnight.

## 1. Test the tablet first

On any computer on your network:

```bash
python3 wakelock_test.py
```

Open the printed address in Silk, accept the certificate warning, and check that
the page says **HELD** and the screen stays on. If it cannot connect, check that
the computer's firewall allows port 8443.

If Silk cannot hold a wake lock, a kiosk browser such as Fully Kiosk can keep
the screen on instead. The page is served over plain HTTP too.

## Rehearse the install locally (optional)

With Docker, this runs the same install script in a Debian container:

```bash
./try-local.sh /path/to/movie/folder
```

It does not exercise `setup.sh`, which needs Proxmox.

## 2. Install on Proxmox

1. Mount the share that holds your movies on the Proxmox host.
2. Copy this project to the host.
3. As root, run:

```bash
./setup.sh /mnt/pve/your-share/movies
```

This creates an unprivileged Debian container with the folder mounted read-only
at `/movies`. See the top of `setup.sh` for storage, network and size settings.

Give the container a fixed address (a DHCP reservation, or `IP=` and
`GATEWAY=`). The certificate names the address it had when it was installed; to
make a new one, delete `/etc/frame-a-day/tls` in the container and run
`./setup.sh --update CTID`.

If the movie cannot be opened, check that its files are readable by everyone on
the host: the container's users are not the host's users.

## 3. Choose a movie

Edit `/etc/frame-a-day/config.ini` in the container. Changes apply within a
minute when you change the movie, and at the next frame otherwise. See
[config.example.ini](config.example.ini) for the settings.

Logs are in `/var/log/frame-a-day.log`.

## How it works

Cron runs `frame_a_day.py advance` every minute, which publishes the next frame
when one is due, and `frame_a_day.py generate` at 05:00, which extracts the
day's frames with `ffmpeg`. nginx serves the result. The current position is kept
in `/var/lib/frame-a-day/state.json`; delete it to start the movie again.

The movie is assumed to be SDR with a constant frame rate.

## Development

Needs Python 3 and `ffmpeg`.

```bash
python3 -m unittest discover -s tests
```
