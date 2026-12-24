"""Uploaded narration in, timed scenes out. Speech recognition runs offline with Whisper."""
import re
import subprocess
import threading
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from . import planner
from .hinglish import romanise

MODEL = Path(__file__).resolve().parent.parent / "models/whisper"
SR = 48000          # uploaded narration keeps its full quality
FPS = 30
MAX_MINUTES = 15
PAUSE = 0.8         # a silence this long ends a scene even without a full stop
LANGUAGES = {"auto", "mr", "hi", "hinglish", "en"}
# Whisper copies the style of its prompt: English words stay in Roman letters. romanise() does the Hindi ones.
ROMAN = "Doston, aaj hum baat karenge naye AI updates ke baare mein. Ye bahut important hai."
_lock = threading.Lock()
_engine = None


def _get():
    global _engine
    if _engine is None:
        if not (MODEL / "model.bin").exists():
            raise RuntimeError("Speech recognition model missing. Run: python setup_models.py")
        from faster_whisper import WhisperModel
        _engine = WhisperModel(str(MODEL), device="cpu", compute_type="int8")
    return _engine


def load(path, sr=SR):
    """Any audio or video file -> mono float32."""
    # -t stops a very long file from filling the memory; one second extra shows that it is too long.
    run = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-t", str(MAX_MINUTES * 60 + 1),
                          "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"], capture_output=True)
    audio = np.frombuffer(run.stdout, np.float32)
    if run.returncode or not len(audio):
        raise ValueError("That recording could not be read, or it has no sound.")
    if len(audio) > MAX_MINUTES * 60 * sr:
        raise ValueError(f"That recording is over {MAX_MINUTES} minutes. Split it into parts.")
    return audio


def transcribe(path, language="auto", progress=lambda p, msg: None, cancelled=lambda: False):
    """Returns ([{w, s, e}], seconds of audio)."""
    audio = load(path, 16000)
    seconds, words = len(audio) / 16000, []
    extra = {"auto": {}, "hinglish": {"language": "hi", "initial_prompt": ROMAN}}.get(language, {"language": language})
    with _lock:
        segments, _ = _get().transcribe(audio, word_timestamps=True, vad_filter=True, **extra)
        for seg in segments:
            if cancelled():
                break
            for w in seg.words or []:
                text = "".join(w.word.split())
                if words and (not re.search(r"\w", text) or re.match(r"\.[a-z]", text)):
                    words[-1]["w"] += text      # loose punctuation, or ".ai", belongs to the word before it
                elif text:
                    s = max(float(w.start), words[-1]["e"] if words else 0.0)
                    words.append({"w": text, "s": s, "e": max(float(w.end), s)})
            progress(min(seg.end / seconds, 1), "Listening to the recording")
    if language == "hinglish":
        for i, w in enumerate(words):
            w["w"] = romanise(w["w"])
            if i == 0 or re.search(r"[.!?]$", words[i - 1]["w"]):
                w["w"] = w["w"][:1].upper() + w["w"][1:]
    if not words and not cancelled():
        raise ValueError("No speech was heard in that recording.")
    return words, seconds


def _key(word):
    return re.sub(r"[^\w\u0900-\u0963]", "", word).lower()


def fit(shown, heard):
    """Give the words to show the times at which they were heard. Wording may differ here and there."""
    if len(shown) == len(heard):
        return [dict(h, w=w) for w, h in zip(shown, heard)]
    out = []
    ops = SequenceMatcher(None, [_key(w) for w in shown], [_key(h["w"]) for h in heard], autojunk=False).get_opcodes()
    for _, a, b, c, d in ops:
        if b - a == d - c:
            out += [dict(h, w=w) for w, h in zip(shown[a:b], heard[c:d])]
        elif b > a:         # different number of words: share the time by length
            s = heard[c]["s"] if d > c else heard[c - 1]["e"] if c else 0.0
            e = heard[d - 1]["e"] if d > c else heard[c]["s"] if c < len(heard) else s
            total, t = sum(len(w) for w in shown[a:b]), s
            for w in shown[a:b]:
                step = max(e - s, 0) * len(w) / total
                out.append({"w": w, "s": t, "e": t + step})
                t += step
    return out


def _sentences(words):
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w["w"])
        gap = words[i + 1]["s"] - w["e"] if i + 1 < len(words) else 0
        if re.search(r"[.!?…।॥][\"']?$", w["w"]) or gap >= PAUSE:
            out.append(" ".join(cur))
            cur = []
    return out + ([" ".join(cur)] if cur else [])


def _snap(t):
    return round(t * FPS) / FPS     # cuts on whole video frames, so no gaps are heard between scenes


def scenes(words, seconds, script=""):
    """Scenes that together cover the whole recording. With a script, its exact wording is used."""
    if script.strip():
        planned = planner.plan(script)
        shown = [w for s in planned for w in s["text"].split()]
        same = SequenceMatcher(None, [_key(w) for w in shown], [_key(w["w"]) for w in words], autojunk=False).ratio()
        if same < 0.25:
            raise ValueError("The script does not match the recording. Clear the script box to use only the recording.")
        words = fit(shown, words)
    else:
        planned = []
        for text in _sentences(words):
            for part in planner._split_long(text):
                if planned and len(part.split()) + len(planned[-1]["text"].split()) <= 6:
                    part = planned.pop()["text"] + " " + part
                planned.append(planner.plan_scene(part))
        if len(planned) > planner.MAX_SCENES:
            raise ValueError(f"That recording makes {len(planned)} scenes; the limit is {planner.MAX_SCENES}. Split it into parts.")
    out, at, begin = [], 0, 0.0
    for i, scene in enumerate(planned):
        n = len(scene["text"].split())
        mine, at = words[at: at + n], at + n
        end = seconds
        if at < len(words):         # change the picture just before the next words start
            gap = max(words[at]["s"] - mine[-1]["e"], 0)
            end = words[at]["s"] - min(gap / 2, 0.15)
        end = _snap(end)
        if end - begin < 0.3 and (out or i < len(planned) - 1):
            continue                # in the script but never spoken
        scene["take"] = {"start": round(begin, 4), "end": round(end, 4),
                         "words": [{"w": w["w"], "s": round(max(w["s"] - begin, 0), 3), "e": round(max(w["e"] - begin, 0), 3)} for w in mine]}
        out.append(scene)
        begin = end
    out[-1]["take"]["end"] = round(_snap(seconds), 4)
    return out
