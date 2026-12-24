"""Draws the video frame by frame with Skia and pipes it to ffmpeg."""
import io
import math
import re
import subprocess
import threading
import zipfile
from collections import deque
from functools import lru_cache
from pathlib import Path

import numpy as np
import resvg_py
import skia

from . import cards
from . import listen
from . import voice as tts
from .hinglish import respell
from .text import fit, shape

ASSETS = Path(__file__).resolve().parent.parent / "assets"
FPS = 30
GAP = 0.28          # breath between scenes, seconds
TAIL = 0.7          # hold after the last word
TRANS = 0.26        # scene transition length
FORMATS = {"9:16": (1080, 1920), "1:1": (1080, 1080), "16:9": (1920, 1080)}
QUALITY = {"standard": ("veryfast", "20"), "high": ("medium", "16")}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}
STYLES = {
    "midnight": {"bg": [("#101a3f", "#05070f"), ("#0d2f38", "#04090c"), ("#2c1440", "#08050f")],
                 "ink": "#ffffff", "accent": "#ffd23f", "on_accent": "#14130a", "glow": "#5b7cff"},
    "vivid": {"bg": [("#ff6a3d", "#b5179e"), ("#0077ff", "#4a14b8"), ("#00a884", "#045a8d")],
              "ink": "#ffffff", "accent": "#fff04d", "on_accent": "#1b1436", "glow": "#ffffff"},
    "clean": {"bg": [("#ffffff", "#dfe7f5"), ("#fffdf7", "#f3e6d0"), ("#fbfffd", "#d5eee4")],
              "ink": "#10182b", "accent": "#1f5eff", "on_accent": "#ffffff", "glow": "#ffffff"},
}

SMOOTH = skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear)


def rgba(hex_, a=1.0):
    h = hex_.lstrip("#")
    return skia.Color(int(h[:2], 16), int(h[2:4], 16), int(h[4:], 16), int(255 * max(0, min(1, a))))


def ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def spring(x):
    """0 -> 1 with a small overshoot."""
    if x <= 0:
        return 0.0
    return 1.0 if x >= 1 else 1 + 2.2 * (x - 1) ** 3 + 1.2 * (x - 1) ** 2


def decode(data):
    """Decode now: Skia otherwise decodes lazily from a buffer Python may already have freed."""
    im = skia.Image.MakeFromEncoded(skia.Data.MakeWithCopy(data))
    return im.makeRasterImage() if im else None


@lru_cache(maxsize=48)
def icon(name, size):
    with zipfile.ZipFile(ASSETS / "icons.zip") as z:
        svg = z.read(name + ".svg").decode()
    png = bytes(resvg_py.svg_to_bytes(svg_string=svg, width=size, height=size, skip_system_fonts=True))
    return decode(png)


@lru_cache(maxsize=8)
def background(style, variant, w, h):
    """Dithered gradient with a soft spotlight; static so it is drawn once per scene look."""
    st = STYLES[style]
    top, bottom = st["bg"][variant % len(st["bg"])]
    surf = skia.Surface(w, h)
    c = surf.getCanvas()
    c.drawPaint(skia.Paint(Dither=True, Shader=skia.GradientShader.MakeLinear(
        [(0, 0), (w * 0.35, h)], [rgba(top), rgba(bottom)])))
    c.drawPaint(skia.Paint(Dither=True, Shader=skia.GradientShader.MakeRadial(
        (w / 2, h * 0.4), max(w, h) * 0.45, [rgba(st["glow"], 0.30), rgba(st["glow"], 0)])))
    return surf.makeImageSnapshot()


