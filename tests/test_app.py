import json
import subprocess
import time

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import art, hinglish, listen, planner, render, stock, voice
from app.server import app

api = TestClient(app)


def test_plan_strips_notes_and_labels():
    s = planner.plan("[Visual: city skyline] Narrator: Money grows slowly over time.\n\nSharks are far older than trees.")
    assert [x["text"] for x in s] == ["Money grows slowly over time.", "Sharks are far older than trees."]
    assert s[0]["query"] == "city skyline"


def test_every_word_is_kept_when_splitting():
    text = " ".join(f"word{i}" for i in range(75)) + "."
    s = planner.plan(text)
    assert " ".join(x["text"] for x in s) == text
    assert all(len(x["text"].split()) <= planner.MAX_WORDS for x in s)


def test_beats_follow_words():
    b = planner.pick_beats("If you invest $200 every month you could have over $400,000 soon")
    assert [(x["value"], x["word"]) for x in b] == [("$200", 3), ("$400,000", 10)]


@pytest.mark.parametrize("bad", ["", "   ", "[only a note]", "これは日本語の文章です"])
def test_bad_scripts_are_explained(bad):
    r = api.post("/api/plan", json={"script": bad})
    assert r.status_code == 400 and isinstance(r.json()["detail"], str)


def test_timings_are_ordered_and_inside_audio():
    audio, w = voice.speak("Here's the secret: compound interest. It works.")
    assert [x["w"] for x in w] == "Here's the secret: compound interest. It works.".split()
    assert all(a["e"] <= b["s"] + 1e-6 for a, b in zip(w, w[1:])) and w[-1]["e"] <= len(audio) / voice.SR + 0.01


def test_rejects_unsafe_or_missing_files():
    scene = {"text": "Hello there", "media": "../../etc/passwd"}
    assert api.post("/api/preview", json={"scene": scene}).status_code == 400
    assert api.post("/api/media", files={"file": ("x.exe", b"MZ")}).status_code == 400
    assert api.post("/api/media", files={"file": ("x.png", b"not an image")}).status_code == 400


def test_stock_picks_file_and_skips_used(tmp_path, monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "test")
    f = lambda h: {"height": h, "file_type": "video/mp4", "link": f"https://v.test/{h}"}

    def handler(req):
        if req.url.host == "v.test":
            return httpx.Response(200, content=req.url.path.encode())
        return httpx.Response(200, json={"videos": [{"id": 1, "video_files": [f(720)]},
                                                    {"id": 2, "video_files": [f(720), f(3840), f(1920)]}]})
    c = httpx.Client(transport=httpx.MockTransport(handler))
    path, vid = stock.fetch("city", "9:16", 1920, tmp_path / "a", client=c, used={1})
    assert vid == 2 and path.read_bytes() == b"/1920"


def test_full_render_with_uploads_and_music(tmp_path):
    """Script -> scenes -> uploads -> MP4, checking streams, length, loudness and transcript."""
    ff = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i"]
    subprocess.run(ff + ["testsrc2=s=640x360:d=1:r=25", str(tmp_path / "c.mp4")], check=True)
    subprocess.run(ff + ["mandelbrot=s=1200x800", "-frames:v", "1", str(tmp_path / "i.png")], check=True)
    subprocess.run(ff + ["sine=330:d=2", str(tmp_path / "m.mp3")], check=True)
    up = lambda n: api.post("/api/media", files={"file": (n, (tmp_path / n).read_bytes())}).json()["id"]
    scenes = api.post("/api/plan", json={"script": "Your brain loves a good story. About 90% of it is simple habit. "
                                                   "Rockets need a lot of fuel."}).json()["scenes"]
    assert len(scenes) == 3
    scenes[0]["media"], scenes[1]["media"] = up("i.png"), up("c.mp4")
    r = api.post("/api/render", json={"scenes": scenes, "format": "1:1", "quality": "standard", "music": up("m.mp3"),
                                      "logo": up("i.png"), "outro_text": "The End"})
    jid = r.json()["id"]
    end = time.time() + 120
    while (j := api.get(f"/api/jobs/{jid}").json())["status"] == "running" and time.time() < end:
        time.sleep(0.3)
    assert j["status"] == "done", j
    mp4 = tmp_path / "out.mp4"
    mp4.write_bytes(api.get(f"/api/jobs/{jid}/file/mp4").content)
    info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(mp4)]))
    v, a = info["streams"]
    assert (v["width"], v["height"], v["pix_fmt"]) == (1080, 1080, "yuv420p")
    assert float(v["duration"]) > render.OUTRO + 5
    assert abs(float(v["duration"]) - float(a["duration"])) < 0.1
    pcm = np.frombuffer(subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(mp4), "-f", "f32le", "-ac", "1", "-"]), np.float32)
    assert 0.02 < np.sqrt((pcm**2).mean()) and abs(pcm).max() <= 1
    srt = api.get(f"/api/jobs/{jid}/file/srt").text
    spoken = " ".join(l for l in srt.splitlines() if l and "-->" not in l and not l.isdigit())
    assert spoken == " ".join(s["text"] for s in scenes)


