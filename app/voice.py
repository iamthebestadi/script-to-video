"""Narration plus word timings for the transcript.

Marathi and Hindi use Microsoft Edge's online voices (the text is sent to Microsoft); English runs offline with Kokoro.
"""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MODEL, VOICES = ROOT / "models/kokoro-v1.0.onnx", ROOT / "models/voices-v1.0.bin"
CACHE = ROOT / "data/voice"
SR = 24000
VOICE_NAMES = {
    "mr-IN-ManoharNeural": "Manohar - Marathi, male", "mr-IN-AarohiNeural": "Aarohi - Marathi, female",
    "hi-IN-MadhurNeural": "Madhur - Hindi, male", "hi-IN-SwaraNeural": "Swara - Hindi, female",
    "am_michael": "Michael - US, warm", "am_fenrir": "Fenrir - US, deep", "am_puck": "Puck - US, energetic",
    "af_heart": "Heart - US, natural", "af_bella": "Bella - US, expressive", "af_nicole": "Nicole - US, soft",
    "bm_george": "George - UK", "bm_fable": "Fable - UK", "bf_emma": "Emma - UK",
}
_lock = threading.Lock()
_engine = None


def _get():
    global _engine
    if _engine is None:
        if not MODEL.exists() or not VOICES.exists():
            raise RuntimeError("Voice model missing. Run: python setup_models.py")
        from kokoro_onnx import Kokoro
        _engine = Kokoro(str(MODEL), str(VOICES))
    return _engine


def _silences(audio):
    """Centres (seconds) of internal pauses, longest first."""
    hop = SR // 100
    n = len(audio) // hop
    rms = np.sqrt((audio[: n * hop].reshape(n, hop) ** 2).mean(1))
    quiet = rms < max(rms.max() * 0.03, 1e-4)
    runs, start = [], None
    for i, q in enumerate(quiet):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if start > 0 and i - start >= 9:
                runs.append((i - start, start / 100, i / 100))
            start = None
    return sorted(runs, reverse=True)


def align(words, weights, audio):
    """Spread words over the audio by phoneme length, pinned to the pauses at punctuation."""
    dur = len(audio) / SR
    marks = [i for i, w in enumerate(words[:-1]) if re.search(r"[,.;:!?…—–]['\"]?$", w)]
    gaps = sorted(_silences(audio)[: len(marks)], key=lambda g: g[1])
    if len(gaps) != len(marks):
        marks, gaps = [], []
    out, first, t0 = [], 0, 0.0
    for end_word, (_, a, b) in list(zip(marks, gaps)) + [(len(words) - 1, (0, dur, dur))]:
        seg = weights[first : end_word + 1]
        scale, t = (a - t0) / sum(seg), t0
        for w, wt in zip(words[first : end_word + 1], seg):
            out.append({"w": w, "s": round(t, 3), "e": round(t + wt * scale, 3)})
            t += wt * scale
        first, t0 = end_word + 1, b
    return out


def _map_words(words, marks):
    """Attach the service's word times to our words; it drops punctuation and may split or join words."""
    text, starts, pos = " ".join(words), [], 0
    for w in words:
        starts.append(pos)
        pos += len(w) + 1
    out, at = [None] * len(words), 0
    for m in marks:
        found = text.find(m["text"], at)
        if found < 0:
            continue
        at = found + len(m["text"])
        s, e = m["offset"] / 1e7, (m["offset"] + m["duration"]) / 1e7
        for i, st in enumerate(starts):
            if st < at and st + len(words[i]) > found:
                out[i] = [out[i][0], e] if out[i] else [s, e]
    for i, v in enumerate(out):     # anything unmatched shares the gap between its neighbours
        if v is None:
            s = out[i - 1][1] if i else 0.0
            e = next((x[0] for x in out[i + 1:] if x), s + 0.3)
            out[i] = [s, max(e, s)]
    return [{"w": w, "s": round(s, 3), "e": round(e, 3)} for w, (s, e) in zip(words, out)]


def _speak_online(text, voice, speed):
    import edge_tts

    async def run():
        mp3, marks = bytearray(), []
        talk = edge_tts.Communicate(text, voice, rate=f"{(speed - 1) * 100:+.0f}%", boundary="WordBoundary",
                                    proxy=os.environ.get("HTTPS_PROXY") or None)
        async for c in talk.stream():
            if c["type"] == "audio":
                mp3.extend(c["data"])
            else:
                marks.append(c)
        return bytes(mp3), marks

    error = None
    for wait in (0, 2, 6):      # the free service drops a connection now and then
        time.sleep(wait)
        try:
            mp3, marks = asyncio.run(run())
            break
        except Exception as e:
            error = e
    else:
        raise RuntimeError(f"The online voice service could not be reached ({type(error).__name__}). "
                           "Check your internet connection and try again.") from error
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", "-", "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                         input=mp3, capture_output=True, check=True).stdout
    timing = _map_words(text.split(), marks)
    audio = np.frombuffer(pcm, np.float32)[: int((timing[-1]["e"] + 0.2) * SR)].copy()
    fade = min(len(audio), SR // 50)
    audio[len(audio) - fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    return audio, timing


def speak(text, voice="am_michael", speed=1.0):
    """Returns (mono float32 audio at 24 kHz, [{w, s, e}]). Cached, so re-renders are quick."""
    if voice not in VOICE_NAMES:
        raise ValueError(f"Unknown voice: {voice}")
    CACHE.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"2|{voice}|{speed:.2f}|{text}".encode()).hexdigest()[:24]
    wav, meta = CACHE / f"{key}.npy", CACHE / f"{key}.json"
    if wav.exists() and meta.exists():
        return np.load(wav), json.loads(meta.read_text(encoding="utf-8"))
    lang = "en-gb" if voice[0] == "b" else "en-us"
    if "Neural" in voice:
        audio, timing = _speak_online(text, voice, speed)
        np.save(wav, audio)
        meta.write_text(json.dumps(timing), encoding="utf-8")
        return audio, timing
    with _lock:
        k = _get()
        audio, sr = k.create(text, voice=voice, speed=speed, lang=lang)
        words = text.split()
        weights = [max(len(k.tokenizer.phonemize(w, lang)), 1) + 1 for w in words]
    if sr != SR or not len(audio):
        raise RuntimeError("The voice engine returned no audio.")
    audio = np.asarray(audio, np.float32)
    timing = align(words, weights, audio)
    np.save(wav, audio)
    meta.write_text(json.dumps(timing), encoding="utf-8")
    return audio, timing
