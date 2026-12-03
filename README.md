# ClipForge — AI Video Generation & Editing Studio

One engine, four industry presets (Real estate · E-commerce · Social media · Marketing), swappable AI providers,
and a free FFmpeg "Standard mode" that needs no AI at all. Describe a product, add photos, get an editable
storyboard, then a video you can refine by typing ("make the intro shorter") with Undo/Redo.

**The frontend exists.** It is a plain HTML/CSS/JavaScript editor served by the backend at `/editor/` (no build step,
no Node). It is *not* Next.js/React; it edits the same Timeline JSON the engine renders, so a React/Next.js shell can
replace it later without touching the backend.

**You need no API key to test everything below.** Mock AI + FFmpeg run free. One key (`GEMINI_API_KEY`) unlocks real AI.

## Contents
1. [Quickstart (Windows PowerShell)](#1-quickstart-windows-powershell)
2. [What the `.env` file should contain](#2-what-the-env-file-should-contain)
3. [Manual test guide, step by step](#3-manual-test-guide-step-by-step)
4. [Testing the API directly](#4-testing-the-api-directly)
5. [Testing with real AI (optional, costs money)](#5-testing-with-real-ai-optional-costs-money)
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
| 4. Hosted demo | `CLIPFORGE_BASIC_AUTH=demo:password` `CLIPFORGE_DAILY_AI_BUDGET_USD=2` plus profile 1 or 2 | capped |

Get the key at https://aistudio.google.com (Google AI Studio). One key serves both scripts and video.

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | unset | Google AI key; needed only for `gemini` LLM/provider |
| `CLIPFORGE_LLM` | `mock` | Script writer and AI-command planner: `mock` or `gemini` |
| `CLIPFORGE_LLM_MODEL` | `gemini-2.5-flash` | Text model name (unverified default; override if rejected) |
| `CLIPFORGE_PROVIDER` | `mock` | AI video provider: `mock` or `gemini` |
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

**G. Create flow, Standard mode (free).** Click **✨ Create**. Choose *Real estate*, type "Sunny 3-bedroom family home with garden",
keep photos ticked, **Write storyboard**. You get scenes following the preset's story (hook, rooms, call to action) with
captions. Edit a caption, reorder scenes, **↻ Rewrite** one (optionally with a hint), add and delete a scene. **Build timeline**
then **Preview**. Repeat with E-commerce, Social media and Marketing and compare aspect ratio, pace and captions (presets differ).
The text is templated because the mock writer is rule-based.

**H. Create flow, AI clips mode (mock provider, free).** In the dialog choose **AI clips**. An estimated cost is shown and
you must confirm. Each scene shows a status chip (queued → running → done). Build the timeline: it uses the real generated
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

## 8. Architecture

```mermaid
flowchart LR
  UI[Editor /editor/] -->|JSON| R[routes.py shared table]
  R --> SB[Storyboards: presets + writer]
  R --> ED[Edits: planner + 14 checked ops]
  R --> Q[(SQLite jobs/assets/usage)]
  Q --> W[Worker]
  W --> P[Video provider: mock or Gemini]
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
| 7 | Voice-over and auto captions | optional, only if a client asks |
| 8 | Demo packaging: `.env`, health, password, budget cap, Docker, seed, docs | done (Docker untested) |

Honest limits: FastAPI path never executed by me; Docker untested; live Gemini calls and prices unverified; preview is a
real render (seconds), not live playback, and there is no crop UI; one shared user (optional shared password, no accounts);
a render blocks the worker loop; a job interrupted mid-Gemini call may be billed twice; in-flight AI jobs are not counted in
the daily cap until they finish; the mock writer is templated; text needs the font installed on the server.

A separate Next.js frontend and how to connect it when deployed: `docs/NEXTJS_AND_DEPLOY.md`.
See `docs/CASE_STUDY.md`, `docs/DEMO_SCRIPT.md` and `docs/UPWORK_PROFILE.md` for portfolio material.
