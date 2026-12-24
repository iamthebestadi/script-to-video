"""Downloads the offline voice (about 350 MB) and speech recognition (about 1.6 GB) models, once."""
import time
from pathlib import Path

import httpx

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
WHISPER = "https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo/resolve/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf/"
DEST = Path(__file__).resolve().parent / "models"
FILES = [(KOKORO, "", n) for n in ("kokoro-v1.0.onnx", "voices-v1.0.bin")] + [
    (WHISPER, "whisper", n) for n in ("config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json", "model.bin")]
TRIES = 8


def download(url, part):
    for attempt in range(1, TRIES + 1):
        try:
            with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r, open(part, "wb") as f:
                r.raise_for_status()
                for chunk in r.iter_bytes():
                    f.write(chunk)
            return
        except httpx.HTTPError as e:
            r = e.response if isinstance(e, httpx.HTTPStatusError) else None
            if attempt == TRIES or (r is not None and r.status_code != 429 and r.status_code < 500):
                raise
            after = r.headers.get("retry-after", "") if r is not None else ""
            wait = min(int(after), 300) if after.isdigit() else min(5 * 2 ** attempt, 120)
            print(f"The download site is busy or the connection dropped. Trying again in {wait} seconds ...", flush=True)
            time.sleep(wait)


if __name__ == "__main__":
    for base, folder, name in FILES:
        path = DEST / folder / name
        part = path.with_name(name + ".part")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            print(name, "already downloaded")
            continue
        print("Downloading", name, "...")
        download(base + name, part)
        part.rename(path)
    print("Ready.")