def test_long_words_and_other_shapes_draw():
    spec = planner.plan_scene("Pneumonoultramicroscopicsilicovolcanoconiosis is unbelievably long")
    for fmt in render.FORMATS:
        for style in render.STYLES:
            assert render.preview(spec, 0, {"style": style, "format": fmt})[:2] == b"\xff\xd8"


MARATHI = "संत ज्ञानेश्वरांचे मोठे भाऊ म्हणजे संत निवृत्तीनाथ आहेत. आजही पौष महिन्यात लाखो वारकरी तिथे जातात।"


def test_marathi_script_is_split_and_detected():
    r = api.post("/api/plan", json={"script": MARATHI}).json()
    assert r["language"] == "mr" and len(r["scenes"]) == 2
    assert planner.language("यह मेरी माँ है और मैं घर में हूँ।") == "hi"


def test_online_word_times_map_to_script_words():
    m = lambda t, o: {"text": t, "offset": o * 1e7, "duration": 1e7}
    w = voice._map_words(["Hi,", "well-known", "—", "now!"], [m("Hi", 0), m("well", 1), m("known", 2), m("now", 4)])
    assert [(x["s"], x["e"]) for x in w] == [(0, 1), (1, 3), (3, 4), (4, 5)]


def test_devanagari_is_shaped_into_conjuncts():
    from app.text import _face, hb
    buf = hb.Buffer()
    buf.add_str("ज्ञा")
    buf.guess_segment_properties()
    hb.shape(_face("Baloo2-Devanagari-800.ttf")[1], buf)
    assert len(buf.glyph_infos) < 4 and all(g.codepoint for g in buf.glyph_infos)


def test_illustrations_are_fully_decoded():
    import gc
    ims = []
    for n in list(planner.ICONS)[::60]:
        ims.append(render.icon(n, 300))
        gc.collect()
    for im in ims:
        assert (im.toarray()[150:, :, 3] > 0).any(), "bottom half missing"


def test_paint_fills_scenes_and_keeps_finished_ones(monkeypatch):
    import base64
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    png = render.preview(planner.plan_scene("Hello world"), 0, {"style": "clean", "format": "1:1"})
    calls = []

    def handler(req):
        body = json.loads(req.content)
        assert req.headers["x-goog-api-key"] == "test"
        if "responseModalities" not in body["generationConfig"]:
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '["a saint", "a river"]'}]}}]})
        assert body["generationConfig"]["imageConfig"] == {"aspectRatio": "9:16", "imageSize": "2K"}
        calls.append(body["contents"][0]["parts"][0]["text"])
        if len(calls) == 2:
            return httpx.Response(429, json={"error": {"message": "quota"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(png).decode()}}]}}]})

    monkeypatch.setattr(art, "new_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    scenes = api.post("/api/plan", json={"script": MARATHI}).json()["scenes"]
    jid = api.post("/api/paint", json={"scenes": scenes}).json()["id"]
    while (j := api.get(f"/api/jobs/{jid}").json())["status"] == "running":
        time.sleep(0.05)
    assert j["status"] == "failed" and "quota" in j["message"] and list(j["images"]) == ["0"]
    scenes[0]["media"] = j["images"]["0"]
    assert api.post("/api/preview", json={"scene": scenes[0]}).status_code == 200


def test_busy_text_models_fall_back_but_slow_pictures_are_not_repeated(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if "image" in req.url.path or len(calls) == 1:
            raise httpx.ReadTimeout("slow")
        if len(calls) == 2:
            return httpx.Response(503, json={"error": {"message": "high demand"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '["a"]'}]}}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert art.write_prompts(c, ["x"], "devotional") == ["a"] and len(calls) == 3
        calls.clear()
        with pytest.raises(RuntimeError, match="too long"):
            art.paint(c, "a", "devotional", "9:16")
        assert len(calls) == 1


def test_free_plan_refusal_is_explained(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    reply = httpx.Response(429, json={"error": {"message": "Quota exceeded: free_tier_requests, limit: 0"}})
    with httpx.Client(transport=httpx.MockTransport(lambda _: reply)) as c:
        with pytest.raises(RuntimeError, match="billing"):
            art.paint(c, "a", "devotional", "9:16")


def test_prompts_use_gemini_and_fall_back(monkeypatch):
    scenes = api.post("/api/plan", json={"script": MARATHI}).json()["scenes"]
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    r = api.post("/api/prompts", json={"scenes": scenes}).json()
    assert scenes[1]["text"] in r["prompts"][1] and r["note"] == ""
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    reply = [httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '["a saint", "a river"]'}]}}]})]
    monkeypatch.setattr(art, "new_client", lambda: httpx.Client(transport=httpx.MockTransport(lambda _: reply[0])))
    assert "a river" in api.post("/api/prompts", json={"scenes": scenes}).json()["prompts"][1]
    reply[0] = httpx.Response(429, json={"error": {"message": "slow down"}})
    r = api.post("/api/prompts", json={"scenes": scenes}).json()
    assert len(r["prompts"]) == 2 and "slow down" in r["note"]


