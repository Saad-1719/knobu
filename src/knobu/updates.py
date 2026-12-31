"""Stable GitHub releases shared by the settings window and the daemon."""

import json
import logging
import os
import re
import tempfile
import threading
import time
from http.client import HTTPException
from pathlib import Path
from urllib.request import Request, urlopen

from knobu import __version__, config

REPO = "Saad-1719/knobu"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DAY = 86400
DEFAULTS = {"automatic": True}
log = logging.getLogger("knobu.updates")


def version(tag: str) -> tuple[int, ...]:
    if not isinstance(tag, str) or not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Invalid stable release tag")
    return tuple(map(int, tag.removeprefix("v").split(".")))


def newer(tag: str) -> bool:
    return version(tag) > version(__version__)


def release_url(tag: str) -> str:
    version(tag)
    return f"https://github.com/{REPO}/releases/tag/{tag}"


def cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "knobu"


def _save(name: str, data: dict) -> None:
    directory = cache_dir()
    directory.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=directory, mode="w", delete=False)
    path = Path(tmp.name)
    try:
        with tmp:
            json.dump(data, tmp)
        path.replace(directory / name)
    finally:
        path.unlink(missing_ok=True)


def _load(name: str) -> dict:
    try:
        data = json.loads((cache_dir() / name).read_text())
        version(data["tag"])
        if isinstance(data["time"], (int, float)):
            return data
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return {}


def available() -> str | None:
    tag = _load("release.json").get("tag")
    return tag if tag and newer(tag) else None


def check() -> str:
    """Fetch on a worker thread. Only use the tag, never server-supplied URLs or markup."""
    request = Request(LATEST, headers={"User-Agent": "Knobu", "Accept": "application/vnd.github+json"})
    with urlopen(request, timeout=10) as response:
        release = json.loads(response.read(1024 * 1024))
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        raise ValueError("Expected a stable release")
    tag = release.get("tag_name")
    version(tag)
    _save("release.json", {"tag": tag, "time": time.time()})
    return tag


def automatic() -> bool:
    return config.module_settings(config.load(), "updates", DEFAULTS)["automatic"]


def notify_release(tag: str) -> int:
    from knobu.system.notify import notify
    return notify(f"Knobu {tag} is available",
                  "Open the Knobu dashboard to see what’s new and download the update.")


def check_background(stop: threading.Event) -> None:
    """Poll preferences locally. Back off for an hour after network errors."""
    while not stop.is_set():
        delay = 60
        try:
            if automatic():
                cached = _load("release.json")
                if not cached or not 0 <= time.time() - cached["time"] < DAY:
                    tag = check()
                else:
                    tag = cached["tag"]
                if (newer(tag) and _load("notified.json").get("tag") != tag
                        and not stop.is_set() and automatic()):
                    if notify_release(tag):
                        _save("notified.json", {"tag": tag, "time": time.time()})
        except (OSError, ValueError, HTTPException) as err:
            log.warning("Update check failed: %s", err)
            delay = 3600
        stop.wait(delay)