class Clip:
    """Frames of a stock/uploaded video, looped and cropped to fill the canvas."""

    def __init__(self, path, w, h, limit=None):
        self.size, self.shape, self.frame = w * h * 4, (h, w, 4), None
        cmd = ["ffmpeg", "-v", "error", "-stream_loop", "-1", "-i", str(path), "-an", "-vf",
               f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},fps={FPS}"]
        cmd += ["-frames:v", str(limit)] if limit else []
        self.p = subprocess.Popen(cmd + ["-f", "rawvideo", "-pix_fmt", "rgba", "-"],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def next(self):
        buf = self.p.stdout.read(self.size)
        if len(buf) == self.size:
            self.frame = skia.Image.fromarray(np.frombuffer(buf, np.uint8).reshape(self.shape),
                                              colorType=skia.kRGBA_8888_ColorType)
        if self.frame is None:
            raise RuntimeError("Could not read one of the video clips.")
        return self.frame

    def close(self):
        self.p.kill()
        self.p.stdout.close()
        self.p.wait()


def caption_groups(words, max_chars=17, max_words=4):
    """Short caption phrases: up to 4 words, broken at punctuation."""
    groups, cur = [], []
    for i, w in enumerate(words):
        if cur and (len(cur) == max_words or sum(len(words[j]["w"]) + 1 for j in cur) + len(w["w"]) > max_chars):
            groups.append(cur)
            cur = []
        cur.append(i)
        if re.search(r"[,.;:!?…]['\"]?$", w["w"]):
            groups.append(cur)
            cur = []
    return groups + ([cur] if cur else [])


class Scene:
    def __init__(self, spec, words, dur, index, opts, still=False):
        self.words, self.dur, self.index = words, dur, index
        self.style, self.st = opts["style"], STYLES[opts["style"]]
        self.w, self.h = FORMATS[opts["format"]]
        self.captions = opts.get("captions", "word")
        self.embers = opts.get("embers", True)
        self.groups = caption_groups(words)
        self.beats = [dict(b, t=0.0 if i == 0 else words[min(b["word"], len(words) - 1)]["s"])
                      for i, b in enumerate(spec["beats"])]
        self.section, self.at = spec.get("section") or "", opts.get("progress_span", (0, 0))
        prev = None
        for b in self.beats:        # rows a checklist shares with the one before it stay put
            grows = b["kind"] == "list" and prev and prev["kind"] == "list" and b["value"].startswith(prev["value"] + "|")
            b["seen"] = len(prev["value"].split("|")) if grows else 0
            b["group"] = prev["group"] if grows else {"slots": 0}
            b["group"]["slots"] = max(b["group"]["slots"], len(b["value"].split("|")))
            prev = b
        self.image = self.clip = None
        media = spec.get("media_path")
        if media and Path(media).suffix.lower() in VIDEO_EXT:
            self.clip = Clip(media, self.w, self.h, 1 if still else None)
        elif media:
            self.image = decode(Path(media).read_bytes())
            if self.image is None:
                raise ValueError("Could not read one of the images. Use JPG, PNG or WebP.")

    def close(self):
        if self.clip:
            self.clip.close()

    def draw(self, c, t):
        if self.clip or self.image:
            self._media(c, t)
            if self.embers:
                draw_embers(c, self.w, self.h, t + self.index * 7)
        else:
            c.drawImage(background(self.style, self.index, self.w, self.h), 0, 0)
        self._beat(c, t)
        if self.captions == "phrase":
            self._caption(c, t)
        elif self.captions == "word":
            self._word(c, t)

    def overlay(self, c, t):
        """Section name and progress through the whole video."""
        side = min(self.w, self.h)
        start, total = self.at
        if self.section:
            line = fit(self.section, side * 0.034, self.w * 0.62)
            x, y, ph = side * 0.06, side * 0.075, side * 0.066
            c.drawRoundRect(skia.Rect.MakeXYWH(x, y, line.width + ph, ph), ph / 2, ph / 2, skia.Paint(Color=rgba("#000000", 0.45), AntiAlias=True))
            c.drawCircle(x + ph * 0.42, y + ph / 2, ph * 0.13, skia.Paint(Color=rgba(self.st["accent"]), AntiAlias=True))
            line.draw(c, x + ph * 0.72, y + ph / 2 + line.cap / 2, skia.Paint(Color=skia.ColorWHITE, AntiAlias=True))
        if self.section and total:
            c.drawRect(skia.Rect.MakeWH(self.w * (start + t) / total, side * 0.008), skia.Paint(Color=rgba(self.st["accent"])))

    def _media(self, c, t):
        w, h = self.w, self.h
        if self.clip:
            c.drawImage(self.clip.next(), 0, 0)
        else:
            im, p = self.image, t / max(self.dur, 0.1)
            zoom = 1.03 + 0.09 * (p if self.index % 2 == 0 else 1 - p)
            s = max(w / im.width(), h / im.height()) * zoom
            iw, ih = im.width() * s, im.height() * s
            drift = (p - 0.5) * (1 if self.index % 4 < 2 else -1)       # slow camera pan inside the spare edge
            c.drawImageRect(im, skia.Rect.MakeXYWH((w - iw) * (0.5 + drift * 0.6), (h - ih) / 2, iw, ih),
                            skia.SamplingOptions(skia.CubicResampler.CatmullRom()))
        # Darken only behind the captions so the picture itself stays clear.
        c.drawPaint(skia.Paint(Dither=True, Shader=skia.GradientShader.MakeLinear(
            [(0, h * 0.5), (0, h)], [rgba("#000000", 0), rgba("#000000", 0.45)])))

    def _beat(self, c, t):
        cur = None
        for b in self.beats:
            if t >= b["t"] - 0.08:
                cur = b
        if cur is None:
            return
        on_media = bool(self.clip or self.image)
        if on_media and (cur["kind"] != "stat" or re.fullmatch(r"\d{3,4}", cur["value"])):
            return      # real footage already is the visual; only numbers go on top
        age = t - max(cur["t"] - 0.08, 0)
        if self.index == 0 and cur is self.beats[0]:
            age += 0.6      # the video opens on a finished picture, since frame one is often the thumbnail
        side = min(self.w, self.h)
        cx, cy = self.w / 2, self.h * (0.40 if self.h > self.w else 0.41)
        pop = spring(age / 0.38)
        c.save()
        c.translate(cx, cy + math.sin(t * 1.9) * side * 0.008)
        if self.h <= self.w:        # shorter frames: leave room for the captions
            c.scale(0.8, 0.8)
        if cur["kind"] not in cards.KINDS or cur["kind"] in ("chip", "code"):
            c.scale(pop, pop)
        st = self.st
        pal = {"ink": rgba(st["ink"]), "accent": rgba(st["accent"]), "on_accent": rgba(st["on_accent"]),
               "card": rgba("#ffffff"), "card_a": 0.85 if self.style == "clean" else 0.13}
        if cur["kind"] == "list":
            cards.checklist(c, cur["value"], cur["seen"], cur["group"]["slots"], age, side, pal, spring)
        elif cur["kind"] in cards.KINDS:
            getattr(cards, cur["kind"])(c, cur["value"], age, side, pal, spring)
        elif cur["kind"] == "icon":
            size = int(side * (0.60 if self.h > self.w else 0.52))
            if cur.get("label"):
                size = int(side * 0.42)
                c.translate(0, -side * 0.06)
            shadow = skia.Paint(Color=rgba("#000000", 0.28), AntiAlias=True,
                                MaskFilter=skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, size * 0.045))
            c.drawOval(skia.Rect.MakeXYWH(-size * 0.32, size * 0.50, size * 0.64, size * 0.07), shadow)
            c.rotate(math.sin(t * 1.3) * 1.6)
            c.drawImageRect(icon(cur["value"], size), skia.Rect.MakeXYWH(-size / 2, -size / 2, size, size), SMOOTH)
            if cur.get("label"):
                c.rotate(-math.sin(t * 1.3) * 1.6)
                line = fit(cur["label"], side * 0.075, side * 0.88)
                line.draw(c, -line.width / 2, size * 0.5 + side * 0.10, skia.Paint(Color=rgba(self.st["ink"]), AntiAlias=True))
        else:
            self._big_text(c, cur, age, side, on_media)
        c.restore()

    def _big_text(self, c, beat, age, side, on_media):
        text = beat["value"]
        colour = "#ffffff" if on_media else self.st["ink"]
        accent = STYLES["midnight"]["accent"] if on_media else self.st["accent"]
        ring = beat["kind"] == "stat" and re.fullmatch(r"\d+(\.\d+)?%", text) and float(text[:-1]) <= 100
        full = fit(text, side * (0.21 if ring else 0.27), side * (0.46 if ring else 0.86))
        now = shape(count_up(text, ease(age / 0.7)), full.size) if beat["kind"] == "stat" else full
        if ring:
            r = side * 0.32
            box = skia.Rect.MakeLTRB(-r, -r, r, r)
            pen = dict(AntiAlias=True, Style=skia.Paint.kStroke_Style, StrokeWidth=side * 0.05,
                       StrokeCap=skia.Paint.kRound_Cap)
            if on_media:
                c.drawCircle(0, 0, r, skia.Paint(Color=rgba("#000000", 0.45), AntiAlias=True))
            c.drawArc(box, 0, 360, False, skia.Paint(Color=rgba(colour, 0.16), **pen))
            c.drawArc(box, -90, 3.6 * float(text[:-1]) * ease(age / 0.7), False, skia.Paint(Color=rgba(accent), **pen))
        x, y = -now.width / 2, now.cap / 2
        if on_media:
            now.draw(c, x, y, skia.Paint(Color=rgba("#000000", 0.7), AntiAlias=True,
                         MaskFilter=skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, side * 0.015)))
        now.draw(c, x, y, skia.Paint(Color=rgba(colour if ring else accent), AntiAlias=True))
        if not ring:
            half = full.width / 2 * ease(age / 0.5)
            top = y + side * 0.05
            c.drawRoundRect(skia.Rect.MakeLTRB(-half, top, half, top + side * 0.014), 8, 8,
                            skia.Paint(Color=rgba(colour, 0.9), AntiAlias=True))

    def _caption(self, c, t):
        group = None
        for g in self.groups:
            if t >= self.words[g[0]]["s"] - 0.05:
                group = g
        if group is None:
            return
        side = min(self.w, self.h)
        size = side * (0.082 if self.h >= self.w else 0.072)
        limit = self.w * 0.86
        widest = max(shape(self.words[i]["w"].upper(), size).width for i in group)
        size *= min(1, limit / widest)
        space = size * 0.32
        lines, cur, cw = [], [], 0
        for i in group:
            line = shape(self.words[i]["w"].upper(), size)
            if cur and cw + space + line.width > limit:
                lines.append((cur, cw))
                cur, cw = [], 0
            cw += line.width + (space if cur else 0)
            cur.append((i, line))
        lines.append((cur, cw))
        on_media = bool(self.clip or self.image)
        ink = "#ffffff" if on_media else self.st["ink"]
        outline = "#000000" if ink == "#ffffff" else "#ffffff"
        base = self.h * (0.705 if self.h > self.w else 0.83)
        k = 0.92 + 0.08 * ease((t - self.words[group[0]]["s"] + 0.05) / 0.12)
        c.save()
        c.translate(self.w / 2, base)
        c.scale(k, k)
        cap = size * 0.7
        for n, (line, lw) in enumerate(lines):
            x, y = -lw / 2, n * size * 1.45
            for i, s in line:
                nxt = self.words[i + 1]["s"] if i + 1 < len(self.words) else 1e9
                if self.words[i]["s"] <= t < nxt:
                    c.drawRoundRect(skia.Rect.MakeLTRB(x - size * 0.17, y - cap - size * 0.24, x + s.width + size * 0.17,
                                    y + size * 0.24), size * 0.2, size * 0.2,
                                    skia.Paint(Color=rgba(self.st["accent"]), AntiAlias=True))
                    s.draw(c, x, y, skia.Paint(Color=rgba(self.st["on_accent"]), AntiAlias=True))
                else:
                    s.draw(c, x, y, skia.Paint(Color=rgba(outline, 0.85), AntiAlias=True, StrokeWidth=size * 0.14,
                                 Style=skia.Paint.kStroke_Style, StrokeJoin=skia.Paint.kRound_Join))
                    s.draw(c, x, y, skia.Paint(Color=rgba(ink), AntiAlias=True))
                x += s.width + space
        c.restore()


    def _word(self, c, t):
        """One big word at a time, exactly as it is spoken."""
        i = max((k for k, w in enumerate(self.words) if t >= w["s"] - 0.04), default=None)
        if i is None:
            return
        text = re.sub(r"^[\"'(]+|[\"'),.;:!?…।॥]+$", "", self.words[i]["w"]) or self.words[i]["w"]
        side = min(self.w, self.h)
        line = fit(text, side * 0.105, self.w * 0.86)
        on_media = bool(self.clip or self.image)
        ink = "#ffffff" if on_media else self.st["ink"]
        outline = "#000000" if ink == "#ffffff" else "#ffffff"
        k = 0.8 + 0.2 * spring((t - self.words[i]["s"] + 0.04) / 0.16)
        c.save()
        c.translate(self.w / 2, self.h * (0.70 if self.h > self.w else 0.87))
        c.scale(k, k)
        c.skew(-0.10, 0)
        x = -line.width / 2
        line.draw(c, x, side * 0.006, skia.Paint(Color=rgba("#000000", 0.5), AntiAlias=True,
                  MaskFilter=skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, side * 0.012)))
        line.draw(c, x, 0, skia.Paint(Color=rgba(outline), AntiAlias=True, StrokeWidth=line.size * 0.16,
                  Style=skia.Paint.kStroke_Style, StrokeJoin=skia.Paint.kRound_Join))
        line.draw(c, x, 0, skia.Paint(Color=rgba(ink), AntiAlias=True))
        c.restore()


