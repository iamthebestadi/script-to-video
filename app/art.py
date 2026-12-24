"""Painted scene images. Uses the Gemini API when GEMINI_API_KEY is set; prompts can also be copied by hand."""
import base64
import json
import os

import httpx

API = "https://generativelanguage.googleapis.com/v1beta/models/"
STYLES = {
    "devotional": "richly detailed Indian devotional painting, warm golden lamp light, marigold and saffron tones, "
                  "expressive faces, soft haze, epic composition",
    "cinematic": "photorealistic cinematic film still, natural golden-hour light, shallow depth of field, sharp detail",
    "storybook": "polished 3D animated film look, soft global illumination, vibrant colour, friendly characters",
}
RULES = ("Sharp focus, high detail, main subject centred in the upper two thirds, calmer area in the lower third for captions. "
         "No text, letters, logos, watermarks or borders.")


def enabled():
    return bool(os.environ.get("GEMINI_API_KEY"))


def simple_prompt(text, art, fmt):
    """Works without a key: paste into any image tool that understands the script's language."""
    return f"Create one {fmt} image, {STYLES[art]}. It illustrates this line of a narrated story: \"{text}\". {RULES}"


def _call(client, models, payload_for, timeout, retry_timeouts):
    """Tries each model in turn when one is retired (404) or overloaded (5xx)."""
    r = None
    for model in dict.fromkeys(models):
        try:
            r = client.post(API + model + ":generateContent", json=payload_for(model), timeout=timeout,
                            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]})
        except httpx.TimeoutException:
            if not retry_timeouts:      # a picture may still have been made and billed, so never ask twice
                raise RuntimeError("Gemini took too long to paint this scene. Please try again.") from None
            continue
        except httpx.TransportError as e:
            raise RuntimeError(f"Could not reach Gemini ({type(e).__name__}). Check your internet connection.") from e
        if r.status_code != 404 and r.status_code < 500:
            break
    if r is None:
        raise RuntimeError("Gemini is too busy right now. Please try again in a few minutes.")
    if r.status_code != 200:
        try:
            detail = r.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            detail = r.text[:200]
        if r.status_code == 429 and "free_tier" in detail and "limit: 0" in detail:
            raise RuntimeError("Your Gemini key is on Google's free plan, which does not include picture painting. "
                               "Turn on billing for its project in Google AI Studio, then try again.")
        raise RuntimeError(f"Gemini error {r.status_code}: {detail[:300]}")
    parts = [p for c in r.json().get("candidates", []) for p in c.get("content", {}).get("parts", [])]
    if not parts:
        raise RuntimeError("Gemini returned nothing for this scene. Reword it or upload an image.")
    return parts


def write_prompts(client, texts, art):
    """One English image prompt per scene, written with the whole story in view so characters stay consistent."""
    models = [os.environ.get("GEMINI_TEXT_MODEL", "gemini-3.8-flash"), "gemini-3.5-flash", "gemini-flash-lite-latest"]
    ask = ("You are the art director of a short narrated video. For every numbered line, write one English image prompt "
           "(40-70 words) for a single still frame. Be faithful to the story, its period, region, clothing and religion. "
           "Describe recurring characters with exactly the same face, age, hair and clothing every time, because each image "
           "is painted separately. Do not mention style or text. Return a JSON array of strings, one per line, same order.\n\n"
           + "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts)))
    parts = _call(client, models, lambda _: {"contents": [{"parts": [{"text": ask}]}],
                                             "generationConfig": {"responseMimeType": "application/json"}}, 45, True)
    try:
        out = json.loads("".join(p.get("text", "") for p in parts if not p.get("thought")))
    except ValueError:
        out = None
    if not isinstance(out, list) or len(out) != len(texts) or not all(isinstance(p, str) for p in out):
        raise RuntimeError("Gemini did not return one prompt per scene. Please try again.")
    return out


def paint(client, prompt, art, fmt):
    """Returns (image bytes, extension)."""
    models = [os.environ.get("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image"), "gemini-3.1-flash-lite-image"]

    def body(model):
        size = {} if "lite" in model or "2.5" in model else {"imageSize": "2K"}     # 1K is narrower than 1080p video
        return {"contents": [{"parts": [{"text": f"{prompt}\nStyle: {STYLES[art]}. {RULES}"}]}],
                "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": fmt, **size}}}

    for p in _call(client, models, body, 180, False):
        data = p.get("inlineData")
        if data and not p.get("thought"):
            ext = {"image/jpeg": ".jpg", "image/webp": ".webp"}.get(data.get("mimeType"), ".png")
            return base64.b64decode(data["data"]), ext
    raise RuntimeError("Gemini declined to paint this scene. Reword it or upload an image.")


def full_prompt(scene_prompt, art, fmt):
    """A Gemini-written scene description, ready to paste into any image app."""
    return f"Create one {fmt} image, {STYLES[art]}. {scene_prompt} {RULES}"


def new_client():
    return httpx.Client(timeout=180)
