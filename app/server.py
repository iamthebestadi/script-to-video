"""Web app: script or recording in, captioned video out. Runs locally, or behind worker/index.js online."""
import re
import subprocess
import threading
import traceback
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from . import art, cards, listen, planner, render, stock, store, voice

ROOT = Path(__file__).resolve().parent.parent
MEDIA, OUT = ROOT / "data/media", ROOT / "data/output"
for d in (MEDIA, OUT):
    d.mkdir(parents=True, exist_ok=True)
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".ogg", ".opus", ".aac", ".flac"}
MAX_UPLOAD_MB = 95 if store.enabled() else 300     # Cloudflare refuses requests over 100 MB

app = FastAPI(title="Script to Video")
jobs, jobs_lock = {}, threading.Lock()
pool = ThreadPoolExecutor(1)        # rendering already uses every core


class Beat(BaseModel):
    kind: Literal["icon", "stat", "text", "title", "list", "code", "chip", "grid"]
    value: str = Field(min_length=1, max_length=400)
    label: str = Field(default="", max_length=40)
    word: int = Field(ge=0)


class Word(BaseModel):
    w: str = Field(max_length=600)
    s: float = Field(ge=0, le=3600)
    e: float = Field(ge=0, le=3600)


class Take(BaseModel):
    """The part of an uploaded recording that belongs to a scene."""
    start: float = Field(ge=0, le=3600)
    end: float = Field(ge=0, le=3600)
    words: list[Word] = Field(min_length=1, max_length=600)


class SceneIn(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    beats: list[Beat] = Field(default=[], max_length=6)
    query: str = Field(default="", max_length=120)
    section: str = Field(default="", max_length=60)
    media: str | None = None
    take: Take | None = None


class Look(BaseModel):
    style: Literal["midnight", "vivid", "clean"] = "midnight"
    format: Literal["9:16", "1:1", "16:9"] = "9:16"
    captions: Literal["word", "phrase", "none"] = "word"
    embers: bool = True
    logo: str | None = None


class RenderIn(Look):
    scenes: list[SceneIn] = Field(min_length=1, max_length=planner.MAX_SCENES)
    voice: str = "am_michael"
    speed: float = Field(default=1.05, ge=0.7, le=1.5)
    narration: str | None = None        # an uploaded recording, used instead of the voice
    quality: Literal["standard", "high"] = "high"
    music: str | None = None
    music_volume: float = Field(default=0.18, ge=0, le=1)
    stock: bool = False
    outro: bool = True
    outro_text: str = Field(default="", max_length=60)
    title: str = Field(default="", max_length=120)
    project_id: uuid.UUID | None = None


class PreviewIn(Look):
    scene: SceneIn
    index: int = 0
    beat: int = 0


class PaintIn(BaseModel):
    scenes: list[SceneIn] = Field(min_length=1, max_length=planner.MAX_SCENES)
    only: list[int] | None = None       # scene numbers to paint; all scenes without a picture by default
    art: Literal["devotional", "cinematic", "storybook"] = "devotional"
    format: Literal["9:16", "1:1", "16:9"] = "9:16"


class PromptIn(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    art: Literal["devotional", "cinematic", "storybook"] = "devotional"
    format: Literal["9:16", "1:1", "16:9"] = "9:16"


class ListenIn(BaseModel):
    audio: str
    language: Literal["auto", "mr", "hi", "hinglish", "en"] = "auto"
    script: str = Field(default="", max_length=60000)


class ScriptIn(BaseModel):
    script: str = Field(max_length=60000)


def media_path(mid, kinds):
    path = MEDIA / (mid or "")
    if (not re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]{2,4}", mid or "") or path.suffix not in kinds
            or not (path.exists() or store.fetch(f"media/{mid}", path))):
        raise HTTPException(400, "An uploaded file is missing. Please add it again.")
    return path


def look_opts(body: Look):
    opts = body.model_dump()
    if body.logo:
        opts["logo_path"] = str(media_path(body.logo, IMAGE_EXT))
    return opts


def to_spec(s: SceneIn):
    spec = s.model_dump()
    spec["text"] = " ".join(s.text.split())
    if not re.search(r"\w", spec["text"]):
        raise HTTPException(400, "A scene has no words in it.")
    for b in spec["beats"]:
        if b["kind"] == "icon" and b["value"] not in planner.ICONS:
            raise HTTPException(400, f"Unknown illustration: {b['value']}")
        if b["kind"] in cards.KINDS and not cards.valid(b["kind"], b["value"]):
            raise HTTPException(400, f"That {b['kind']} card is not filled in correctly.")
    spec["beats"] = sorted(spec["beats"], key=lambda b: b["word"]) or planner.pick_beats(spec["text"])
    if s.media:
        spec["media_path"] = str(media_path(s.media, IMAGE_EXT | render.VIDEO_EXT))
    return spec


@app.get("/api/config")
def config():
    return {"voices": voice.VOICE_NAMES, "stock": stock.enabled(), "art": art.enabled()}


@app.post("/api/plan")
def make_plan(body: ScriptIn):
    try:
        return {"scenes": planner.plan(body.script), "language": planner.language(body.script)}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/scene")
def replan(body: SceneIn):
    return {**planner.plan_scene(body.text), "media": body.media, "section": body.section,
            "take": body.take and body.take.model_dump()}


@app.get("/api/icons")
def icons(q: str = ""):
    return planner.search_icons(q)


@app.get("/api/icon/{name}.svg")
def icon_svg(name: str):
    if name not in planner.ICONS:
        raise HTTPException(404)
    with zipfile.ZipFile(planner.ASSETS / "icons.zip") as z:
        return Response(z.read(name + ".svg"), media_type="image/svg+xml", headers={"Cache-Control": "max-age=86400"})


@app.post("/api/media")
def upload(file: UploadFile):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in IMAGE_EXT | render.VIDEO_EXT | AUDIO_EXT:
        raise HTTPException(400, "Unsupported file. Use JPG, PNG, WebP, MP4, MOV, WebM, MKV, MP3, WAV, M4A, AAC, FLAC, OPUS or OGG.")
    mid = uuid.uuid4().hex + ext
    path, size = MEDIA / mid, 0
    with open(path, "wb") as out:
        while chunk := file.file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_MB << 20:
                break
            out.write(chunk)
    problem = f"That file is over {MAX_UPLOAD_MB} MB." if size > MAX_UPLOAD_MB << 20 else None
    if not problem and ext in IMAGE_EXT and render.decode(path.read_bytes()) is None:
        problem = "That image could not be read."
    if problem:
        path.unlink()
        raise HTTPException(400, problem)
    store.put(f"media/{mid}", path)
    return {"id": mid}


@app.post("/api/preview")
def preview(body: PreviewIn):
    try:
        jpg = render.preview(to_spec(body.scene), body.index, look_opts(body), body.beat)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e)) from e
    return Response(jpg, media_type="image/jpeg")


