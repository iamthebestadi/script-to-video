# Script to Video

Paste a script or upload your own recording; get a narrated 1080p video with word-by-word captions, matching visuals, an `.srt` and a transcript.

## Run

Needs Python 3.11+ and ffmpeg. On Linux also `libegl1 libgl1`.

    python -m venv .venv
    .venv/bin/pip install -r app/requirements.txt      # Windows: .venv\Scripts\pip
    .venv/bin/python setup_models.py               # once, about 2 GB
    .venv/bin/python -m uvicorn app.server:app --port 8000

Open http://localhost:8000. This local version has no login, so do not expose it to the internet. For that, see *Online version*.

## Run free in GitHub Codespaces

On the repository page: *Code*, *Codespaces*, *Create codespace on main*. The first start installs everything and downloads about 2 GB; then the app opens in a new tab (or open port 8000 under *Ports*). Keep that port **private**, because this version has no login.

- Personal GitHub accounts get 120 free core-hours a month: about 30 hours on the 4-core machine used here. Stop the codespace when you finish.
- Download your videos. GitHub deletes a codespace that has not been used for a while, with everything in it.

## Script notes

- `[brackets]` are not spoken. The last note on a line becomes the stock-footage search.
- `Narrator:` / `VO:` labels are removed.
- Marathi, Hindi, Hinglish (Hindi in Roman letters) and English. The matching voice is chosen for you. Hinglish pronunciation uses the word list in `app/hinglish.py`; add any word it says wrongly.
- Headings with times, such as `[UPDATE 1 — TOPIC — 0:20–1:25]`, are not spoken. The topic shows as a label at the top.
- Marathi and Hindi voices use Microsoft Edge's unofficial online service: the text is sent to Microsoft, and it can change or stop. Check Microsoft's terms before commercial use. English runs offline.

## Your own audio

Press *Use my audio* and add a recording or video (up to 15 minutes), then *Create scenes*. The words are recognised on your own machine with Whisper, and your recording becomes the sound of the video.

- For exact captions, paste the script too. Without it, check names and brand words in the scenes before making the video; Marathi needs the most checking.
- Choose *Hindi, English letters* for Hinglish captions.

## Online version

Private, for one person. `worker/index.js` (Cloudflare Worker) handles sign-in, projects and files; `Dockerfile` runs this app in a Cloudflare Container that sleeps after 10 idle minutes; Supabase holds the login and the database; R2 holds the files. Uploads are limited to 95 MB.

1. Supabase: apply `supabase/migrations`, create your user under Authentication, and turn off new sign-ups.
2. Cloudflare: Workers Paid plan, and an R2 bucket named `script-to-video`.
3. Put the Supabase URL and publishable key in `wrangler.jsonc` under `vars`.
4. `npm ci`, then `npx wrangler deploy` (needs Docker), or connect the repository to Workers Builds.
5. `npx wrangler secret put ALLOWED_EMAIL` with your sign-in email. Nobody can sign in until it is set. `GEMINI_API_KEY` and `PEXELS_API_KEY` are optional secrets.

## Pictures

- **Free:** press *Get picture prompts*, paint them in any AI image app, then *Upload pictures in scene order* (name them 1, 2, 3...).
  With a free-plan `GEMINI_API_KEY` set, Gemini writes better prompts that keep characters consistent (your script is sent to Google).
- **One click (needs Gemini billing):** set `GEMINI_API_KEY` before starting and *Paint all scenes with AI* appears. Google charges per image. Models can be changed with `GEMINI_IMAGE_MODEL` and `GEMINI_TEXT_MODEL`.

## Stock footage (optional)

Set `PEXELS_API_KEY` before starting and a "Use stock footage" option appears.

## Credits

Voice: Kokoro (Apache 2.0). Speech recognition: Whisper large-v3-turbo (MIT). Illustrations: Microsoft Fluent Emoji (MIT). Fonts: Montserrat, Baloo 2, JetBrains Mono (OFL).
