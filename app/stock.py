"""Optional real footage from Pexels. Active only when PEXELS_API_KEY is set."""
import os
from pathlib import Path

import httpx

ORIENT = {"9:16": "portrait", "1:1": "square", "16:9": "landscape"}


def enabled():
    return bool(os.environ.get("PEXELS_API_KEY"))


def best_file(video, height):
    """Smallest MP4 that is still at least as tall as the output, else the largest available."""
    files = [f for f in video["video_files"] if f.get("height") and f.get("file_type") == "video/mp4"]
    big = [f for f in files if f["height"] >= height]
    return min(big, key=lambda f: f["height"]) if big else max(files, key=lambda f: f["height"], default=None)


def fetch(query, fmt, height, dest: Path, client=None, used=()):
    """Downloads one matching clip to dest(.mp4). Returns (path, pexels id), or None if nothing matches."""
    own = client is None
    client = client or httpx.Client(timeout=60, follow_redirects=True)
    try:
        r = client.get("https://api.pexels.com/videos/search", headers={"Authorization": os.environ["PEXELS_API_KEY"]},
                       params={"query": query, "orientation": ORIENT[fmt], "size": "medium", "per_page": 10})
        if r.status_code == 401:
            raise RuntimeError("Pexels rejected the API key.")
        r.raise_for_status()
        for v in r.json().get("videos", []):
            f = best_file(v, height)
            if v["id"] in used or not f:
                continue
            path = dest.with_suffix(".mp4")
            with client.stream("GET", f["link"]) as s, open(path, "wb") as out:
                s.raise_for_status()
                for chunk in s.iter_bytes():
                    out.write(chunk)
            return path, v["id"]
        return None
    except httpx.HTTPError as e:
        raise RuntimeError(f"Could not reach Pexels: {e}") from e
    finally:
        if own:
            client.close()
