"""Turns a raw script into scenes, and picks the visuals ("beats") for each scene."""
import json
import math
import re
from collections import defaultdict
from pathlib import Path

from .hinglish import is_hindi_word, is_hinglish

ASSETS = Path(__file__).resolve().parent.parent / "assets"
ICONS = json.loads((ASSETS / "icons.json").read_text(encoding="utf-8"))
MAX_WORDS = 18      # longer sentences are split at a clause boundary
MAX_BEATS = 3       # visuals per scene
MAX_SCENES = 200

STOP = set("""a an the and or but so if then than that this these those there here it its is are was were be been being
am do does did done doing have has had having will would can could should may might must shall not no nor of in on at by
for from to into onto with without about above below over under again further just very really too also only even still
i you he she we they me him her us them my your his our their mine yours what which who whom whose when where why how
all any both each few more most other some such own same as up down out off let lets get gets got getting make makes made
making thing things way ways one two lot much many every everyone someone something anything nothing go goes going went
come comes came take takes took put say says said like know want need use used using actually because while until after
before during between through ever never always often sometimes maybe look looks new old good big small little right left
back first last next day days start starts keep keeps give gives try tries part kind sure yes ok okay now today don't
can't won't isn't aren't didn't doesn't it's you're they're we're i'm that's there's what's people person hard long high
low turn turns show shows tell tells mean means feel feels think thinks different real same enough almost around called call zero three four five six seven eight nine ten
first second third hundred thousand million billion ago perfect older younger across""".split())

# Hand-picked matches for words common in short-form scripts; checked before keyword search.
CURATED = {k: icon for icon, words in {
    "money-bag": "money wealth wealthy rich cash income salary fortune", "dollar-banknote": "dollar dollars pay paid paying",
    "credit-card": "credit debt spend spending card", "bank": "bank banks banking finance financial",
    "chart-increasing": "grow grows growing growth increase increases rise rises rising profit invest investing investment stocks stock compound compounding interest",
    "chart-decreasing": "decrease fall falls falling drop drops lose losing loss losses crash crashed inflation decline",
    "bar-chart": "data statistics market markets results", "coin": "coin coins save saving savings cent bitcoin crypto",
    "shopping-cart": "buy buying shop shopping customers customer sell selling sales", "hourglass-not-done": "time wait waiting patience slowly slow years year",
    "alarm-clock": "morning wake early minutes minute hour hours alarm late", "calendar": "week weeks month months date schedule daily",
    "brain": "brain mind memory learn learning smart intelligence psychology focus thinking", "light-bulb": "idea ideas tip secret trick solution",
    "books": "book books study studying read reading knowledge education", "robot": "ai robot robots automation artificial",
    "laptop": "computer laptop website software online code coding internet", "mobile-phone": "phone phones app apps mobile scrolling scroll",
    "rocket": "launch rocket fast faster startup boost scale", "trophy": "win winning winner success successful champion best",
    "bullseye": "goal goals target aim", "warning": "warning danger dangerous careful risk risky mistake mistakes",
    "cross-mark": "wrong stop bad false fail failed failing failure", "check-mark-button": "correct true simple easy works done",
    "fire": "fire hot burn viral motivation", "high-voltage": "energy power powerful electric electricity",
    "red-heart": "love heart loved", "flexed-biceps": "strong strength muscle muscles workout exercise gym discipline habit habits",
    "sleeping-face": "sleep sleeping tired rest", "droplet": "water drink drinking hydrate", "green-salad": "food eat eating diet healthy health",
    "globe-showing-europe-africa": "world earth global planet countries country", "house": "home house rent mortgage",
    "office-building": "company companies business office corporate boss job work working", "handshake": "deal partner trust agreement team together",
    "locked": "secure security privacy private lock password", "key": "key unlock", "eyes": "see watch watching notice hidden",
    "magnifying-glass-tilted-left": "search find discover research found", "sun": "sun sunlight sunny", "seedling": "plant seed seeds begin beginning",
    "deciduous-tree": "tree trees nature forest", "exploding-head": "shocking shocked unbelievable crazy insane mindblowing",
    "thinking-face": "question questions wonder wondering", "crown": "king queen leader powerful", "gem-stone": "valuable value luxury diamond",
    "movie-camera": "video videos film movie youtube shorts", "bell": "subscribe follow notification", "microbe": "virus bacteria disease",
    "envelope": "email emails mail message", "hot-beverage": "coffee tea caffeine", "airplane": "travel fly flight flying",
}.items() for k in words.split()}

