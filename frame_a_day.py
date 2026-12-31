#!/usr/bin/env python3
"""Frame a Day: show a movie one frame at a time.

    frame_a_day.py advance    run every minute; publishes the next frame when due
    frame_a_day.py generate   run daily; extracts the coming day's frames
"""
import argparse
import configparser
import contextlib
import fcntl
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

DEFAULT_CONFIG = "/etc/frame-a-day/config.ini"
DEFAULT_DATA = "/var/lib/frame-a-day"
WEB_DIR = Path(__file__).resolve().parent / "web"


class Error(Exception):
    pass


@dataclass
class Config:
    movie: str
    interval: int  # minutes
    step: int  # film frames per advance
    active_start: int  # minutes after midnight
    active_end: int
    start_at: float  # seconds into the movie
    width: int
    height: int

    def frames_per_day(self):
        return math.ceil((self.active_end - self.active_start) / self.interval)


def parse_clock(text):
    hours, minutes = (int(part) for part in text.split(":"))
    if not (0 <= minutes < 60 and 0 <= hours * 60 + minutes <= 24 * 60):
        raise ValueError(f"not a time of day: {text}")
    return hours * 60 + minutes


def parse_timestamp(text):
    seconds = 0.0
    for part in text.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def load_config(path):
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with open(path, encoding="utf-8") as handle:
            parser.read_file(handle)
        section = parser["frame-a-day"]
        config = Config(
            movie=section.get("movie", "").strip(),
            interval=section.getint("interval_minutes", 5),
            step=section.getint("step", 1),
            active_start=parse_clock(section.get("active_start", "06:00")),
            active_end=parse_clock(section.get("active_end", "22:00")),
            start_at=parse_timestamp(section.get("start_at", "0")),
            width=section.getint("width", 1280),
            height=section.getint("height", 800),
        )
    except (OSError, KeyError, ValueError, configparser.Error) as error:
        raise Error(f"cannot read config {path}: {error}") from error
    if config.interval < 1 or config.step < 1 or config.width < 1 or config.height < 1:
        raise Error("interval_minutes, step, width and height must be at least 1")
    if config.active_start >= config.active_end:
        raise Error("active_start must be earlier than active_end")
    return config


# ---- files -----------------------------------------------------------------

def write_atomic(path, data):
    """Replace path so that readers never see a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(temp, 0o644)  # the web server runs as another user
        os.replace(temp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_json(path, value):
    write_atomic(path, json.dumps(value).encode())


@contextlib.contextmanager
def lock(data, name):
    """Yield True if we got the lock, False if another run holds it."""
    data.mkdir(parents=True, exist_ok=True)
    with open(data / f"{name}.lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


# ---- movie -----------------------------------------------------------------

def probe(movie):
    """Return (frames per second, total frames)."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "V:0",
         "-show_entries", "stream=avg_frame_rate,r_frame_rate,duration:format=duration",
         "-of", "json", movie],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        raise Error(f"ffprobe failed for {movie}: {result.stderr.strip()}")
    info = json.loads(result.stdout)
    if not info.get("streams"):
        raise Error(f"no video stream in {movie}")
    stream = info["streams"][0]
    fps = 0.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        top, _, bottom = stream.get(key, "0/0").partition("/")
        if float(bottom or 1) > 0 and float(top) > 0:
            fps = float(top) / float(bottom or 1)
            break
    duration = stream.get("duration") or info.get("format", {}).get("duration")
    if not fps or not duration:
        raise Error(f"cannot tell the frame rate or length of {movie}")
    return fps, max(1, int(float(duration) * fps + 0.5))


def movie_key(config):
    """Identify a movie file and output size, to name its frame cache."""
    stat = os.stat(config.movie)
    text = f"{config.movie}|{stat.st_size}|{int(stat.st_mtime)}|{config.width}x{config.height}"
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def extract(config, fps, number, target):
    """Write frame `number` to target. Return False if the movie has no such frame."""
    target.parent.mkdir(parents=True, exist_ok=True)
    # Seeking half a frame early makes ffmpeg's first output exactly this frame.
    seek = max(0.0, (number - 0.5) / fps)
    fit = (f"scale='trunc(iw*sar)':ih,scale={config.width}:{config.height}"
           ":force_original_aspect_ratio=decrease,setsar=1")
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".tmp-") as tmp:
        output = Path(tmp) / "frame.jpg"
        result = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{seek:.6f}", "-i", config.movie,
             "-map", "0:V:0", "-frames:v", "1", "-vf", fit, "-q:v", "2", str(output)],
            capture_output=True, text=True, timeout=600,
        )
        if result.returncode != 0:
            raise Error(f"ffmpeg failed on frame {number}: {result.stderr.strip()}")
        if not output.exists() or output.stat().st_size == 0:
            return False
        os.chmod(output, 0o644)
        os.replace(output, target)
    return True