_rng = np.random.default_rng(7)
EMBERS = _rng.random((34, 5))       # x, y, speed, size, phase


def draw_embers(c, w, h, t):
    """Small warm sparks drifting up through the picture."""
    side = min(w, h)
    for x, y, v, size, ph in EMBERS:
        yy = (y - t * (0.02 + 0.05 * v)) % 1.0
        xx = x + 0.025 * math.sin(t * (0.5 + v) + ph * 6.3)
        a = (0.35 + 0.45 * math.sin(t * (1.5 + 2 * v) + ph * 6.3) ** 2) * min(1, 6 * yy, 6 * (1 - yy))
        r = side * (0.0015 + 0.0035 * size)
        c.drawCircle(xx * w, yy * h, r * 3, skia.Paint(Color=rgba("#ff9a3c", a * 0.22), AntiAlias=True))
        c.drawCircle(xx * w, yy * h, r, skia.Paint(Color=rgba("#ffe2a8", a), AntiAlias=True))


def draw_logo(c, logo, w, h):
    """Channel logo, top right, inside the area the Shorts player leaves free."""
    side = min(w, h)
    s = min(side * 0.18 / logo.width(), side * 0.18 / logo.height())
    lw, lh = logo.width() * s, logo.height() * s
    c.drawImageRect(logo, skia.Rect.MakeXYWH(w - lw - side * 0.05, side * 0.05, lw, lh), SMOOTH)