NUM = re.compile(r"^([$€£₹]?)(\d[\d,]*(?:\.\d+)?)(%|x|k|m|b|bn|cr)?$", re.I)
UNITS = {"million", "billion", "trillion", "thousand", "percent", "crore", "lakh"}


def _stem(w):
    for suf, cut in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("es", ""), ("ed", ""), ("s", "")):
        if w.endswith(suf) and not w.endswith("ss") and len(w) - len(suf) >= 3:
            return w[: -len(suf)] + cut
    return w


def _build_index():
    idx = defaultdict(dict)
    for name, meta in ICONS.items():
        parts = [p for p in name.split("-") if p not in STOP]
        for p in parts:
            idx[_stem(p)][name] = max(idx[_stem(p)].get(name, 0), 3 / len(parts))
        for k in meta["k"]:
            if " " not in k:
                s = _stem(k)
                idx[s][name] = max(idx[s].get(name, 0), 1.0)
    return idx


INDEX = _build_index()


def clean(word):
    return re.sub(r"^[^\w$€£₹]+|[^\w%\u0900-\u0963]+$", "", word.replace("’", "'")).lower()


def find_icon(word):
    """Best illustration for a single word, or None when nothing is a confident match."""
    w = clean(word)
    if len(w) < 3 or w in STOP or is_hindi_word(w):
        return None
    keys = [w, _stem(w)] + ([w[:-2]] if w.endswith("es") else [])
    for key in keys:
        if key in CURATED:
            return CURATED[key]
    hits = next((INDEX[k] for k in keys if k in INDEX), None)
    if not hits:
        return None
    name, score = max(hits.items(), key=lambda kv: (kv[1], ICONS[kv[0]]["g"] != "People & Body", -len(kv[0])))
    # A weak keyword-only hit shared by many icons is noise, not a match.
    return name if score / math.sqrt(len(hits)) >= 0.5 else None


def search_icons(q, limit=60):
    terms = [t for t in re.findall(r"[a-z0-9]+", q.lower())]
    if not terms:
        return []
    out = []
    for name, meta in ICONS.items():
        hay = name.replace("-", " ") + " " + " ".join(meta["k"])
        if all(t in hay for t in terms):
            out.append((-sum(t in name for t in terms), len(name), name))
    return [n for *_, n in sorted(out)[:limit]]


def pick_beats(text):
    """Visuals for a scene, each tied to the index of the word it should appear on."""
    words = text.split()
    beats = []
    for i, raw in enumerate(words):
        w = clean(raw)
        m = NUM.match(w)
        if m:
            unit = clean(words[i + 1]) if i + 1 < len(words) and not re.search(r"[.,!?;:]$", raw) else ""
            value = w.upper() if m[3] and m[3] != "x" else w
            if unit in UNITS:
                value += "%" if unit == "percent" else " " + unit
            # Bare small numbers ("30 years") are not worth a card; money, rates and big numbers are.
            if m[1] or m[3] or unit in UNITS or len(m[2].replace(",", "")) >= 3:
                beats.append({"kind": "stat", "value": value, "word": i})
            continue
        icon = find_icon(raw)
        if icon and all(b["value"] != icon for b in beats):
            beats.append({"kind": "icon", "value": icon, "word": i})
    # Give every visual time to register; numbers win over icons when they collide.
    spaced = []
    for b in beats:
        if spaced and b["word"] - spaced[-1]["word"] < 3:
            if b["kind"] == "stat" and spaced[-1]["kind"] != "stat":
                spaced[-1] = b
            continue
        spaced.append(b)
    if not spaced:
        content = [clean(w) for w in words if clean(w) not in STOP and not is_hindi_word(clean(w))] or [clean(w) for w in words]
        spaced = [{"kind": "text", "value": max(content, key=len, default="").upper(), "word": 0}]
    return spaced[:MAX_BEATS]


def stock_query(text):
    content = [clean(w) for w in text.split()]
    content = [w for w in content if w and w not in STOP and not NUM.match(w)]
    return " ".join(sorted(dict.fromkeys(content), key=len, reverse=True)[:3])