def _keep(base, opts):
    """Move a finished video to permanent storage and add it to the user's list."""
    mp4 = base.with_suffix(".mp4")
    seconds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(mp4)],
                             capture_output=True, text=True, check=True).stdout
    row = {"id": str(uuid.UUID(base.name)), "project_id": opts["project_id"] and str(opts["project_id"]), "format": opts["format"],
           "title": opts["title"].strip() or "Untitled", "seconds": round(float(seconds), 2), "bytes": mp4.stat().st_size}
    for path in (mp4, base.with_suffix(".srt"), base.with_suffix(".txt")):
        store.put(f"output/{path.name}", path)
    store.add_video(opts["token"], row)
    for path in (mp4, base.with_suffix(".srt"), base.with_suffix(".txt")):
        path.unlink()


def _run(job, specs, opts):
    base = OUT / job["id"]
    try:
        if opts["stock"]:
            used = set()
            for i, s in enumerate(specs):
                if s.get("media_path") or not s["query"] or job["cancel"]:
                    continue
                job["message"] = f"Finding footage {i + 1} of {len(specs)}"
                hit = stock.fetch(s["query"], opts["format"], render.FORMATS[opts["format"]][1],
                                  MEDIA / uuid.uuid4().hex, used=used)
                if hit:
                    s["media_path"] = str(hit[0])
                    used.add(hit[1])

        def progress(p, msg):
            job.update(progress=round(p, 3), message=msg)

        render.render(specs, opts, base.with_suffix(".mp4"), progress, lambda: job["cancel"])
        if store.enabled() and not job["cancel"]:
            job["message"] = "Saving"
            _keep(base, opts)
        job["status"] = "cancelled" if job["cancel"] else "done"
    except Exception as e:      # reported to the user through the job status
        traceback.print_exc()
        job.update(status="failed", message=str(e) or type(e).__name__)


@app.post("/api/render")
def start(body: RenderIn, x_user_token: str = Header(default="")):
    if body.voice not in voice.VOICE_NAMES:
        raise HTTPException(400, "Unknown voice.")
    if body.stock and not stock.enabled():
        raise HTTPException(400, "Stock footage needs PEXELS_API_KEY to be set.")
    specs = [to_spec(s) for s in body.scenes]
    opts = {**look_opts(body), "token": x_user_token}
    if body.narration:
        opts["narration_path"] = str(media_path(body.narration, AUDIO_EXT | render.VIDEO_EXT))
        if any(not s.take or s.take.end <= s.take.start for s in body.scenes):
            raise HTTPException(400, "These scenes do not belong to the recording. Create the scenes again.")
    if body.music:
        opts["music_path"] = str(media_path(body.music, AUDIO_EXT))
    return _submit(_run, specs, opts)