OUTRO = 2.6


def draw_outro(c, logo, text, w, h, t):
    side = min(w, h)
    c.drawImage(background("midnight", 0, w, h), 0, 0)
    draw_embers(c, w, h, t)
    if logo:
        s = side * 0.72 / max(logo.width(), logo.height()) * spring(t / 0.5)
        lw, lh = logo.width() * s, logo.height() * s
        c.drawImageRect(logo, skia.Rect.MakeXYWH((w - lw) / 2, h * 0.42 - lh / 2, lw, lh), SMOOTH)
    if text:
        line = fit(text, side * 0.085, w * 0.86)
        line.draw(c, (w - line.width) / 2, h * (0.72 if logo else 0.5) if h > w else h * (0.93 if logo else 0.5),
                  skia.Paint(Color=rgba("#ffffff", ease((t - 0.25) / 0.4)), AntiAlias=True))


def count_up(text, p):
    m = re.match(r"^([$€£₹]?)([\d,]+(?:\.\d+)?)(.*)$", text)
    if not m or p >= 1 or re.fullmatch(r"\d{4}", text) or not text.isascii():
        return text
    raw = m[2].replace(",", "")
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    return f"{m[1]}{float(raw) * p:{',' if ',' in m[2] else ''}.{decimals}f}{m[3]}"