def language(text):
    """mr, hi or en. Marathi and Hindi share a script, so tell them apart by letters and common words."""
    if not re.search(r"[\u0900-\u097F]", text):
        return "hi" if is_hinglish(text) else "en"
    words = re.findall(r"[\u0900-\u0963]+", text)
    mr = sum(w in {"आहे", "आहेत", "आणि", "होते", "होता", "होती", "नाही", "म्हणून", "पण", "त्यांनी", "मध्ये", "केली", "केले"}
             or "ळ" in w or w.endswith(("च्या", "ांचे", "ांनी", "ाला")) for w in words)
    hi = sum(w in {"है", "हैं", "और", "था", "थे", "थी", "नहीं", "में", "का", "की", "के", "को", "से", "ने", "लेकिन", "पर"} for w in words)
    return "hi" if hi > mr else "mr"


def _split_long(sentence):
    words = sentence.split()
    if len(words) <= MAX_WORDS:
        return [sentence]
    mid = len(words) / 2
    cuts = [i + 1 for i, w in enumerate(words[:-1]) if re.search(r"[,;:—–]$", w)]
    cuts += [i for i, w in enumerate(words) if clean(w) in {"and", "but", "because", "so", "lekin", "balki", "jahan", "which", "while", "then",
                                                                 "आणि", "पण", "म्हणून", "कारण", "और", "लेकिन", "क्योंकि"}]
    cuts = [c for c in cuts if 4 <= c <= len(words) - 4]
    cut = min(cuts, key=lambda c: abs(c - mid)) if cuts else round(mid)
    return _split_long(" ".join(words[:cut])) + _split_long(" ".join(words[cut:]))


def plan_scene(text, query=None):
    text = " ".join(text.split())
    return {"text": text, "beats": pick_beats(text), "query": query or stock_query(text), "media": None, "section": ""}


def plan(script):
    """Script -> scenes. [bracketed] notes are not spoken; they become the stock-search hint."""
    script = script.replace("\r", "").replace("“", '"').replace("”", '"').replace("’", "'").strip()
    if not script:
        raise ValueError("The script is empty.")
    foreign = [c for c in script if c.isalpha() and ord(c) > 0x24F and not 0x900 <= ord(c) <= 0x97F]
    if len(foreign) > 5:
        raise ValueError("Scripts can be in Marathi, Hindi or English.")
    scenes, hint, section = [], None, ""
    for line in script.split("\n"):
        head = re.fullmatch(r"\s*\[(.*\d:\d\d.*)\]\s*", line)     # "[UPDATE 1 - TOPIC - 0:20-1:25]" names a section
        if head:
            parts = [p.strip() for p in re.split(r"\s+[—–-]\s+", head[1]) if not re.fullmatch(r"[\d:\s—–-]+", p.strip())]
            section = parts[-1] if len(parts) > 1 else ""
            continue
        words = re.findall(r"[^\W\d_]+", line)
        if not scenes and len(words) > 1 and line.isupper() and not re.search(r"[.!?]\s*$", line):
            continue        # an all-caps heading above the script is not narration
        notes = re.findall(r"\[([^\]]+)\]", line)
        if notes:
            hint = re.sub(r"^(visual|scene|show|b-?roll)\s*\d*\s*[:\-]?\s*", "", notes[-1], flags=re.I).strip() or None
        line = re.sub(r"\[[^\]]*\]|^\s*#+\s*|[*_`]{1,3}", "", line)
        line = re.sub(r"^\s*(narrator|voice ?over|vo|host|speaker)\s*\d*\s*:\s*", "", line, flags=re.I).strip()
        if not re.search(r"\w", line):
            continue
        for sentence in re.split(r"(?<=[.!?…।॥])[\"']?\s+(?=[\"'A-Z0-9$€£₹\u0900-\u097F])", line):
            for part in _split_long(sentence.strip()):
                if scenes and len(part.split()) + len(scenes[-1]["text"].split()) <= 6 and not hint and scenes[-1]["section"] == section:
                    scenes[-1] = plan_scene(scenes[-1]["text"] + " " + part, None)
                else:
                    scenes.append(plan_scene(part, hint))
                scenes[-1]["section"] = section
                hint = None
    if not scenes:
        raise ValueError("No spoken text found in the script.")
    if len(scenes) > MAX_SCENES:
        raise ValueError(f"That script makes {len(scenes)} scenes; the limit is {MAX_SCENES}. Split it into parts.")
    return scenes
