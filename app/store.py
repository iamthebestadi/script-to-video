"""Permanent storage for the online version, where the disk is wiped whenever the server sleeps.

Not used when the app runs on your own computer (STORE_URL is unset).
"""
import os

import httpx

URL = os.environ.get("STORE_URL", "").rstrip("/")
TIMEOUT = httpx.Timeout(300, connect=10)


def enabled():
    return bool(URL)


def put(key, path):
    if not enabled():
        return
    with open(path, "rb") as f:
        r = httpx.put(f"{URL}/{key}", content=f, headers={"Content-Length": str(path.stat().st_size)}, timeout=TIMEOUT)
    if r.status_code != 204:
        raise RuntimeError("The file could not be saved. Please try again.")


def fetch(key, path):
    """Bring a stored file back to the local disk. False when it does not exist."""
    if not enabled():
        return False
    part = path.with_name(path.name + ".part")
    with httpx.stream("GET", f"{URL}/{key}", timeout=TIMEOUT) as r:
        if r.status_code == 404:
            return False
        r.raise_for_status()
        with open(part, "wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    part.rename(path)
    return True


def add_video(token, row):
    r = httpx.post(f"{URL}/videos", json=row, headers={"x-user-token": token}, timeout=TIMEOUT)
    if r.status_code != 201:
        raise RuntimeError("The video was made but could not be added to your list. Please try again.")