def _frame(w, h):
    arr = np.zeros((h, w, 4), np.uint8)
    return arr, skia.Surface(arr, colorType=skia.kRGBA_8888_ColorType)


def _estimated_words(text):
    out, t = [], 0.0
    for w in text.split():
        d = 0.12 + 0.05 * len(w)
        out.append({"w": w, "s": round(t, 3), "e": round(t + d, 3)})
        t += d
    return out


def preview(spec, index, opts, beat=0):
    """One JPEG of a scene, without generating the voice."""
    words = _estimated_words(spec["text"])
    scene = Scene(spec, words, words[-1]["e"], index, opts, still=True)
    try:
        arr, surf = _frame(scene.w, scene.h)
        b = scene.beats[min(beat, len(scene.beats) - 1)] if scene.beats else {"t": 0}
        later = [x["t"] - 0.1 for x in scene.beats if x["t"] > b["t"]]
        scene.draw(surf.getCanvas(), min([b["t"] + (3.0 if b["kind"] == "code" else 0.9), *later]))
        scene.overlay(surf.getCanvas(), 0)
        if opts.get("logo_path"):
            draw_logo(surf.getCanvas(), decode(Path(opts["logo_path"]).read_bytes()), scene.w, scene.h)
        buf = io.BytesIO()
        skia.Image.fromarray(arr, colorType=skia.kRGBA_8888_ColorType).save(buf, skia.kJPEG)
        return buf.getvalue()
    finally:
        scene.close()