def test_hinglish_is_respelled_word_for_word():
    from app.hinglish import is_hinglish, respell
    assert respell("is update ka, main user hoon!") == "इस update का, मैं user हूँ!"
    assert respell("kya tum ise use karte ho, use batao") == "क्या तुम इसे use करते हो, उसे बताओ"
    english = "The market is open and the bank is in the main city."
    assert respell(english) == english and not is_hinglish(english)
    assert planner.language("Aaj hum samjhenge ki ye kya kar sakti hai") == "hi"


def test_timed_headings_become_sections():
    s = planner.plan("🚀 TOP 3 UPDATES\n\n[INTRO — 0:00–0:20]\nBig news about robots today, my friends!\n"
                     "[UPDATE 1 — CLAUDE & CO — 0:20–1:25]\nThe new model writes better code than before.")
    assert [(x["text"], x["section"]) for x in s] == [
        ("Big news about robots today, my friends!", ""), ("The new model writes better code than before.", "CLAUDE & CO")]


def test_cards_draw_and_bad_ones_are_refused():
    good = {"title": "1|Claude|Sonnet", "list": "a|b", "code": "a.sv|module x;", "chip": "64-bit|CPU", "grid": "3|30|3B|30B"}
    for kind, value in good.items():
        for fmt in render.FORMATS:
            r = api.post("/api/preview", json={"format": fmt, "scene": {"text": "Hello there", "section": "S", "beats": [{"kind": kind, "value": value, "word": 0}]}})
            assert r.status_code == 200, r.text
    bad = {"text": "Hello", "beats": [{"kind": "grid", "value": "x|0", "word": 0}]}
    assert api.post("/api/preview", json={"scene": bad}).status_code == 400


def test_voice_retries_a_dropped_connection(monkeypatch):
    import edge_tts
    calls = []

    class Flaky:
        def __init__(self, *a, **k):
            calls.append(1)

        async def stream(self):
            raise OSError("dropped")
            yield

    monkeypatch.setattr(edge_tts, "Communicate", Flaky)
    monkeypatch.setattr(voice.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="could not be reached"):
        voice._speak_online("hi", "hi-IN-MadhurNeural", 1)
    assert len(calls) == 3


def heard(text, step=0.4, gap_after=()):
    out, t = [], 0.5
    for i, w in enumerate(text.split()):
        out.append({"w": w, "s": t, "e": t + step})
        t += step + (1.2 if i in gap_after else 0)
    return out


