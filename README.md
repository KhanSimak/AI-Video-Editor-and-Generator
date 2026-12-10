# ClipForge — AI Video Generation & Editing Studio

One engine, four industry presets (Real estate · E-commerce · Social media · Marketing), swappable AI providers,
and a free FFmpeg "Standard mode" that needs no AI at all. Pick a style, describe the video, press **Make my video**
(one click: script, clips and timeline), then refine it by typing ("make the intro shorter") with Undo/Redo.
Prefer control? **Edit scenes first** opens the storyboard editor.

**The frontend exists.** It is a plain HTML/CSS/JavaScript editor served by the backend at `/editor/` (no build step,
no Node). It is *not* Next.js/React; it edits the same Timeline JSON the engine renders, so a React/Next.js shell can
replace it later without touching the backend.

**You need no API key to test everything below.** Mock AI + FFmpeg run free. Real AI video with no card: a free Hugging Face token (section 5d).

## Contents
1. [Quickstart (Windows PowerShell)](#1-quickstart-windows-powershell)
2. [What the `.env` file should contain](#2-what-the-env-file-should-contain)
3. [Manual test guide, step by step](#3-manual-test-guide-step-by-step)
4. [Testing the API directly](#4-testing-the-api-directly)
5. [Testing with real AI (optional, costs money)](#5-testing-with-real-ai-optional-costs-money) (5b Kling, 5c full pass, 5d free video, no card)
6. [Docker and hosted demo](#6-docker-and-hosted-demo)
7. [Troubleshooting](#7-troubleshooting)
8. [Architecture](#8-architecture)
9. [Status, roadmap, honest limits](#9-status-roadmap-honest-limits)

## 1. Quickstart (Windows PowerShell)

Needs Python 3.11+ and FFmpeg 5+ (with libx264 and libass) on PATH.

```powershell
python --version          # 3.11 or newer
ffmpeg -version           # 5 or newer;  ffprobe -version must work too
cd clipforge\backend
python -m venv ..\.venv   # skip if you already have one
..\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env    # optional: with nothing uncommented it runs free on mock AI
python -m pytest -q       # automated tests, ~1-2 min (browser tests skip if Playwright is not installed)
python scripts\seed_demo.py   # fills the library with 6 room photos, a logo, a video clip and music
python -m app.serve       # then open http://127.0.0.1:8000/editor/
```

Stop the server with Ctrl+C. Linux/macOS: same commands, `source ../.venv/bin/activate` and `cp` instead of `copy`.
`python -m app.serve` uses FastAPI if installed (it is in requirements.txt), otherwise a built-in standard-library server
with identical routes. Seed **before** starting the server (or stop it first), because SQLite allows one writer.
Optional browser tests: `pip install playwright` then `python -m playwright install chromium`.

## 2. What the `.env` file should contain

File location: `backend\.env` (copy of `backend\.env.example`). Real environment variables override it. Never commit it.
Lines starting with `#` are ignored. **For testing, it can be empty.** Pick a profile:

| Profile | Lines to put in `.env` | Cost |
|---|---|---|
| 1. Free local (default) | *(nothing)* | $0 |
| 2. Real scripts, mock video | `GEMINI_API_KEY=your-key` `CLIPFORGE_LLM=gemini` | cents |
| 3. Real AI video too | add `CLIPFORGE_PROVIDER=gemini` | real money per second of video |
| 3b. Real AI video with Kling instead | `KLING_API_KEY=your-key` `CLIPFORGE_PROVIDER=kling` (text scripts still use Gemini or the free mock writer) | about $0.21 per 5 s clip at 720p (Kling's price list) |
| 3d. Real AI video, free, NO card | `HF_TOKEN=hf_xxx` `CLIPFORGE_PROVIDER=hfspace` (section 5d) | $0; about 5 free GPU minutes a day |
| 3c. Real AI video on a provider free quota (needs a card to activate) | `ARK_API_KEY=your-key` `CLIPFORGE_PROVIDER=seedance`, or `BIGMODEL_API_KEY=your-key` `CLIPFORGE_PROVIDER=cogvideo` (section 5d) | $0 inside the provider's free quota |
| 4. Hosted demo | `CLIPFORGE_BASIC_AUTH=demo:password` `CLIPFORGE_DAILY_AI_BUDGET_USD=2` plus profile 1 or 2 | capped |

Get the key at https://aistudio.google.com (Google AI Studio). One key serves both scripts and video.

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | unset | Google AI key; needed only for `gemini` LLM/provider |
| `CLIPFORGE_LLM` | `mock` | Script writer and AI-command planner: `mock` or `gemini` |
| `CLIPFORGE_LLM_MODEL` | `gemini-3.5-flash-lite` | Text model name (unverified default; override if rejected) |
| `CLIPFORGE_PROVIDER` | `mock` | AI video provider: `mock`, `gemini`, `kling`, `hfspace` (free), `seedance` or `cogvideo` |
| `KLING_API_KEY` | unset | Kling API key (Bearer token); needed only for `kling` video |
| `CLIPFORGE_KLING_MODEL` | `kling-2.6` | Kling model path name (unverified for other models) |
| `CLIPFORGE_KLING_RESOLUTION` | `720p` | `720p` or `1080p` |
| `CLIPFORGE_KLING_USD_PER_SEC` | `0.042` | Price used for the cost *estimate* (Kling 2.6, 720p, no audio) |
| `CLIPFORGE_KLING_BASE_URL` | `https://api-singapore.klingai.com` | Kling API host |
| `HF_TOKEN` | unset | Free Hugging Face token; needed only for `hfspace` video |
| `CLIPFORGE_HF_SPACE` | `Lightricks/LTX-2-3` | Space id (`owner/name`) or a full Gradio URL such as your own Colab link |
| `CLIPFORGE_HF_API_NAME` | auto | Endpoint name if auto-detect picks the wrong one (see `smoke_hfspace.py --info`) |
| `CLIPFORGE_HF_EXTRA` | unset | JSON of fixed Space inputs, e.g. `{"duration": 5}` |
| `ARK_API_KEY` | unset | BytePlus ModelArk key; needed only for `seedance` video |
| `CLIPFORGE_SEEDANCE_MODEL` | `seedance-1-0-pro-250528` | Seedance model id (the one the free quota is listed for) |
| `CLIPFORGE_SEEDANCE_RESOLUTION` | `720p` | `480p`, `720p` or `1080p` (higher burns the free quota faster) |
| `CLIPFORGE_SEEDANCE_USD_PER_SEC` | `0` | Cost *estimate*; leave 0 inside the free quota, set a price once you pay |
| `CLIPFORGE_SEEDANCE_WATERMARK` | `false` | `true` to keep the provider watermark |
| `CLIPFORGE_SEEDANCE_BASE_URL` | `https://ark.ap-southeast.bytepluses.com/api/v3` | BytePlus API host |
| `BIGMODEL_API_KEY` | unset | Zhipu BigModel key; needed only for `cogvideo` video |
| `CLIPFORGE_COGVIDEO_MODEL` | `cogvideox-flash` | The free Zhipu video model |
| `CLIPFORGE_COGVIDEO_QUALITY` | `speed` | `speed` or `quality` |
| `CLIPFORGE_COGVIDEO_USD_PER_SEC` | `0` | Cost *estimate* (the flash model is free) |
| `CLIPFORGE_COGVIDEO_BASE_URL` | `https://open.bigmodel.cn/api` | BigModel API host |
| `CLIPFORGE_GEMINI_MODEL` | built-in | Video model override |
| `CLIPFORGE_GEMINI_RESOLUTION` | built-in | Video resolution override |
| `CLIPFORGE_GEMINI_USD_PER_SEC` | `0.10` | Price used for the cost *estimate* (unverified) |
| `CLIPFORGE_DB` | `clipforge.db` | SQLite file (Docker: `/data/clipforge.db`) |
| `CLIPFORGE_STORAGE` | `storage` | Folder for uploads and renders (Docker: `/data/storage`) |
| `CLIPFORGE_HOST` | `127.0.0.1` | `0.0.0.0` to allow other machines (Docker sets it) |
| `CLIPFORGE_PORT` | `8000` | Port |
| `CLIPFORGE_SERVER` | `auto` | `auto`, `fastapi` or `devserver` |
| `CLIPFORGE_BASIC_AUTH` | unset | `user:password` shared login for a public demo (`/health` stays open) |
| `CLIPFORGE_DAILY_AI_BUDGET_USD` | unset (no cap) | AI generation is refused with HTTP 402 once today's (UTC) spend + the request estimate would exceed it |
| `CLIPFORGE_CORS_ORIGINS` | unset | Allowed browser origins when the frontend is hosted on another domain (comma-separated, or `*`) |
| `CLIPFORGE_ENV_FILE` | unset | Use a different `.env` path |

## 3. Manual test guide, step by step

Start the server (`python -m app.serve`) after seeding. Each step says what you should see. If something differs, see section 7.

**A. Health.** Open `http://127.0.0.1:8000/health`. Expect `"status": "ok"`, empty `problems`, ffmpeg version,
`video_provider` and `script_writer` both `mock`, `gemini_key_set: false`. `degraded` lists exactly what is missing (e.g. libass).

**B. Library and upload.** Open `/editor/`. The left Library shows 9 seeded items (6 photos, logo, video, audio). Click
**Upload** (or drag files) and add one of your own JPG/PNG: it appears with a thumbnail. Upload a `.txt` renamed to `.png`:
it must be rejected with a clear message.

**C. Build a timeline by hand.** Click **+ Clip** on 4 photos and the video. The timeline shows blue (photo) and teal (video)
blocks. Click a block: the right Inspector shows length, motion (zoom/pan), fit, transition. Change length, motion and
transition. Drag blocks to reorder. Top bar: change Aspect (16:9, 9:16, 1:1), Quality, FPS.

**D. Titles and captions.** **+ Title** and **+ Caption** add orange/pink bars. Drag to retime, drag the right edge to resize,
edit the text, size and position in the Inspector.

**E. Music and logo.** In the Inspector (nothing selected) choose `soft-music.wav` and set volume; choose `logo.png`, a corner and width.

**C2. Playhead, split, trim (new).** Click the ruler: a red playhead moves there. Put it inside a photo clip and press **✂ Split** (or key `S`): the clip becomes two that sum to the same length (a video's second half starts where the first ends). Drag the right edge of any clip to change its length. Photo blocks show a thumbnail. `Space` plays the preview, `←/→` step 0.1 s (Shift = 1 s). After any edit an orange "Preview is out of date" badge appears until you press Preview again. Splitting within 0.5 s of an edge is refused with a message.

**F. Preview and final render.** Press **Preview** (fast 480p, a few seconds) then **Render final**. The video plays in the
centre; titles appear and vanish on time, the logo is visible, music fades out. Right-click the video to save. Break
something (set a length to 0): the status line turns red, says which field is wrong, and Preview is disabled.

**G0. Quick create, one click (free).** Click **✨ Create**. Step 1 pick a style (each card says where the video fits:
YouTube, Reels, Instagram), step 2 type a sentence or click an example idea, step 3 your uploaded photos are already ticked
("We'll turn your 3 photos into the video, one scene each. Free"). Press **✨ Make my video**: a short progress list
(*Writing your script and scenes* → *Putting your video together*) runs, the dialog closes and the timeline is in the editor.
Press **Preview**. With no photos uploaded the dialog says so and offers **Upload photos**; photos you upload while it is open
are ticked automatically. Without photos AI makes the footage (costs money, so a length picker and a cost confirmation appear).

**G. Create flow, scene editor (free).** Click **✨ Create**, choose *Real estate*, type "Sunny 3-bedroom family home with garden",
keep photos ticked, then **Edit scenes first**. You get scenes following the preset's story (hook, rooms, call to action) with
captions. Edit a caption, reorder scenes, **↻ Rewrite** one (optionally with a hint), add and delete a scene. **Build timeline**
then **Preview**. Repeat with E-commerce, Social media and Marketing and compare aspect ratio, pace and captions (presets differ).
The text is templated because the mock writer is rule-based.

**H. Create flow, AI clips mode (mock provider, free).** In the dialog open **More options** and choose *AI: generate video clips*
(or use **Edit scenes first** and switch the scene editor to **AI clips**). An estimated cost is shown and you must confirm
(declining keeps the storyboard and spends nothing). With **Make my video** the progress list shows "n of m clips ready". Each scene shows a status chip (queued → running → done). Build the timeline: it uses the real generated
clip lengths. With the mock provider the clips are fake placeholders and cost $0.

**I. AI edit commands.** Under the preview type each and press **✨ Apply**: *make the intro shorter* · *make clip 2 longer by 2
seconds* · *swap clips 1 and 3* · *add a title "Summer Sale" at the start* · *use dissolve transitions* · *add zoom to all photos* ·
*make it vertical* · *lower the music* · *remove the logo* · chained: *make the intro shorter and add a caption "Call now" at the end*.
Each shows a list of exactly what changed. Try nonsense ("paint it purple"): it answers "I didn't understand" and lists what it can
do, and changes nothing. Try "remove clip 99": a clear error, timeline unchanged.

**J. Undo / Redo.** After an AI command or a manual edit press **↶ Undo** (or Ctrl+Z) and the change reverses; **↷ Redo** or
Ctrl+Shift+Z re-applies it. Several quick edits to the same field count as one undo step.

**K. Persistence, export, import.** Refresh the page: your timeline is restored (browser autosave). **Export** downloads
`timeline.json`; **New** clears; **Import** loads it back. Note: library files live on the server (`storage\`), the autosave
lives in this browser.

**L. Error cases.** Total length over 180 s is rejected with the limit named; an image shorter than 0.5 s too; deleting a library
file used by the timeline makes the render report a missing asset instead of crashing.

**M. Budget cap (only if you set one).** Put `CLIPFORGE_DAILY_AI_BUDGET_USD=0.01` in `.env`, restart, run an AI-clips storyboard:
it is refused with a message mentioning the daily budget (HTTP 402). Standard mode is unaffected.

**N. Password (only if you set one).** With `CLIPFORGE_BASIC_AUTH=demo:secret` the browser asks for a login; wrong password gives
401; `/health` stays open and reports `password_protected: true`.

## 4. Testing the API directly

With the server running (PowerShell):

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/presets
$assets = Invoke-RestMethod http://127.0.0.1:8000/assets
$ids = ($assets | Where-Object { $_.meta.media -eq "image" } | Select-Object -First 4).id
$body = @{ preset="real_estate"; description="Sunny 3-bed home"; photo_asset_ids=$ids; mode="standard" } | ConvertTo-Json
$sb = Invoke-RestMethod -Method Post http://127.0.0.1:8000/storyboards -ContentType "application/json" -Body $body
$tl = Invoke-RestMethod -Method Post "http://127.0.0.1:8000/storyboards/$($sb.id)/timeline"
$job = Invoke-RestMethod -Method Post http://127.0.0.1:8000/renders -ContentType "application/json" -Body (@{ timeline=$tl.timeline; preview=$true } | ConvertTo-Json -Depth 20)
Invoke-RestMethod http://127.0.0.1:8000/jobs      # status queued -> running -> done
Invoke-WebRequest "http://127.0.0.1:8000/jobs/$($job.id)/video" -OutFile out.mp4
```

I ran this same sequence (in Python) against `python -m app.serve` (standard-library server): storyboard, timeline,
preview render (done) and an edit command all worked. **The FastAPI routing has never been executed in my build
workspace**; run section 4 or the editor with FastAPI installed and tell me if anything differs.

## 5. Testing with real AI (optional, costs money)

Put the key in `.env`, then (from `backend\`):

```powershell
python scripts\smoke_llm.py      # one real storyboard, a fraction of a cent
python scripts\smoke_edit.py     # one real edit command
python scripts\smoke_gemini.py "a red sneaker rotating on a white table"   # ONE real clip, costs real money
```

Then set `CLIPFORGE_LLM=gemini` (and `CLIPFORGE_PROVIDER=gemini` for video), restart, and repeat steps G–I. Set
`CLIPFORGE_DAILY_AI_BUDGET_USD` first. **Unverified until you run them:** the live Gemini text and video request shapes, the
default text model name, and the $0.10/s estimate. LLM text calls are not yet recorded in the cost table.

## 5b. Kling as the video provider (if Gemini video is not available to you)

Kling is a second video provider behind the same adapter interface; switching is one setting and the editor, storyboard and cost screens do not change.
**Kling makes video only.** Scripts and typed edit commands still use `CLIPFORGE_LLM` (Gemini text, or the free mock writer), so a broken Gemini key does not stop you from testing Kling video with the mock writer.

| Situation | Settings |
|---|---|
| Free everything | `CLIPFORGE_LLM=mock` `CLIPFORGE_PROVIDER=mock` |
| Gemini text + Gemini video | `GEMINI_API_KEY` `CLIPFORGE_LLM=gemini` `CLIPFORGE_PROVIDER=gemini` |
| Gemini text + Kling video | `GEMINI_API_KEY` `CLIPFORGE_LLM=gemini` `KLING_API_KEY` `CLIPFORGE_PROVIDER=kling` |
| Gemini key not working | `CLIPFORGE_LLM=mock` `KLING_API_KEY` `CLIPFORGE_PROVIDER=kling` |

Kling specifics (from Kling's API docs): clips are 5 or 10 seconds (ClipForge picks the nearest), text-to-video supports 16:9, 9:16 and 1:1, image-to-video follows your photo's shape and accepts JPG/PNG only (not WebP), and the cost estimate defaults to $0.042 per second.

Test it, in this order (real clips cost money; the first one is about $0.21):
```powershell
python -m pytest tests\test_kling.py -q        # free; uses a fake Kling server
python scripts\smoke_kling.py "a red sneaker rotating on a white table"     # one real 5 s clip -> smoke_kling.mp4
python scripts\smoke_kling.py "slow push in" path\to\photo.jpg               # real image-to-video
```
Then set `CLIPFORGE_PROVIDER=kling`, restart, and in Create choose **Generate AI video clips** with a 3-scene storyboard: the dialog shows
the estimate, and `/health` shows `kling_key_set: true` and the provider name `kling`.
**Unverified until you run the smoke script:** the live request/response handling (written from Kling's docs), the image being sent as plain base64, the default model path `kling-2.6`, and whether downloading the result needs extra headers. Failed Kling tasks are not retried automatically (a retry could be billed twice).

## 5c. Testing the whole project in one pass

1. `python -m pytest -q` (all free). Expect everything to pass.
2. `python scripts\seed_demo.py`, then `python -m app.serve`, then walk through checks A to N in section 3 with all-mock settings.
3. Real text: `GEMINI_API_KEY`, `CLIPFORGE_LLM=gemini`, run `scripts\smoke_llm.py` and `scripts\smoke_edit.py`, then repeat checks G and I.
4. Real video, one provider at a time: `scripts\smoke_hfspace.py` (free), `smoke_gemini.py`, `smoke_kling.py`, `smoke_seedance.py` or `smoke_cogvideo.py`, then check H with `CLIPFORGE_PROVIDER` set to that provider and a small `CLIPFORGE_DAILY_AI_BUDGET_USD`.
5. Next.js frontend: start the backend, then `npm run dev` in `clipforge-web` and repeat checks B, F, G, I, J (see `README_WEB.md`).
Free-tier Gemini keys hit rate limits quickly; a 429 error means wait a minute, it is not a bug.

## 5d. Free video with no card (Hugging Face Space)

Seedance (BytePlus) and CogVideoX (Zhipu) turned out to ask for a payment card, so they are no longer the recommended free route (their adapters are still in the code, section 5e). The free, no-card route is a **Hugging Face ZeroGPU Space**: a public Space runs an open video model (default `Lightricks/LTX-2-3`, LTX-Video) on shared GPUs and ClipForge calls it with `gradio_client`.

**What "free" means here (checked 2026-12-10):** a free Hugging Face account gets about **5 GPU-minutes per day** on ZeroGPU Spaces (anonymous use gets less), no card. That is a handful of short clips a day, not unlimited. Hugging Face's normal Inference API for video is *not* free any more (it needs purchased credit), which is why this uses a Space instead. When the quota is gone the clip fails with a plain message and works again about 24 hours after you first used the GPU.

```powershell
# 1. free token: huggingface.co/settings/tokens -> New token -> "Read"  (no card)
# 2. backend\.env:   HF_TOKEN=hf_xxxxxxxx   and   CLIPFORGE_PROVIDER=hfspace
pip install gradio_client                                  # already in requirements.txt
python scripts\smoke_hfspace.py --info                     # shows what the Space expects
python scripts\smoke_hfspace.py "a red sneaker rotating on a white table"     # ONE real clip -> smoke_hfspace.mp4
python scripts\smoke_hfspace.py "slow push in" path\to\photo.jpg              # image-to-video
```

Every Space names its inputs differently, so the adapter reads the Space's own API description, finds the prompt and optional image box, fills the rest with the Space's defaults and sets a small width and height from the aspect ratio (to save GPU minutes). If it cannot work a Space out, `--info` shows the inputs; then set `CLIPFORGE_HF_API_NAME` or fixed inputs in `CLIPFORGE_HF_EXTRA` (for example `{"duration": 5}`). Clips queue behind other users, so a minute or two is normal, and ZeroGPU Spaces can be busy or change.

**Unlimited, still free:** run the same open model yourself (a free Google Colab or Kaggle GPU, or your own graphics card) behind Gradio, then set `CLIPFORGE_HF_SPACE=https://xxxx.gradio.live`. The adapter does not care whether the Gradio app lives on Hugging Face or on your machine.

**Checked vs not checked.** Checked: the adapter's discovery, submit, polling and download logic runs against the real `gradio_client` talking to a real local Gradio app (text-to-video, image-to-video, a full worker job, and the error paths). Not checked: the live Hugging Face Space itself; I could not reach it from my environment, so the first `--info` and smoke run on your machine is the real test.

**No AI video at all is also fine.** Standard mode (your photos animated by FFmpeg, section 3) needs no model, no key and no card, and is the best fit for real-estate photo tours.

## 5e. Provider free quotas that need a card (Seedance, CogVideoX-Flash)

Kept for completeness, written from the providers' docs and never run live. Both asked for a payment card when you tried to sign up, so they are not the no-card route.

| Provider | Setting | Free offer | Catch |
|---|---|---|---|
| `seedance` (BytePlus ModelArk) | `ARK_API_KEY`, `CLIPFORGE_PROVIDER=seedance` | A listed 2M video-token quota for new accounts | Needs a card to activate. 5 s 1080p is about 247K tokens, so use 720p |
| `cogvideo` (Zhipu BigModel, CogVideoX-Flash) | `BIGMODEL_API_KEY`, `CLIPFORGE_PROVIDER=cogvideo` | A free flash model | China platform; account verification can ask for payment or a local phone number |

```powershell
python -m pytest tests\test_seedance.py tests\test_cogvideo.py -q     # free; fake servers
```

## 6. Docker and hosted demo

```powershell
cd clipforge
copy backend\.env.example backend\.env      # edit: add profile 4 lines for a public demo
docker compose up --build                   # http://localhost:8000/editor/
docker compose exec clipforge python scripts/seed_demo.py
```

Data persists in the `clipforge-data` volume. The image installs FFmpeg and DejaVu fonts and has a health check on `/health`.
**The Dockerfile and compose file have not been built or run** (no Docker daemon in my workspace); if the build fails, send me the output.
For a public link, any host that runs a container with a persistent disk works (Render, Fly.io, a VPS). Always set
`CLIPFORGE_BASIC_AUTH` and `CLIPFORGE_DAILY_AI_BUDGET_USD` before sharing the URL.

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Tests stop at start saying a tool is missing | Install FFmpeg 5+ and make `ffmpeg`/`ffprobe` available on PATH; reopen PowerShell |
| `/health` says `degraded` | Read `problems`: usually no libass (text) or no libx264. Use a full FFmpeg build (gyan.dev "full") |
| Text missing in render or font error | Server needs the font in the timeline (default DejaVu Sans). Linux: `apt install fonts-dejavu-core` |
| `database is locked` when seeding | Stop the server, seed, start again |
| Port in use | `$env:CLIPFORGE_PORT=8001` or set it in `.env` |
| Cost shown as $0 in AI mode | Expected: mock provider is free |
| HTTP 402 on AI clips | Daily budget reached (UTC day); raise `CLIPFORGE_DAILY_AI_BUDGET_USD` or wait |
| Browser tests skipped | Playwright not installed (optional) |
| Preview button disabled | Timeline invalid; read the red status line |
| `.env` ignored | Must be named `.env` and live in `backend\` (or the folder you run from), or set `CLIPFORGE_ENV_FILE` |
| Gemini errors | Check `GEMINI_API_KEY`, set `CLIPFORGE_LLM_MODEL`; send me the error text |
| A video "won't upload" | Allowed video types: mp4, mov, webm, mkv, m4v, avi, 3gp, mts, m2ts, ts, mpg, mpeg, wmv, flv, ogv; files up to 200 MB (trim or compress bigger phone videos). The reason is shown in red in the status bar. Videos go in the **Library**: add them to the timeline with **+ Clip**. Quick create (✨ Create) builds from *photos*, so it does not list videos |
| `HF_TOKEN is not set` | Create a free token at huggingface.co/settings/tokens and put it in `.env` |
| "free Hugging Face GPU quota for today is used up" | Wait about 24 hours, or use your own Colab/GPU link in `CLIPFORGE_HF_SPACE` |
| "could not find a video endpoint" / "needs more inputs" | Run `python scripts\smoke_hfspace.py --info`, then set `CLIPFORGE_HF_API_NAME` / `CLIPFORGE_HF_EXTRA` |
| `ARK_API_KEY is not set` / `BIGMODEL_API_KEY is not set` | The key for the chosen `CLIPFORGE_PROVIDER` is missing in `.env` (`/health` does not check these two keys) |
| Seedance HTTP 401/403 | Wrong key, or the Seedance model is not activated in the BytePlus console |
| "Make my video" says a clip failed | Your work is saved: you land in the scene editor with the reason; fix or retry from there |

## 8. Architecture

```mermaid
flowchart LR
  UI[Editor /editor/] -->|JSON| R[routes.py shared table]
  R --> SB[Storyboards: presets + writer]
  R --> ED[Edits: planner + 14 checked ops]
  R --> Q[(SQLite jobs/assets/usage)]
  Q --> W[Worker]
  W --> P[Video provider: mock, Hugging Face Space, Gemini, Kling, Seedance or CogVideoX]
  W --> F[FFmpeg render engine]
  SB --> L[Writer: mock or Gemini LLM]
  F --> S[(Local storage)]
```

Timeline JSON (version 1) is the single source of truth. FastAPI (`api.py`) and the stdlib server (`devserver.py`) share
one route table. Layout: `backend/app/` (providers/, llm/, timeline, render, storyboard(s), edits, edit_ops, config, budget,
health, serve, static/editor/), `backend/scripts/`, `backend/tests/`, `docs/`.

## 9. Status, roadmap, honest limits

| Phase | What | Status |
|---|---|---|
| 1–2 | Provider adapter, job queue, Gemini adapter | done (live video call unverified) |
| 3 | Timeline + FFmpeg engine (up to 3 min, no AI cost) | done |
| 4 | Browser editor | done |
| 5 | Create flow, 4 presets, AI clips per scene | done (live LLM unverified) |
| 6 | AI editing commands + Undo/Redo | done (live LLM unverified) |
| 7 | Voice-over and auto captions | superseded by phases 10 and 12 below |
| 8 | Demo packaging: `.env`, health, password, budget cap, Docker, seed, docs | done (Docker untested) |
| 8b | Free video providers: Hugging Face Space (free, no card, section 5d) plus Seedance and CogVideoX (need a card, 5e) | done (live calls unverified) |
| 9 | **Easy Create**: one-click "Make my video", plain-language progress, example ideas, scene editor kept as "Edit scenes first" | done |

**Next phases.** Each is small and shippable on its own, reuses the engine that exists, and can be skipped if no client wants it.
The aim is more niches and more finished-looking videos without turning this into a full editor.

| Phase | What | Why it is small |
|---|---|---|
| 10 | **Caption styles**: karaoke word highlight, pop-in words, bold box, per preset. Optional "caption my uploaded video" with open-source Whisper | Captions already exist; this is new libass styling plus an optional transcription step |
| 11 | **More niches as data**: restaurant/food, clinic/healthcare, fitness/coaching, education/course, travel/hospitality, events; example ideas for each; script language choice (e.g. Hindi, Arabic) | A preset is one entry in `presets.py`, no new engine code |
| 12 | **Voice-over**: free open-source text-to-speech (Kokoro or Piper) on the script, laid under the timeline, captions timed to it | One new audio track type; licence of the chosen voice to be checked |
| 13 | **Export sizes + batch**: re-render one video as 9:16, 1:1, 4:5 and 16:9; a CSV of briefs makes many videos | Re-uses the render and storyboard calls in a loop |
| 14 | **Optional extras, only if a client asks**: Pexels/Pixabay stock footage, intro/outro and thumbnail templates, YouTube publishing | Each is an isolated adapter |

**Deliberately not building:** user accounts and teams, a full timeline editor with effects like After Effects, 4K or 3D, mobile apps.
For hand-polished client work use a free desktop editor such as DaVinci Resolve (it also has a free motion-graphics tab); only reach for
Remotion (React motion graphics, free for individuals and teams up to 3 people) if a client needs animated templates that FFmpeg styling cannot do.

Honest limits: FastAPI path never executed by me; Docker untested; live Gemini calls and prices unverified; preview is a
real render (seconds), not live playback, and there is no crop UI; one shared user (optional shared password, no accounts);
a render blocks the worker loop; the Hugging Face, Seedance and CogVideoX adapters have not met their live services; a job interrupted mid-Gemini call may be billed twice; in-flight AI jobs are not counted in
the daily cap until they finish; the mock writer is templated; text needs the font installed on the server.

A separate Next.js frontend and how to connect it when deployed: `docs/NEXTJS_AND_DEPLOY.md`.
See `docs/CASE_STUDY.md`, `docs/DEMO_SCRIPT.md` and `docs/UPWORK_PROFILE.md` for portfolio material.