def frame_path(data, key, number):
    return data / "frames" / key / f"{number}.jpg"


def start_frame(config, fps, total):
    number = round(config.start_at * fps)
    return number if number < total else 0


def following(config, fps, total, number):
    number += config.step
    return number if number < total else start_frame(config, fps, total)


# ---- commands --------------------------------------------------------------

def schedule(config, now):
    """Return (is the screen active, time the current slot began or None)."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    minute = now.hour * 60 + now.minute
    if not config.active_start <= minute < config.active_end:
        return False, None
    slots = (minute - config.active_start) // config.interval
    began = midnight + timedelta(minutes=config.active_start + slots * config.interval)
    return True, began.timestamp()


def publish_page(data, active, state):
    www = data / "www"
    for page in WEB_DIR.glob("*.html"):
        target = www / page.name
        content = page.read_bytes()
        if not target.exists() or target.read_bytes() != content:
            write_atomic(target, content)
    display = {"active": active, "version": state.get("version", 0)}
    if read_json(www / "display.json") != display:
        write_json(www / "display.json", display)


def advance(config, data, now):
    """Publish the next frame if one is due. Return True if it was not cached."""
    state_path = data / "state.json"
    state = read_json(state_path)
    active, slot = schedule(config, now)
    publish_page(data, active, state)
    if not config.movie:
        return False

    new_movie = state.get("movie") != config.movie
    if not new_movie and (not active or state.get("advanced", 0) >= slot):
        return False

    try:
        key = movie_key(config)
    except OSError as error:
        if new_movie:
            raise Error(f"cannot open movie: {error}") from error
        key = state["key"]  # share is offline: carry on with cached frames

    if new_movie or key != state["key"]:
        fps, total = probe(config.movie)
    else:
        fps, total = state["fps"], state["total"]

    if new_movie or state["current"] >= total:
        number = start_frame(config, fps, total)
    else:
        number = following(config, fps, total, state["current"])

    cached = frame_path(data, key, number)
    missed = not cached.exists()
    if missed and not extract(config, fps, number, cached):
        # The reported length can run slightly past the last picture.
        if number < total - fps * 60:
            raise Error(f"ffmpeg produced no picture for frame {number}")
        number = start_frame(config, fps, total)
        cached = frame_path(data, key, number)
        if not cached.exists() and not extract(config, fps, number, cached):
            raise Error(f"ffmpeg produced no picture for frame {number}")

    write_atomic(data / "www" / "frame.jpg", cached.read_bytes())
    state = {
        "movie": config.movie, "key": key, "fps": fps, "total": total, "current": number,
        "advanced": now.timestamp(), "version": state.get("version", 0) + 1,
    }
    write_json(state_path, state)
    publish_page(data, active, state)
    return missed


def generate(config, data):
    """Extract the next day's worth of frames and drop the ones no longer needed."""
    state = read_json(data / "state.json")
    if not config.movie or state.get("movie") != config.movie:
        return  # `advance` publishes the first frame, then calls us
    key = movie_key(config)
    if key != state["key"]:
        fps, total = probe(config.movie)
    else:
        fps, total = state["fps"], state["total"]

    number = state["current"]
    wanted = [number]
    for _ in range(config.frames_per_day()):
        number = following(config, fps, total, number)
        wanted.append(number)

    frames = data / "frames"
    for number in wanted[1:]:
        target = frame_path(data, key, number)
        if not target.exists() and not extract(config, fps, number, target):
            print(f"no picture for frame {number}; assuming end of movie", file=sys.stderr)

    keep = {f"{number}.jpg" for number in wanted}
    for folder in frames.glob("*"):
        if folder.name != key:
            shutil.rmtree(folder, ignore_errors=True)
            continue
        for file in folder.glob("*.jpg"):
            if file.name not in keep:
                file.unlink(missing_ok=True)


def run_generate(config, data):
    with lock(data, "generate") as mine:
        if mine:
            generate(config, data)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["advance", "generate"])
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--data", default=DEFAULT_DATA, type=Path)
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        if args.command == "generate":
            run_generate(config, args.data)
            return 0
        with lock(args.data, "advance") as mine:
            missed = mine and advance(config, args.data, datetime.now())
        if missed:
            # New movie or changed config: fill the cache. The advance lock is
            # released, so later ticks are not held up.
            run_generate(config, args.data)
    except (Error, OSError, subprocess.TimeoutExpired) as error:
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