def test_recording_scenes_cover_all_of_the_audio():
    words = heard("Money grows slowly over many years. Sharks are far older than any trees. Save a little every single day", gap_after=(5,))
    s = listen.scenes(words, 12.0)
    assert " ".join(x["text"] for x in s) == " ".join(w["w"] for w in words)
    takes = [x["take"] for x in s]
    assert takes[0]["start"] == 0 and takes[-1]["end"] == 12
    assert all(a["end"] == b["start"] for a, b in zip(takes, takes[1:]))
    for t in takes:
        assert abs(t["end"] * 30 - round(t["end"] * 30)) < 0.01
        assert all(0 <= w["s"] <= w["e"] <= t["end"] - t["start"] + 0.02 for w in t["words"])


def test_recording_uses_the_wording_of_the_script():
    words = heard("Doston aaj hum open ai ke naye modal ki baat karenge. Follow kar o simbiyaks ko abhi dosto.")
    script = "[INTRO — OPENING — 0:00–0:20]\nDoston, aaj hum OpenAI ke naye model ki baat karenge.\nFollow karo Symbiux.ai ko abhi dosto."
    s = listen.scenes(words, 9.0, script)
    assert [x["text"] for x in s] == ["Doston, aaj hum OpenAI ke naye model ki baat karenge.", "Follow karo Symbiux.ai ko abhi dosto."]
    assert [w["w"] for w in s[1]["take"]["words"]] == s[1]["text"].split()
    with pytest.raises(ValueError, match="does not match"):
        listen.scenes(words, 9.0, "A completely different English story about sharks and trees.")


def test_edited_text_keeps_its_place_in_the_recording():
    w = heard("one two three four")
    assert [x["s"] for x in listen.fit("ONE too three four".split(), w)] == [x["s"] for x in w]
    f = listen.fit("one two and a half three four".split(), w)
    assert [x["w"] for x in f] == "one two and a half three four".split()
    assert all(a["e"] <= b["s"] + 1e-6 for a, b in zip(f, f[1:])) and f[-1]["e"] == w[-1]["e"]


def test_audio_upload_becomes_a_video(tmp_path):
    """Real speech recognition and a real render, from upload to finished file."""
    text = "Most people never build wealth because they wait too long. Start with two hundred dollars today."
    audio, _ = voice.speak(text)
    render._write_wav(tmp_path / "me.wav", audio, voice.SR)
    mid = api.post("/api/media", files={"file": ("me.wav", (tmp_path / "me.wav").read_bytes())}).json()["id"]

    def finish(r):
        assert r.status_code == 200, r.text
        while (j := api.get(f"/api/jobs/{r.json()['id']}").json())["status"] == "running":
            time.sleep(0.3)
        assert j["status"] == "done", j["message"]
        return j

    scenes = finish(api.post("/api/listen", json={"audio": mid}))["scenes"]
    assert "wealth" in scenes[0]["text"] and len(scenes) == 2
    job = finish(api.post("/api/render", json={"scenes": scenes, "narration": mid, "quality": "standard", "outro": False}))
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                            str(render.ASSETS.parent / f"data/output/{job['id']}.mp4")], capture_output=True, text=True)
    assert abs(float(probe.stdout) - len(audio) / voice.SR - render.TAIL) < 0.15
    assert api.post("/api/render", json={"scenes": [{"text": "Hello there"}], "narration": mid}).status_code == 400


def test_hindi_speech_is_captioned_in_english_letters():
    said = "दोस्तों OpenAI ने एक नया model launch किया है, जो आपके लिए video बना सकता है। ये एकदम आसान है."
    assert hinglish.romanise(said) == "doston OpenAI ne ek naya model launch kiya hai, jo aapke liye video bana sakta hai. ye ekdam asaan hai."
    assert hinglish.romanise("कंपनी मार्केट समस्या दिमाग १०") == "kampni market samasya dimag 10"


def test_recording_is_not_stretched_by_scene_cuts():
    rec = np.random.default_rng(1).uniform(-0.5, 0.5, listen.SR * 40).astype(np.float32)
    cuts = [0] + [listen._snap(t) for t in (3.41, 7.2333, 13.17, 21.9, 30.01)] + [40]
    specs = [{"text": "a", "take": {"start": round(a, 4), "end": round(b, 4), "words": [{"w": "a", "s": 0, "e": 1}]}}
             for a, b in zip(cuts, cuts[1:])]
    parts = [render._take(rec, specs, i)[0] for i in range(len(specs))]
    assert all(len(p) % (listen.SR // render.FPS) == 0 for p in parts)
    assert np.array_equal(np.concatenate(parts)[:-1000], rec[:-1000])