def _listen(job, body, path):
    def progress(p, msg):
        job.update(progress=round(p, 3), message=msg)

    try:
        language = body.language
        if body.script.strip():     # a pasted script already shows the language and spelling to expect
            found = planner.language(body.script)
            language = "hinglish" if found == "hi" and not re.search(r"[\u0900-\u097F]", body.script) else found
        words, seconds = listen.transcribe(path, language, progress, lambda: job["cancel"])
        if not job["cancel"]:
            job["scenes"] = listen.scenes(words, seconds, body.script)
        job["status"] = "cancelled" if job["cancel"] else "done"
    except Exception as e:      # reported to the user through the job status
        traceback.print_exc()
        job.update(status="failed", message=str(e) or type(e).__name__)


@app.post("/api/listen")
def hear(body: ListenIn):
    """Uploaded recording -> scenes with word timings, as a job."""
    return _submit(_listen, body, media_path(body.audio, AUDIO_EXT | render.VIDEO_EXT))


def _submit(fn, *args):
    job = {"id": uuid.uuid4().hex, "status": "running", "progress": 0, "message": "Waiting to start", "cancel": False}
    with jobs_lock:
        jobs[job["id"]] = job
    pool.submit(fn, job, *args)
    return {"id": job["id"]}


@app.post("/api/prompt")
def prompt(body: PromptIn):
    return {"prompt": art.simple_prompt(body.text, body.art, body.format)}


@app.post("/api/prompts")
def prompts(body: PaintIn):
    """Prompts for every scene. Written by Gemini when a key is set (free plan is enough), otherwise simple ones."""
    texts, note = [s.text for s in body.scenes], ""
    if art.enabled():
        try:
            with art.new_client() as client:
                written = art.write_prompts(client, texts, body.art)
            return {"prompts": [art.full_prompt(p, body.art, body.format) for p in written], "note": ""}
        except RuntimeError as e:
            note = f"Simple prompts are shown instead. {e}"
    return {"prompts": [art.simple_prompt(t, body.art, body.format) for t in texts], "note": note}


def _paint(job, body, todo):
    job["images"] = {}
    try:
        with art.new_client() as client:
            job["message"] = "Writing scene descriptions"
            prompts = art.write_prompts(client, [s.text for s in body.scenes], body.art)
            for n, i in enumerate(todo):
                if job["cancel"]:
                    break
                job.update(progress=round((n + 0.5) / (len(todo) + 0.5), 3), message=f"Painting scene {i + 1}")
                data, ext = art.paint(client, prompts[i], body.art, body.format)
                if render.decode(data) is None:
                    raise RuntimeError("Gemini returned an image that could not be read.")
                mid = uuid.uuid4().hex + ext
                (MEDIA / mid).write_bytes(data)
                store.put(f"media/{mid}", MEDIA / mid)
                job["images"] = {**job["images"], i: mid}     # finished images are kept even if a later one fails
        job["status"] = "cancelled" if job["cancel"] else "done"
    except Exception as e:      # reported to the user through the job status
        traceback.print_exc()
        job.update(status="failed", message=str(e) or type(e).__name__)


@app.post("/api/paint")
def paint(body: PaintIn):
    if not art.enabled():
        raise HTTPException(400, "Painting scenes needs GEMINI_API_KEY to be set.")
    todo = body.only if body.only is not None else [i for i, s in enumerate(body.scenes) if not s.media]
    if not todo or any(not 0 <= i < len(body.scenes) for i in todo):
        raise HTTPException(400, "Every scene already has a picture.")
    return _submit(_paint, body, todo)


@app.get("/api/busy")
def busy():
    return {"busy": any(j["status"] == "running" for j in list(jobs.values()))}


@app.get("/api/jobs/{jid}")
def status(jid: str):
    if jid not in jobs:
        raise HTTPException(404, "That render no longer exists. The app may have restarted.")
    return jobs[jid]


@app.post("/api/jobs/{jid}/cancel")
def cancel(jid: str):
    status(jid)["cancel"] = True
    return {"ok": True}


@app.get("/api/jobs/{jid}/file/{kind}")
def result(jid: str, kind: Literal["mp4", "srt", "txt"], download: bool = False):
    if not re.fullmatch(r"[0-9a-f]{32}", jid) or not (OUT / f"{jid}.{kind}").exists():
        raise HTTPException(404)
    return FileResponse(OUT / f"{jid}.{kind}", filename=f"video.{kind}" if download else None)


@app.get("/")
def index():
    return FileResponse(ROOT / "static/index.html")