def _stamp(t, sep=","):
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}{sep}{ms % 1000:03}"


def write_transcripts(timeline, base):
    srt, txt, n = [], [], 0
    for start, _, words in timeline:
        for g in caption_groups(words, 42, 9):
            n += 1
            line = " ".join(words[i]["w"] for i in g)
            srt.append(f"{n}\n{_stamp(start + words[g[0]]['s'])} --> {_stamp(start + words[g[-1]]['e'])}\n{line}\n")
        txt.append(f"[{_stamp(start, '.')[3:-4]}] {' '.join(w['w'] for w in words)}")
    base.with_suffix(".srt").write_text("\n".join(srt), encoding="utf-8")
    base.with_suffix(".txt").write_text("\n".join(txt) + "\n", encoding="utf-8")


def _write_wav(path, audio, sr):
    import wave
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


def _take(recording, specs, i):
    """Sound and word times of one scene of an uploaded recording."""
    take = specs[i]["take"]
    a, b = (round(take[k] * FPS) * listen.SR // FPS for k in ("start", "end"))      # whole frames: no gaps, no drift
    audio = recording[a:b].copy()
    if not len(audio):
        raise ValueError("A scene lies outside the recording. Create the scenes again.")
    n = min(len(audio) // 2, listen.SR // 100)      # soften cuts where scenes were moved or deleted
    if i and specs[i - 1]["take"]["end"] != take["start"]:
        audio[:n] *= np.linspace(0, 1, n, dtype=np.float32)
    if i == len(specs) - 1 or specs[i + 1]["take"]["start"] != take["end"]:
        audio[len(audio) - n:] *= np.linspace(1, 0, n, dtype=np.float32)
    return audio, listen.fit(specs[i]["text"].split(), take["words"])


def render(specs, opts, out, progress=lambda p, msg: None, cancelled=lambda: False):
    """Voice, transcript and video for a list of scenes. Writes out(.mp4/.srt/.txt)."""
    w, h = FORMATS[opts["format"]]
    timeline, chunks, frame0 = [], [], 0
    recording = listen.load(opts["narration_path"]) if opts.get("narration_path") else None
    sr = tts.SR if recording is None else listen.SR
    for i, s in enumerate(specs):
        if cancelled():
            return
        if recording is not None:       # the user's own recording, cut at the scene borders
            audio, words = _take(recording, specs, i)
            frames = max(round((len(audio) / sr + (TAIL if i == len(specs) - 1 else 0)) * FPS), 1)
            pad = np.zeros(frames * sr // FPS, np.float32)
            pad[: len(audio)] = audio[: len(pad)]
            chunks.append(pad)
            timeline.append((frame0 / FPS, frames, words))
            frame0 += frames
            continue
        progress(0.3 * i / len(specs), f"Recording voice {i + 1} of {len(specs)}")
        spoken = respell(s["text"]) if "Neural" in opts["voice"] else s["text"]
        audio, words = tts.speak(spoken, opts["voice"], opts["speed"])
        words = [dict(w, w=shown) for w, shown in zip(words, s["text"].split())]
        # Whole frames per scene keep sound and picture locked together on long videos.
        frames = math.ceil((len(audio) / tts.SR + (TAIL if i == len(specs) - 1 else GAP)) * FPS)
        pad = np.zeros(frames * tts.SR // FPS, np.float32)
        pad[: len(audio)] = audio
        chunks.append(pad)
        timeline.append((frame0 / FPS, frames, words))
        frame0 += frames
    write_transcripts(timeline, out)
    logo = decode(Path(opts["logo_path"]).read_bytes()) if opts.get("logo_path") else None
    outro = round(OUTRO * FPS) if opts.get("outro") and (logo or opts.get("outro_text")) else 0
    if outro:
        chunks.append(np.zeros(outro * sr // FPS, np.float32))
        frame0 += outro
    wav = out.with_suffix(".wav")
    _write_wav(wav, np.concatenate(chunks), sr)

    preset, crf = QUALITY[opts["quality"]]
    total = frame0 / FPS
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", str(FPS),
           "-i", "-", "-i", str(wav)]
    if opts.get("music_path"):
        cmd += ["-stream_loop", "-1", "-i", str(opts["music_path"]), "-filter_complex",
                f"[1:a]aresample=48000,asplit[v][k];[2:a]aresample=48000,volume={opts['music_volume']:.3f},"
                f"afade=t=out:st={max(total - 1.5, 0):.2f}:d=1.5[m];"
                "[m][k]sidechaincompress=threshold=0.03:ratio=5:attack=20:release=350[d];"
                "[v][d]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]",
                "-map", "0:v", "-map", "[a]"]
    else:
        cmd += ["-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-map", "0:v", "-map", "1:a"]
    cmd += ["-vf", "scale=out_color_matrix=bt709:out_range=tv", "-c:v", "libx264", "-preset", preset, "-crf", crf,
            "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-t", f"{total:.3f}", "-movflags", "+faststart", str(out)]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    errs = deque(maxlen=20)
    reader = threading.Thread(target=lambda: errs.extend(enc.stderr), daemon=True)
    reader.start()
    arr, surf = _frame(w, h)
    c, done, last, ok = surf.getCanvas(), 0, None, False
    try:
        for i, (spec, (begin, frames, words)) in enumerate(zip(specs, timeline)):
            scene = Scene(spec, words, frames / FPS, i, {**opts, "progress_span": (begin, frame0 / FPS)})
            try:
                for n in range(frames):
                    if cancelled():
                        return
                    t = n / FPS
                    p = ease(t / TRANS) if last is not None else 1
                    if p < 1 and spec.get("media_path"):      # pictures dissolve into each other
                        scene.draw(c, t)
                        c.drawImage(last, 0, 0, skia.SamplingOptions(), skia.Paint(Alphaf=1 - t / TRANS))
                    elif p < 1:       # new scene slides up over a frozen copy of the previous one
                        c.drawImage(last, 0, -h * 0.25 * p)
                        c.save()
                        c.translate(0, h * (1 - p))
                        c.clipRect(skia.Rect.MakeWH(w, h))
                        scene.draw(c, t)
                        c.restore()
                    else:
                        scene.draw(c, t)
                    if n == frames - 1:     # kept without label and logo, which would double up in the transition
                        last = skia.Image.fromarray(arr.copy(), colorType=skia.kRGBA_8888_ColorType)
                    scene.overlay(c, t)
                    if logo:
                        draw_logo(c, logo, w, h)
                    enc.stdin.write(arr.data)
                    done += 1
                    if done % 10 == 0:
                        progress(0.3 + 0.69 * done / frame0, f"Drawing scene {i + 1} of {len(specs)}")
            finally:
                scene.close()
        for n in range(outro):
            draw_outro(c, logo, opts.get("outro_text"), w, h, n / FPS)
            c.drawImage(last, 0, 0, skia.SamplingOptions(), skia.Paint(Alphaf=max(0, 1 - n / FPS / TRANS)))
            enc.stdin.write(arr.data)
        enc.stdin.close()
        ok = enc.wait() == 0
    except BrokenPipeError:
        enc.wait()
    finally:
        if enc.poll() is None:
            enc.kill()
            enc.wait()
        reader.join(2)
        wav.unlink(missing_ok=True)
        if not ok:
            out.unlink(missing_ok=True)
    if not ok:
        raise RuntimeError("ffmpeg failed: " + b"".join(errs).decode(errors="replace")[-400:])
    progress(1.0, "Done")
